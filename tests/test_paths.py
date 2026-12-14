"""Prueba la construccion de la base movil a partir del CSV empaquetado.

Simula lo que hace el APK al arrancar por primera vez: no hay SQLite, solo el
CSV (Venezuela) en los assets, y la app lo convierte en la base que consulta.

    python tests/test_paths.py
"""

from __future__ import annotations

import csv
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app" / "src"))

import paths  # noqa: E402
from lookup import Catalog  # noqa: E402

CHECKS = []


def check(name: str, got, expected) -> None:
    ok = got == expected
    CHECKS.append(ok)
    detail = f"  ({ascii(got)})"
    if not ok:
        detail += f"  esperado: {ascii(expected)}"
    print(f"{'PASS' if ok else 'FAIL'}  {name}{detail}")


HEADER = ["codigo", "pais", "nombre", "marca", "categoria", "subcategoria",
          "precio", "moneda", "disponible", "enlace", "imagen", "actualizado"]


def write_csv(path: Path, rows: list[list]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.writer(fh)
        writer.writerow(HEADER)
        writer.writerows(rows)


def main() -> int:
    check("solo se empaqueta el catalogo de Venezuela",
          (paths.DB_NAME, paths.CSV_GLOB), ("epa_ve.sqlite", "epa_ve.csv"))

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        assets = tmp_path / "assets"
        assets.mkdir()

        write_csv(assets / "epa_ve.csv", [
            ["VE-2432348", "VE", "Grifería monomando negro mate", "Aqua Nuova",
             "Baños", "Grifería lavamanos", "35.9", "USD", "1",
             "https://ve.epaenlinea.com/griferia.html", "https://img/1.jpg", ""],
            ["0208214-2", "VE", "Pintura blanco mate a granel", "Manpica",
             "Pinturas", "", "27.96", "USD", "0",
             "https://ve.epaenlinea.com/pintura.html", "", ""],
        ])

        db = tmp_path / "storage" / paths.DB_NAME
        built = paths.build_db_from_csvs(paths._find_csvs_in(assets), db)
        check("base creada", built.exists(), True)

        cat = Catalog(db)
        info = cat.stats()
        check("articulos importados", info["products"], 2)
        check("sin vinculos al inicio", info["learned"], 0)

        ve = cat.resolve("VE-2432348")
        check("codigo VE resuelto", (ve and ve.sku), "VE-2432348")
        check("moneda USD", (ve and ve.currency), "USD")
        check("precio formateado", (ve and ve.price_str), "$35.90")
        check("pais importado", (ve and ve.country), "VE")

        check("resuelve solo con el numero",
              (cat.resolve("2432348") or type("x", (), {"sku": None})).sku,
              "VE-2432348")

        agotado = cat.resolve("0208214-2")
        check("disponibilidad importada", (agotado and agotado.available), False)

        check("aprendizaje funciona en la base creada",
              cat.link("7501234567890", "VE-2432348"), True)
        check("el vinculo se resuelve",
              (cat.resolve("7501234567890") or type("x", (), {"sku": None})).sku,
              "VE-2432348")

        cat.close()

        # segunda apertura: no debe duplicar ni romper
        cat2 = Catalog(db)
        check("reabrir conserva vinculos", cat2.stats()["learned"], 1)
        cat2.close()

    # database_path con almacenamiento propio (como en el APK)
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        assets = tmp_path / "assets"
        assets.mkdir()
        write_csv(assets / "epa_ve.csv", [
            ["VE-1", "VE", "Articulo", "", "", "", "1", "USD", "1", "", "", ""],
        ])
        storage = tmp_path / "storage"
        old = {k: os.environ.get(k) for k in ("FLET_APP_STORAGE_DATA", "EPA_DB")}
        os.environ["FLET_APP_STORAGE_DATA"] = str(storage)
        os.environ.pop("EPA_DB", None)
        try:
            paths.asset_dirs = lambda: [assets]
            got = paths.database_path()
            check("base en almacenamiento propio", got, storage / paths.DB_NAME)
            check("archivo existe", got.exists(), True)
            again = paths.database_path()
            check("segunda llamada reutiliza la base", again, got)
        finally:
            for key, value in old.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

    print()
    print("OK" if all(CHECKS) else f"{CHECKS.count(False)} fallo(s)")
    return 0 if all(CHECKS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
