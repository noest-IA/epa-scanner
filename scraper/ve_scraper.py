#!/usr/bin/env python3
"""
Extractor del catalogo de EPA Venezuela (ve.epaenlinea.com).

A diferencia de Costa Rica (Shopify), Venezuela corre Magento y expone su
catalogo por GraphQL. El campo `sku` es exactamente el "Código:" que muestra
la ficha del producto, con el formato que usa la tienda:

    VE-2432348        0208214-2        Kit1957333+PuertaCarmelblanco+...

Uso:
    python ve_scraper.py                 # descarga todo (~7.000 articulos)
    python ve_scraper.py --page-size 500 --delay 0.4
    python ve_scraper.py --rebuild-only  # regenera CSV desde el SQLite

Salida:
    data/epa_ve.sqlite    base consultable
    data/epa_ve.csv       export para la app / Excel
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BASE = "https://ve.epaenlinea.com"
GRAPHQL = f"{BASE}/graphql"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
COUNTRY = "VE"
CURRENCY = "USD"

log = logging.getLogger("epa_ve")

SCHEMA = """
CREATE TABLE IF NOT EXISTS catalog (
    sku         TEXT PRIMARY KEY,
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
CREATE TABLE IF NOT EXISTS ean_map (
    code       TEXT PRIMARY KEY,
    sku        TEXT NOT NULL,
    source     TEXT,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
CREATE INDEX IF NOT EXISTS idx_catalog_title ON catalog(title);
"""

PRODUCTS_QUERY = """
query Productos($page: Int!, $size: Int!) {
  products(
    filter: {price: {from: "0", to: "100000000"}}
    pageSize: $size
    currentPage: $page
  ) {
    total_count
    items {
      sku
      name
      url_key
      stock_status
      manufacturer
      categories { name url_path }
      price_range { minimum_price {
        final_price { value currency }
        regular_price { value currency }
      } }
      small_image { url }
    }
  }
}
"""


class Session:
    """Sesion HTTP con curl (el TLS de Python lo bloquea el WAF de Magento)."""

    def __init__(self, cookie_jar: Path, delay: float = 0.4) -> None:
        self.cookie_jar = cookie_jar
        self.delay = delay
        self._bootstrapped = False

    def _curl(self, args: list[str]) -> str:
        cmd = [
            "curl.exe" if sys.platform == "win32" else "curl",
            "-s", "-L", "--max-time", "120", "-A", UA,
            "-b", str(self.cookie_jar), "-c", str(self.cookie_jar),
            *args,
        ]
        proc = subprocess.run(cmd, capture_output=True)
        return proc.stdout.decode("utf-8", "replace")

    def bootstrap(self) -> None:
        if self._bootstrapped:
            return
        log.info("Abriendo sesion en %s", BASE)
        self._curl([BASE + "/"])
        self._bootstrapped = True
        time.sleep(self.delay)

    def graphql(self, query: str, variables: dict, attempts: int = 4) -> dict:
        self.bootstrap()
        payload = json.dumps({"query": query, "variables": variables})
        last = ""
        for attempt in range(1, attempts + 1):
            body = self._curl([
                "-X", "POST", GRAPHQL,
                "-H", "Content-Type: application/json",
                "-H", "Accept: application/json",
                "--data-binary", payload,
            ])
            last = body[:200]
            if body.strip().startswith("{"):
                data = json.loads(body)
                if data.get("errors"):
                    raise RuntimeError(f"GraphQL: {data['errors'][:1]}")
                return data
            wait = min(2 ** attempt, 30)
            log.warning("Respuesta no JSON (intento %s/%s): %r. Reintento en %ss",
                        attempt, attempts, last, wait)
            time.sleep(wait)
            self._bootstrapped = False
            self.bootstrap()
        raise RuntimeError(f"No se pudo consultar GraphQL: {last}")


def pick_categories(categories: list[dict]) -> tuple[str, str]:
    names = [
        (c.get("name") or "").strip()
        for c in categories
        if (c.get("name") or "").strip() and (c.get("name") or "").strip() != "Productos"
    ]
    if not names:
        return "", ""
    primary = names[0]
    subcategory = names[-1] if len(names) > 1 and names[-1] != primary else ""
    return primary, subcategory


def item_to_row(item: dict, now: str) -> tuple:
    price = None
    currency = CURRENCY
    price_range = (item.get("price_range") or {}).get("minimum_price") or {}
    final = price_range.get("final_price") or {}
    if final.get("value") is not None:
        price = float(final["value"])
        currency = final.get("currency") or CURRENCY

    category, subcategory = pick_categories(item.get("categories") or [])
    image = (item.get("small_image") or {}).get("url") or ""
    url_key = item.get("url_key") or ""
    handle = f"{url_key}.html" if url_key else ""

    return (
        (item.get("sku") or "").strip(),
        (item.get("name") or "").strip(),
        (item.get("manufacturer") or "").strip(),
        category,
        subcategory,
        price,
        currency,
        1 if item.get("stock_status") == "IN_STOCK" else 0,
        None,
        handle,
        image,
        f"{BASE}/{handle}" if handle else "",
        COUNTRY,
        now,
    )


def open_db(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    return conn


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Catalogo EPA Venezuela")
    parser.add_argument("--page-size", type=int, default=400)
    parser.add_argument("--delay", type=float, default=0.4,
                        help="segundos entre paginas")
    parser.add_argument("--max-pages", type=int, default=0,
                        help="limite de paginas (0 = todas)")
    parser.add_argument("--reset", action="store_true", help="borra la base")
    parser.add_argument("--rebuild-only", action="store_true",
                        help="no descarga: regenera el CSV desde el SQLite")
    parser.add_argument("--db", default="data/epa_ve.sqlite")
    parser.add_argument("--csv", default="data/epa_ve.csv")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s",
                        datefmt="%H:%M:%S")

    db_path = Path(args.db)
    csv_path = Path(args.csv)
    if args.reset and db_path.exists():
        db_path.unlink()

    conn = open_db(db_path)

    if args.rebuild_only:
        rows = export_csv(conn, csv_path)
        conn.close()
        log.info("CSV regenerado: %s filas en %s", rows, csv_path)
        return 0

    session = Session(db_path.parent / "_ve_cookies.txt", delay=args.delay)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    first = session.graphql(PRODUCTS_QUERY, {"page": 1, "size": args.page_size})
    total = first["data"]["products"]["total_count"]
    log.info("Productos en el catalogo: %s", total)

    pages = (total + args.page_size - 1) // args.page_size
    if args.max_pages:
        pages = min(pages, args.max_pages)
    log.info("Paginas a descargar: %s de %s articulos c/u", pages, args.page_size)

    seen: set[str] = set()
    inserted = 0
    for page in range(1, pages + 1):
        started = time.time()
        data = first if page == 1 else session.graphql(
            PRODUCTS_QUERY, {"page": page, "size": args.page_size}
        )
        items = data["data"]["products"]["items"] or []
        if not items:
            log.warning("Pagina %s vacia: fin", page)
            break

        rows = []
        for item in items:
            row = item_to_row(item, now)
            if not row[0] or row[0] in seen:
                continue
            seen.add(row[0])
            rows.append(row)

        conn.executemany(
            "INSERT OR REPLACE INTO catalog(sku, title, vendor, category, "
            "subcategory, price, currency, available, product_id, handle, "
            "image_url, url, country, updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            rows,
        )
        conn.commit()
        inserted += len(rows)
        log.info("Pagina %-3s %4s articulos | %6s acumulados | %4.1fs",
                 page, len(rows), inserted, time.time() - started)
        time.sleep(args.delay)

    conn.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)",
        ("generated_at", now),
    )
    conn.commit()

    unique = conn.execute("SELECT COUNT(*) FROM catalog").fetchone()[0]
    rows = export_csv(conn, csv_path)
    conn.close()
    if session.cookie_jar.exists():
        session.cookie_jar.unlink()
    log.info("Listo. %s codigos unicos en %s y %s filas en %s",
             unique, db_path, rows, csv_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
