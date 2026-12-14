#!/usr/bin/env python3
"""Pruebas del motor de resolucion (no necesitan red ni camara).

Ejecutar:  python tests/test_lookup.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scraper"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app" / "src"))

from ve_scraper import SCHEMA  # noqa: E402
from lookup import Catalog, gtin_check_ok  # noqa: E402

import sqlite3  # noqa: E402


def build_fixture(path: Path) -> None:
    """Base con el esquema real de Venezuela (catalog + ean_map + meta)."""
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)

    # (sku, title, vendor, category, subcategory, price, available, handle, url)
    rows = [
        (
            "100024880",
            "Taladro inalambrico 18 V",
            "DeWalt",
            "Herramientas",
            "Taladros",
            58990.00,
            1,
            "taladro-inalambrico-18-v.html",
            "https://ve.epaenlinea.com/taladro-inalambrico-18-v.html",
        ),
        (
            "100024286",
            'Llaneta dentada 9"',
            "Workpro",
            "Herramientas",
            "Discos y llanetas",
            1836.28,
            0,
            "llaneta-dentada-9.html",
            "https://ve.epaenlinea.com/llaneta-dentada-9.html",
        ),
        (
            "VE-2432348",
            "Grifería para lavamanos monomando cuello recto negro mate",
            "Aqua Nuova",
            "Baños",
            "Grifería lavamanos",
            35.9,
            1,
            "griferia-para-lavamanos-monomando-cuello-recto-negro-mate.html",
            "https://ve.epaenlinea.com/griferia-para-lavamanos-monomando-cuello-recto-negro-mate.html",
        ),
    ]
    for sku, title, vendor, cat, sub, price, avail, handle, url in rows:
        conn.execute(
            "INSERT INTO catalog(sku, title, vendor, category, subcategory, price, "
            "currency, available, handle, image_url, url, country) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                sku,
                title,
                vendor,
                cat,
                sub,
                price,
                "USD",
                avail,
                handle,
                "https://ve.example/" + sku + ".jpg",
                url,
                "VE",
            ),
        )

    # El mismo sku dos veces: la clave primaria deja una sola fila.
    conn.execute(
        "INSERT OR IGNORE INTO catalog(sku, title, price, available, country) "
        "VALUES(?,?,?,?,?)",
        ("100024880", "Taladro inalambrico 18 V (oferta)", 56990.00, 1, "VE"),
    )
    conn.commit()
    conn.close()


def main() -> int:
    failures = 0

    def check(name: str, got, expected) -> None:
        nonlocal failures
        ok = got == expected
        print(f"{'PASS' if ok else 'FAIL'}  {name}: {got!r}")
        if not ok:
            print(f"      esperado: {expected!r}")
            failures += 1

    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "fixture.sqlite"
        build_fixture(db)
        cat = Catalog(db)

        # 1. codigo interno exacto
        m = cat.resolve("100024880")
        check("codigo interno -> sku", (m and m.sku, m and m.matched_by),
              ("100024880", "sku"))
        check("dedupe: un sku repetido queda una sola fila", m and round(m.price, 2),
              58990.00)

        # 2. codigo interno con guiones/espacios (OCR sucio)
        m = cat.resolve(" 1000-24880 ")
        check("codigo interno con ruido", m and m.sku, "100024880")

        # 3. EAN externo sin mapear -> None (dispara flujo vincular)
        check("EAN desconocido", cat.resolve("7501234567890"), None)

        # 4. tras vincular, el EAN se resuelve solo
        cat.link("7501234567890", "100024880")
        m = cat.resolve("7501234567890")
        check("EAN vinculado -> sku", (m and m.sku, m and m.matched_by),
              ("100024880", "ean"))

        # 5. etiqueta de tienda: codigo interno rellenado con ceros
        m = cat.resolve("000100024286")
        check("codigo embebido con relleno", (m and m.sku, m and m.matched_by),
              ("100024286", "embebido"))

        # 5b. GTIN valido con codigo interno + digito verificador al final
        check("digito verificador GS1 correcto", gtin_check_ok("0001000242865"), True)
        check("digito verificador GS1 invalido", gtin_check_ok("0001000242869"), False)
        m = cat.resolve("0001000242865")
        check("GTIN -> quita verificador y ceros", (m and m.sku, m and m.matched_by),
              ("100024286", "relleno"))

        # 6. codigo interno embebido en un Code128 largo
        m = cat.resolve("9901000248800004")
        check("codigo embebido", (m and m.sku, m and m.matched_by),
              ("100024880", "embebido"))

        # 7. busqueda manual para vincular
        found = cat.search("taladro")
        check("busqueda por nombre", len(found) >= 1, True)
        check("busqueda por codigo", cat.search("100024286")[0].sku, "100024286")

        # 8. codigo alfanumerico de Venezuela, como el de la ficha de EPA
        m = cat.resolve("VE-2432348")
        check("codigo VE -> sku", (m and m.sku, m and m.matched_by),
              ("VE-2432348", "sku"))
        check("precio en dolares", m and m.price_str, "$35.90")
        check("pais del articulo", m and m.country, "VE")
        check("enlace a la ficha VE", m and m.url,
              "https://ve.epaenlinea.com/griferia-para-lavamanos-monomando-cuello-recto-negro-mate.html")

        # 9. el mismo codigo con ruido: minusculas, espacios, sin guion
        for variant in (" ve-2432348 ", "VE2432348", "VE 2432348"):
            m = cat.resolve(variant)
            check(f"codigo VE con ruido ({variant!r})", m and m.sku, "VE-2432348")

        # 10. solo los numeros: es lo que dicta el usuario y lo que se escanea
        for variant in ("2432348", " 2432348 ", "243-2348"):
            m = cat.resolve(variant)
            check(f"solo numeros ({variant!r})", m and m.sku, "VE-2432348")
            check(f"  resuelto por numeros ({variant!r})",
                  m and m.matched_by, "numeros")

        # 11. buscar por codigo alfanumerico o solo por su numero
        check("busqueda por codigo VE", cat.search("VE-2432348")[0].sku, "VE-2432348")
        check("busqueda solo numeros", cat.search("2432348")[0].sku, "VE-2432348")

        check("vinculos aprendidos", len(cat.learned_for("100024880")), 1)
        check("stats", cat.stats()["products"], 3)

        cat.close()

    print("\nOK" if failures == 0 else f"\n{failures} fallo(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
