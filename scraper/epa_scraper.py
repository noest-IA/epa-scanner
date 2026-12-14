#!/usr/bin/env python3
"""
Extractor del catalogo publico de EPA (epaenlinea.com) -> SQLite + CSV.

Fuente: Shopify `products.json`, que es publico, sin autenticacion y devuelve
el codigo interno de articulo (SKU), nombre, marca, precio, categorias,
disponibilidad e imagenes.

Lo que NO existe en la fuente: el codigo de barras EAN/UPC del fabricante.
Por eso la tabla `ean_map` queda vacia y la llena la app cuando el usuario
vincula un EAN escaneado con un codigo interno (auto-mapeo).

Uso:
    python epa_scraper.py                     # catalogo completo de Costa Rica
    python epa_scraper.py --max-pages 5       # prueba rapida
    python epa_scraper.py --country gt        # Guatemala / sv / ve
    python epa_scraper.py --resume            # continua donde se quedo

Salida:
    data/epa_<pais>.sqlite
    data/epa_<pais>.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

BASE_DOMAINS = {
    "cr": "https://cr.epaenlinea.com",
    "gt": "https://gt.epaenlinea.com",
    "sv": "https://sv.epaenlinea.com",
    "ve": "https://ve.epaenlinea.com",
}

PAGE_SIZE = 250
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

REQUEST_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "application/json",
    "Accept-Language": "es-CR,es;q=0.9,en;q=0.8",
}

log = logging.getLogger("epa")


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
# Cloudflare filtra por fingerprint TLS: urllib/requests suelen recibir 429 o
# 403 aunque el User-Agent sea correcto. curl.exe (Schannel en Windows) y
# curl_cffi pasan sin problema, asi que se prueban en orden y se recuerda el
# motor que funciono.
ENGINES = ("curl", "urllib", "curl_cffi")

try:  # opcional
    from curl_cffi import requests as cffi_requests

    HAS_CURL_CFFI = True
except Exception:  # pragma: no cover
    cffi_requests = None
    HAS_CURL_CFFI = False


class Source:
    """Descarga paginas de products.json eligiendo el mejor motor disponible."""

    def __init__(self, base: str) -> None:
        self.base = base
        self.engine: str | None = None
        self.split_sku = 0  # estadistica util al reportar

    # -- motores ------------------------------------------------------------ #
    def _via_curl(self, url: str) -> tuple[int, bytes]:
        exe = shutil.which("curl")
        if not exe:
            raise FileNotFoundError("curl no esta instalado")
        cmd = [
            exe, "-sS", "-L", "--compressed", "--max-time", "90",
            "-A", USER_AGENT,
            "-H", "Accept: application/json",
            "-H", "Accept-Language: es-CR,es;q=0.9,en;q=0.8",
            "-w", "\n%{http_code}",
            url,
        ]
        proc = subprocess.run(cmd, capture_output=True, timeout=120)
        body, _, status = proc.stdout.rpartition(b"\n")
        try:
            code = int(status.strip() or 0)
        except ValueError:
            code = 0
        return code, body

    def _via_urllib(self, url: str) -> tuple[int, bytes]:
        req = urllib.request.Request(url, headers=REQUEST_HEADERS)
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read() or b""

    def _via_curl_cffi(self, url: str) -> tuple[int, bytes]:
        if not HAS_CURL_CFFI:
            raise FileNotFoundError("curl_cffi no esta instalado")
        resp = cffi_requests.get(url, impersonate="chrome", timeout=90,
                                 allow_redirects=True)
        return resp.status_code, resp.content

    def _get(self, url: str, engine: str) -> tuple[int, bytes]:
        if engine == "curl":
            return self._via_curl(url)
        if engine == "urllib":
            return self._via_urllib(url)
        return self._via_curl_cffi(url)

    # -- API ---------------------------------------------------------------- #
    def fetch(self, page: int, retries: int = 6) -> list[dict]:
        """Devuelve los productos de una pagina, o lanza RuntimeError."""
        url = f"{self.base}/products.json?limit={PAGE_SIZE}&page={page}"
        order = [self.engine] if self.engine else []
        order += [e for e in ENGINES if e != self.engine]
        delay = 20.0
        last_error = ""

        for attempt in range(1, retries + 1):
            for engine in order:
                try:
                    status, body = self._get(url, engine)
                except Exception as exc:
                    last_error = f"{engine}: {exc}"
                    continue

                if status == 200:
                    try:
                        payload = json.loads(body.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        last_error = f"{engine}: respuesta no JSON (desafio?)"
                        continue
                    if self.engine != engine:
                        log.info("Motor HTTP seleccionado: %s", engine)
                    self.engine = engine
                    return payload.get("products", [])

                last_error = f"{engine}: HTTP {status}"
                log.debug("Pagina %s con %s -> HTTP %s", page, engine, status)

            log.warning(
                "Pagina %s fallo (intento %s/%s, %s). Espero %.0fs",
                page, attempt, retries, last_error, delay,
            )
            time.sleep(delay)
            delay = min(delay * 2, 300)

        raise RuntimeError(
            f"No se pudo descargar la pagina {page}. Ultimo error: {last_error}. "
            f"Si persiste, baja el ritmo con --delay 5 o prueba en otra red."
        )



# --------------------------------------------------------------------------- #
# Base de datos
# --------------------------------------------------------------------------- #
SCHEMA = """
CREATE TABLE IF NOT EXISTS raw_products (
    product_id  INTEGER PRIMARY KEY,
    handle      TEXT,
    title       TEXT,
    vendor      TEXT,
    tags        TEXT,
    created_at  TEXT,
    updated_at  TEXT
);

CREATE TABLE IF NOT EXISTS raw_variants (
    variant_id  INTEGER PRIMARY KEY,
    product_id  INTEGER NOT NULL,
    sku         TEXT,
    sku_norm    TEXT,
    price       REAL,
    compare_at  REAL,
    available   INTEGER,
    grams       INTEGER,
    title       TEXT
);

CREATE TABLE IF NOT EXISTS image (
    product_id  INTEGER NOT NULL,
    position    INTEGER,
    url         TEXT,
    PRIMARY KEY (product_id, position)
);

-- Catalogo deduplicado por codigo interno: es la tabla que consulta la app.
CREATE TABLE IF NOT EXISTS catalog (
    sku         TEXT PRIMARY KEY,       -- codigo interno EPA (9/12 digitos, VE-...)
    title       TEXT,
    vendor      TEXT,
    category    TEXT,
    subcategory TEXT,
    price       REAL,
    currency    TEXT,
    available   INTEGER,
    product_id  INTEGER,
    handle      TEXT,
    image_url   TEXT,
    url         TEXT,
    country     TEXT,
    updated_at  TEXT
);

-- Puente codigo de barras externo (EAN/UPC) -> codigo interno EPA.
-- La llena la app durante el uso ("vincular"), no el scraper.
CREATE TABLE IF NOT EXISTS ean_map (
    code        TEXT PRIMARY KEY,       -- EAN-13 / UPC-A / etc, solo digitos
    sku         TEXT NOT NULL,
    source      TEXT DEFAULT 'manual',  -- manual | label | inferred
    created_at  TEXT
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE INDEX IF NOT EXISTS idx_variants_sku  ON raw_variants(sku_norm);
CREATE INDEX IF NOT EXISTS idx_catalog_title ON catalog(title);
CREATE INDEX IF NOT EXISTS idx_catalog_vendor ON catalog(vendor);
CREATE INDEX IF NOT EXISTS idx_ean_sku        ON ean_map(sku);
"""


def only_digits(value: str | None) -> str:
    return re.sub(r"\D", "", value or "")


def open_db(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """Agrega columnas nuevas a bases creadas con versiones anteriores."""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(catalog)")}
    for name, decl in (("subcategory", "TEXT"), ("currency", "TEXT"),
                       ("url", "TEXT"), ("country", "TEXT")):
        if columns and name not in columns:
            conn.execute(f"ALTER TABLE catalog ADD COLUMN {name} {decl}")
    conn.commit()


def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


# --------------------------------------------------------------------------- #
# Persistencia
# --------------------------------------------------------------------------- #
def save_products(conn: sqlite3.Connection, products: list[dict]) -> int:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    saved = 0

    for prod in products:
        pid = prod.get("id")
        if pid is None:
            continue

        tags = prod.get("tags") or []
        category = tags[0] if tags else ""

        conn.execute(
            "INSERT INTO raw_products(product_id, handle, title, vendor, tags, "
            "created_at, updated_at) VALUES(?,?,?,?,?,?,?) "
            "ON CONFLICT(product_id) DO UPDATE SET title=excluded.title, "
            "vendor=excluded.vendor, tags=excluded.tags, updated_at=excluded.updated_at",
            (
                pid,
                prod.get("handle"),
                prod.get("title"),
                prod.get("vendor"),
                json.dumps(tags, ensure_ascii=False),
                prod.get("created_at"),
                prod.get("updated_at"),
            ),
        )
        saved += 1

        images = prod.get("images") or []
        if images:
            conn.executemany(
                "INSERT OR REPLACE INTO image(product_id, position, url) VALUES(?,?,?)",
                [(pid, img.get("position", 0), img.get("src")) for img in images],
            )

        for var in prod.get("variants") or []:
            sku = (var.get("sku") or "").strip()
            price = var.get("price")
            compare_at = var.get("compare_at_price")
            conn.execute(
                "INSERT INTO raw_variants(variant_id, product_id, sku, sku_norm, "
                "price, compare_at, available, grams, title) VALUES(?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(variant_id) DO UPDATE SET sku=excluded.sku, "
                "sku_norm=excluded.sku_norm, price=excluded.price, "
                "compare_at=excluded.compare_at, available=excluded.available",
                (
                    var.get("id"),
                    pid,
                    sku,
                    only_digits(sku),
                    float(price) if price not in (None, "") else None,
                    float(compare_at) if compare_at not in (None, "") else None,
                    1 if var.get("available") else 0,
                    var.get("grams"),
                    var.get("title"),
                ),
            )

    set_meta(conn, "last_sync", now)
    conn.commit()
    return saved


NOISE_TAGS = {
    "descuento_empleado", "peligroso", "oportunidad", "liquidacion",
    "novedad", "exclusivo_web", "oferta",
}


def pick_categories(tags: list[str], freq: dict[str, int]) -> tuple[str, str]:
    """Departamento y subcategoria.

    Se ordenan las etiquetas limpias por frecuencia global: las que aparecen en
    muchos productos son departamentos (Herramientas, Electricidad...) y las
    raras son subcategorias (Cortasetos, Enchufes...).
    """
    clean = [
        tag.strip()
        for tag in tags
        if tag and tag.strip()
        and tag.strip().lower() not in NOISE_TAGS
        and "volumatric" not in tag.lower()
    ]
    clean.sort(key=lambda tag: -freq.get(tag, 0))
    primary = clean[0] if clean else ""
    secondary = clean[1] if len(clean) > 1 else ""
    return primary, secondary


def rebuild_catalog(conn: sqlite3.Connection) -> int:
    """Deduplica por codigo interno. Prioriza disponible, luego menor precio."""
    conn.execute("DELETE FROM catalog")

    rows = conn.execute(
        """
        SELECT v.sku_norm, v.price, v.available, p.title, p.vendor, p.tags,
               p.product_id, p.handle, p.updated_at,
               (SELECT i.url FROM image i WHERE i.product_id = p.product_id
                 ORDER BY i.position LIMIT 1) AS image_url
        FROM raw_variants v
        JOIN raw_products p ON p.product_id = v.product_id
        WHERE v.sku_norm != ''
        """
    ).fetchall()

    # Frecuencia global de cada etiqueta, para inferir la jerarquia.
    freq: dict[str, int] = {}
    for row in rows:
        try:
            tags = json.loads(row[5] or "[]")
        except json.JSONDecodeError:
            tags = []
        for tag in set(tags):
            if tag and tag.strip():
                freq[tag.strip()] = freq.get(tag.strip(), 0) + 1

    best: dict[str, tuple] = {}
    for row in rows:
        sku = row[0]
        score = (-(row[2] or 0), row[1] if row[1] is not None else float("inf"),
                 row[8] or "")
        current = best.get(sku)
        if current is None or score < current[0]:
            best[sku] = (score, row)

    payload = []
    for sku, (_, row) in best.items():
        _, price, available, title, vendor, tags_json, pid, handle, updated, image = row
        try:
            tags = json.loads(tags_json or "[]")
        except json.JSONDecodeError:
            tags = []
        category, subcategory = pick_categories(tags, freq)
        payload.append(
            (sku, title, vendor, category, subcategory, price, "CRC", available,
             pid, handle, image, f"https://cr.epaenlinea.com/products/{handle}",
             "CR", updated)
        )

    conn.executemany(
        "INSERT INTO catalog(sku, title, vendor, category, subcategory, price, "
        "currency, available, product_id, handle, image_url, url, country, "
        "updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        payload,
    )
    conn.commit()
    return len(payload)


def export_csv(conn: sqlite3.Connection, path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = conn.execute(
        "SELECT sku, country, title, vendor, category, subcategory, price, "
        "currency, available, url, image_url, updated_at "
        "FROM catalog ORDER BY title"
    ).fetchall()
    with path.open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            ["codigo", "pais", "nombre", "marca", "categoria", "subcategoria",
             "precio", "moneda", "disponible", "enlace", "imagen", "actualizado"]
        )
        writer.writerows(rows)
    return len(rows)


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main() -> int:
    parser = argparse.ArgumentParser(description="Scraper del catalogo de EPA")
    parser.add_argument("--country", default="cr", choices=sorted(BASE_DOMAINS))
    parser.add_argument("--db", type=Path, default=None)
    parser.add_argument("--csv", type=Path, default=None)
    parser.add_argument("--max-pages", type=int, default=0, help="0 = sin limite")
    parser.add_argument("--delay", type=float, default=1.2,
                        help="segundos entre peticiones (minimo recomendado 1.0)")
    parser.add_argument("--jitter", type=float, default=0.6,
                        help="variacion aleatoria del delay para no ir en rafaga")
    parser.add_argument("--resume", action="store_true",
                        help="arranca en la ultima pagina completada")
    parser.add_argument("--reset", action="store_true", help="borra la base antes de empezar")
    parser.add_argument("--rebuild-only", action="store_true",
                        help="no descarga nada: solo regenera catalogo y CSV")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )

    base = BASE_DOMAINS[args.country]
    root = Path(__file__).resolve().parent.parent
    db_path = args.db or root / "data" / f"epa_{args.country}.sqlite"
    csv_path = args.csv or root / "data" / f"epa_{args.country}.csv"

    if args.reset and db_path.exists():
        db_path.unlink()
        log.info("Base borrada: %s", db_path)

    conn = open_db(db_path)

    if args.rebuild_only:
        unique = rebuild_catalog(conn)
        rows = export_csv(conn, csv_path)
        conn.close()
        log.info("Catalogo regenerado sin red: %s codigos, %s filas en %s",
                 unique, rows, csv_path.name)
        return 0

    start_page = 1
    if args.resume:
        last = get_meta(conn, "last_page")
        start_page = int(last) + 1 if last else 1
        log.info("Reanudando en la pagina %s", start_page)

    log.info("Fuente: %s  ->  %s", base, db_path)
    source = Source(base)

    page = start_page
    empty_streak = 0
    t0 = time.time()

    while True:
        if args.max_pages and page > args.max_pages:
            log.info("Limite de %s paginas alcanzado", args.max_pages)
            break

        try:
            products = source.fetch(page)
        except RuntimeError as exc:
            log.error("%s", exc)
            log.error("Progreso guardado. Repite con --resume para continuar.")
            break

        if not products:
            empty_streak += 1
            log.info("Pagina %s vacia (%s/2)", page, empty_streak)
            if empty_streak >= 2:
                log.info("Fin del catalogo en la pagina %s", page - 1)
                break
        else:
            empty_streak = 0
            save_products(conn, products)
            set_meta(conn, "last_page", str(page))
            total = conn.execute("SELECT COUNT(*) FROM raw_variants").fetchone()[0]
            log.info(
                "Pagina %-4s %3s productos  |  %6s variantes acumuladas  |  %5.0fs",
                page, len(products), total, time.time() - t0,
            )

        page += 1
        time.sleep(args.delay + random.random() * args.jitter)

    log.info("Reconstruyendo catalogo deduplicado por codigo interno...")
    unique = rebuild_catalog(conn)
    rows = export_csv(conn, csv_path)
    conn.close()

    log.info("Listo. %s codigos unicos en %s y %s filas en %s",
             unique, db_path.name, rows, csv_path.name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
