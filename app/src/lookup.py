#!/usr/bin/env python3
"""
Motor de resolucion de codigos para el escaner de EPA.

Resuelve DOS tipos de codigo contra la misma base:

  1. Codigo INTERNO de EPA, el que muestra la ficha del producto
     ej. "VE-2432348" (Venezuela). Lo que importa es el numero:
     "2432348" tambien resuelve.

  2. Codigo EXTERNO / de barras (EAN-13, UPC-A, EAN-8, Code128...)
     ej. "7501234567890" (EAN del fabricante)

El externo no viene en el catalogo de EPA, asi que se resuelve por:

  a) tabla `ean_map`  -> vinculos que la app va aprendiendo al usarla
  b) heuristica       -> muchas etiquetas de tienda son el codigo interno
                         rellenado con ceros ("000100024880" -> 100024880)
                         o el codigo interno metido dentro de un EAN

Sin match -> la app ofrece el flujo "vincular": el usuario elige el producto
y el vinculo EAN -> SKU queda guardado para siempre.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_DB = Path(__file__).resolve().parent.parent.parent / "data" / "epa_ve.sqlite"


def _default_db() -> Path:
    """Base por defecto: la del repositorio o la que construye `paths`."""
    try:
        import paths  # modulo hermano en el APK

        return paths.database_path()
    except Exception:
        return DEFAULT_DB

# Longitudes de codigos GTIN que llevan digito verificador al final.
GTIN_LENGTHS = (8, 12, 13, 14)


def gtin_check_ok(code: str) -> bool:
    """Valida el digito verificador GS1 (mod 10) de un EAN/UPC/GTIN."""
    if len(code) not in GTIN_LENGTHS or not code.isdigit():
        return False
    body, check = code[:-1], int(code[-1])
    total = sum(
        int(ch) * (3 if index % 2 == 0 else 1)
        for index, ch in enumerate(reversed(body))
    )
    return (10 - total % 10) % 10 == check


@dataclass(slots=True)
class Match:
    """Resultado de resolver un codigo escaneado."""

    sku: str
    title: str
    vendor: str
    category: str
    price: float | None
    available: bool
    handle: str
    image_url: str
    matched_by: str  # "sku" | "numeros" | "ean" | "gtin" | "relleno" | "embebido" | "search"
    scanned_code: str
    subcategory: str = ""
    currency: str = ""
    country: str = ""
    link: str = ""

    @property
    def url(self) -> str:
        if self.link:
            return self.link
        if not self.handle:
            return ""
        return f"https://ve.epaenlinea.com/{self.handle}"

    @property
    def price_str(self) -> str:
        if self.price is None:
            return "-"
        symbol = {"USD": "$"}.get(self.currency.upper(), "")
        if symbol:
            return f"{symbol}{self.price:,.2f}"
        return f"{self.currency} {self.price:,.2f}".strip()


def only_digits(value: str | None) -> str:
    return re.sub(r"\D", "", value or "")


def normalize(raw: str | None) -> str:
    """Normaliza cualquier lectura para comparar.

    Los codigos de EPA no siempre son numeros: en Venezuela son alfanumericos
    ("VE-2432348", "0208214-2"), asi que se conservan letras y digitos y se
    descartan espacios, guiones y simbolos. El numero suelto se compara aparte,
    con el mapa solo-digitos, para que "2432348" tambien encuentre el articulo.
    """
    return re.sub(r"[^0-9A-Z]", "", (raw or "").upper())


class Catalog:
    """Acceso a la base de codigos de EPA."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        if db_path is None:
            db_path = _default_db()
        self.db_path = Path(db_path)
        if not self.db_path.exists():
            raise FileNotFoundError(
                f"No existe {self.db_path}. Ejecuta primero: "
                f"python scraper/ve_scraper.py"
            )
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        """La base del APK solo trae el catalogo: aqui se completan las demas."""
        columns = {row[1] for row in self._conn.execute("PRAGMA table_info(catalog)")}
        for name, decl in (("subcategory", "TEXT"), ("currency", "TEXT"),
                           ("country", "TEXT"), ("url", "TEXT")):
            if columns and name not in columns:
                self._conn.execute(f"ALTER TABLE catalog ADD COLUMN {name} {decl}")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS ean_map ("
            "code TEXT PRIMARY KEY, sku TEXT NOT NULL, source TEXT, "
            "created_at TEXT)"
        )
        self._conn.commit()

    # -- ciclo de vida ------------------------------------------------------ #
    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "Catalog":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # -- consultas ---------------------------------------------------------- #
    def stats(self) -> dict[str, int]:
        row = self._conn.execute(
            "SELECT (SELECT COUNT(*) FROM catalog) AS products, "
            "       (SELECT COUNT(*) FROM ean_map) AS learned"
        ).fetchone()
        data = dict(row)
        try:
            data["variants"] = self._conn.execute(
                "SELECT COUNT(*) FROM raw_variants"
            ).fetchone()[0]
        except sqlite3.Error:
            data["variants"] = data["products"]
        return data

    def _row_to_match(self, row: sqlite3.Row, how: str, scanned: str) -> Match:
        data = dict(row)
        return Match(
            sku=data["sku"],
            title=data.get("title") or "",
            vendor=data.get("vendor") or "",
            category=data.get("category") or "",
            subcategory=data.get("subcategory") or "",
            price=data.get("price"),
            available=bool(data.get("available")),
            handle=data.get("handle") or "",
            image_url=data.get("image_url") or "",
            matched_by=how,
            scanned_code=scanned,
            currency=data.get("currency") or "",
            country=data.get("country") or "",
            link=data.get("url") or "",
        )

    def _by_sku(self, sku: str, how: str, scanned: str) -> Match | None:
        row = self._conn.execute(
            "SELECT * FROM catalog WHERE sku = ?", (sku,)
        ).fetchone()
        return self._row_to_match(row, how, scanned) if row else None

    def resolve(self, raw_code: str) -> Match | None:
        """Resuelve un codigo interno o de barras. None si no hay match.

        Como la ficha de EPA muestra el codigo con letras ("VE-2432348") pero
        lo que importa es el numero, se prueba primero el codigo tal cual y
        despues solo sus digitos ("2432348").

        Orden de intentos (del mas directo al mas heuristico):
          1. el codigo es un codigo interno ("VE-2432348", "100024880")
          2. sus digitos son un codigo interno ("2432348")
          3. es un EAN/UPC ya vinculado antes
          4. es un GTIN: se quita el digito verificador y se quitan ceros
          5. el codigo interno viene embebido en un codigo mas largo
          6. al codigo le faltan ceros a la izquierda
        """
        code = normalize(raw_code)
        if not code:
            return None

        direct = self._sku_index().get(code)
        if direct is not None:
            match = self._by_sku(direct, "sku", raw_code)
            if match:
                return match

        digits = only_digits(raw_code)
        if digits:
            sku = self._digits_index().get(digits)
            if sku is not None:
                match = self._by_sku(sku, "numeros", raw_code)
                if match:
                    return match

        for sku, how in self._candidates(code, digits):
            match = self._by_sku(sku, how, raw_code)
            if match:
                return match
        return None

    def _candidates(self, code: str, digits: str) -> list[tuple[str, str]]:
        """Articulos posibles dentro de una lectura, en orden de confianza."""
        out: list[tuple[str, str]] = []

        # 2. vinculo aprendido (por codigo completo o solo por numeros)
        for key in (code, digits):
            if not key:
                continue
            row = self._conn.execute(
                "SELECT sku FROM ean_map WHERE code = ?", (key,)
            ).fetchone()
            if row:
                out.append((row["sku"], "ean"))

        # a partir de aqui solo tiene sentido con lecturas numericas (EAN/UPC)
        if not digits:
            return out

        body = digits
        if gtin_check_ok(digits):
            body = digits[:-1]
            out.append((body, "gtin"))
            stripped = body.lstrip("0")
            if stripped != body:
                out.append((stripped, "relleno"))

        digit_index = self._digits_index()
        index = self._sku_index()
        for length in self._digit_lengths():
            if length > len(body):
                padded = body.zfill(length)
                out.append((padded, "relleno"))
                continue
            for start in range(0, len(body) - length + 1):
                window = body[start:start + length]
                if window in digit_index:
                    out.append((digit_index[window], "embebido"))
                elif window in index:
                    out.append((index[window], "embebido"))

        seen: set[str] = set()
        unique: list[tuple[str, str]] = []
        for sku, how in out:
            if sku and sku not in seen:
                seen.add(sku)
                unique.append((sku, how))
        return unique

    def _sku_index(self) -> dict[str, str]:
        """Mapa codigo-normalizado -> codigo guardado (acepta letras)."""
        cached = getattr(self, "_index", None)
        if cached is None:
            cached = {
                normalize(row[0]): row[0]
                for row in self._conn.execute("SELECT sku FROM catalog")
            }
            self._index: dict[str, str] = cached
        return cached

    def _digits_index(self) -> dict[str, str]:
        """Mapa solo-digitos -> codigo guardado.

        Es el que permite encontrar "VE-2432348" escribiendo o escaneando
        "2432348". Si dos articulos comparten los mismos digitos (los combos
        "Kit..."), se omiten para no devolver el producto equivocado.
        """
        cached = getattr(self, "_digits", None)
        if cached is None:
            mapping: dict[str, str] = {}
            ambiguous: set[str] = set()
            for (sku,) in self._conn.execute("SELECT sku FROM catalog"):
                digits = only_digits(sku)
                if not digits:
                    continue
                other = mapping.get(digits)
                if other is not None and other != sku:
                    ambiguous.add(digits)
                else:
                    mapping[digits] = sku
            cached = {d: s for d, s in mapping.items() if d not in ambiguous}
            self._digits: dict[str, str] = cached
            self._ambiguous_digits: set[str] = ambiguous
        return cached

    def _digit_lengths(self) -> list[int]:
        """Longitudes de numero mas comunes (para probar relleno con ceros)."""
        cached = getattr(self, "_lengths", None)
        if cached is None:
            counts: dict[int, int] = {}
            for digits in self._digits_index():
                counts[len(digits)] = counts.get(len(digits), 0) + 1
            ranked = sorted(counts.items(), key=lambda item: item[1], reverse=True)
            cached = [length for length, _ in ranked[:3]] or [9]
            self._lengths: list[int] = cached
        return cached

    # -- vinculo EAN -> SKU ------------------------------------------------- #
    def link(self, code: str, sku: str, source: str = "manual") -> bool:
        """Guarda permanentemente que `code` corresponde al articulo `sku`."""
        code, sku = normalize(code), (sku or "").strip()
        if not code or not sku:
            return False
        if not self._conn.execute(
            "SELECT 1 FROM catalog WHERE sku = ?", (sku,)
        ).fetchone():
            return False
        self._conn.execute(
            "INSERT INTO ean_map(code, sku, source, created_at) VALUES(?,?,?,?) "
            "ON CONFLICT(code) DO UPDATE SET sku = excluded.sku, "
            "source = excluded.source",
            (code, sku, source, datetime.now(timezone.utc).isoformat(timespec="seconds")),
        )
        self._conn.commit()
        return True

    def unlink(self, code: str) -> None:
        self._conn.execute("DELETE FROM ean_map WHERE code = ?", (normalize(code),))
        self._conn.commit()

    def learned_for(self, sku: str) -> list[str]:
        return [
            row[0]
            for row in self._conn.execute(
                "SELECT code FROM ean_map WHERE sku = ? ORDER BY code", (sku,)
            )
        ]

    # -- busqueda manual ---------------------------------------------------- #
    def browse(self, limit: int = 60, offset: int = 0) -> list[Match]:
        """Primeros articulos del catalogo (disponibles primero).

        Es lo que muestra la pantalla "Ver datos" cuando no hay busqueda.
        """
        rows = self._conn.execute(
            "SELECT * FROM catalog ORDER BY available DESC, title "
            "LIMIT ? OFFSET ?",
            (limit, offset),
        ).fetchall()
        return [self._row_to_match(row, "search", row["sku"]) for row in rows]

    def search(self, query: str, limit: int = 25) -> list[Match]:
        """Busca por codigo, nombre o marca (para el flujo de vincular)."""
        query = (query or "").strip()
        if not query:
            return []

        rows: list[sqlite3.Row] = []
        normalized = normalize(query)
        sku = self._sku_index().get(normalized) if normalized else None
        if sku is None:
            sku = self._digits_index().get(only_digits(query))
        if sku is not None:
            rows = self._conn.execute(
                "SELECT * FROM catalog WHERE sku = ? LIMIT 1", (sku,)
            ).fetchall()

        if not rows:
            like = f"%{query}%"
            rows = self._conn.execute(
                "SELECT * FROM catalog "
                "WHERE title LIKE ? OR vendor LIKE ? OR sku LIKE ? "
                "ORDER BY available DESC, title LIMIT ?",
                (like, like, like, limit),
            ).fetchall()

        return [self._row_to_match(r, "search", query) for r in rows]
