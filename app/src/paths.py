#!/usr/bin/env python3
"""
Localiza (o construye) la base del catalogo segun la plataforma.

Escritorio: usa `data/epa_ve.sqlite` del repositorio.
APK / iOS: el catalogo viaja como CSV en los assets (texto) y se convierte en
SQLite en el almacenamiento propio de la app la primera vez que arranca,
porque los assets del APK son de solo lectura.

Solo se empaqueta el catalogo de Venezuela (`epa_ve.csv`).
"""

from __future__ import annotations

import csv
import logging
import os
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("paths")

DB_NAME = "epa_ve.sqlite"
CSV_GLOB = "epa_ve.csv"

CURRENCY_BY_COUNTRY = {
    "cr": "CRC",
    "ve": "USD",
    "gt": "GTQ",
    "sv": "USD",
    "hn": "HNL",
    "ni": "NIO",
    "pa": "USD",
    "do": "DOP",
}

HERE = Path(__file__).resolve().parent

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
CREATE INDEX IF NOT EXISTS idx_ean_sku ON ean_map(sku);
"""


def asset_dirs() -> list[Path]:
    """Carpetas donde puede estar el catalogo empaquetado."""
    dirs: list[Path] = []
    # En el APK, Flet indica la carpeta real de assets de la app.
    env_assets = os.environ.get("FLET_ASSETS_DIR")
    if env_assets:
        dirs.append(Path(env_assets))
    dirs.extend(
        [
            HERE / "assets",                 # APK: src/assets
            HERE,                            # junto al codigo
            HERE.parent.parent / "data",     # repositorio: epa-scanner/data
            Path.cwd() / "data",
            Path.cwd(),
        ]
    )
    return dirs


def _find(name: str) -> Path | None:
    for folder in asset_dirs():
        candidate = folder / name
        try:
            if candidate.is_file() and candidate.stat().st_size > 0:
                return candidate
        except OSError:
            continue
    return None


def _find_csvs_in(*folders: Path) -> list[Path]:
    """Todos los catalogos (un CSV por pais) que haya en esas carpetas."""
    found: dict[str, Path] = {}
    for folder in folders:
        for candidate in sorted(folder.glob(CSV_GLOB)):
            try:
                if candidate.is_file() and candidate.stat().st_size > 0:
                    found.setdefault(candidate.name, candidate)
            except OSError:
                continue
    return list(found.values())


def _find_csvs() -> list[Path]:
    return _find_csvs_in(*asset_dirs())


def _storable_dir() -> Path | None:
    """Carpeta escribible del dispositivo (en APK la entrega Flet)."""
    storage = os.environ.get("FLET_APP_STORAGE_DATA")
    if storage:
        target = Path(storage)
        target.mkdir(parents=True, exist_ok=True)
        return target
    return None


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    return conn


def _country_from_name(name: str) -> str:
    stem = Path(name).stem  # epa_ve
    return stem.split("_")[-1].upper() if "_" in stem else ""


def _read_rows(csv_path: Path) -> list[tuple]:
    country = _country_from_name(csv_path.name)
    default_currency = CURRENCY_BY_COUNTRY.get(country.lower(), "")
    rows: list[tuple] = []

    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            sku = (row.get("codigo") or row.get("codigo_epa") or "").strip()
            if not sku:
                continue
            try:
                price = float(row.get("precio") or "")
            except ValueError:
                price = None
            available = str(row.get("disponible") or "0").strip()
            rows.append((
                sku,
                row.get("nombre") or "",
                row.get("marca") or "",
                row.get("categoria") or "",
                row.get("subcategoria") or "",
                price,
                (row.get("moneda") or default_currency).strip(),
                1 if available in ("1", "True", "true") else 0,
                None,
                row.get("handle") or "",
                row.get("imagen") or "",
                row.get("enlace") or "",
                (row.get("pais") or country).strip(),
                row.get("actualizado") or "",
            ))
    return rows


def build_db_from_csvs(csv_paths: list[Path], db_path: Path) -> Path:
    """Convierte los CSV empaquetados en la base SQLite que consulta la app."""
    log.info("Creando base desde %s", [p.name for p in csv_paths])
    if db_path.exists():
        db_path.unlink()
    conn = _connect(db_path)

    total = 0
    for csv_path in csv_paths:
        rows = _read_rows(csv_path)
        conn.executemany(
            "INSERT OR REPLACE INTO catalog(sku, title, vendor, category, "
            "subcategory, price, currency, available, product_id, handle, "
            "image_url, url, country, updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            rows,
        )
        total += len(rows)
        log.info("  %s: %s articulos", csv_path.name, len(rows))

    conn.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)",
        ("catalog_rows", str(total)),
    )
    conn.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)",
        ("built_at", datetime.now(timezone.utc).isoformat(timespec="seconds")),
    )
    conn.commit()
    conn.close()
    log.info("Base lista: %s articulos en %s", total, db_path)
    return db_path


def database_path() -> Path:
    """Ruta de la base que debe abrir la app (creandola si hace falta)."""
    env = os.environ.get("EPA_DB")
    if env:
        return Path(env)

    storage = _storable_dir()
    if storage is not None:
        target = storage / DB_NAME
        if target.exists() and target.stat().st_size > 0:
            return target

        bundled = _find(DB_NAME)
        if bundled is not None:
            log.info("Copiando catalogo empaquetado a %s", target)
            tmp = target.with_name(DB_NAME + ".tmp")
            shutil.copyfile(bundled, tmp)
            os.replace(tmp, target)
            return target

        csvs = _find_csvs()
        if csvs:
            return build_db_from_csvs(csvs, target)
        return target

    bundled = _find(DB_NAME)
    if bundled is not None:
        return bundled

    csvs = _find_csvs()
    if csvs:
        return build_db_from_csvs(csvs, csvs[0].parent / DB_NAME)

    return HERE.parent.parent / "data" / DB_NAME


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(database_path())
