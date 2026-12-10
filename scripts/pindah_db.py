"""Salin data dari SQLite lokal ke database di DATABASE_URL (mis. Supabase).

Pakai:  python scripts/pindah_db.py [sqlite:///./persona.db]
Aman diulang: baris dengan id yang sudah ada dilewati. Sumber tidak diubah.
ENCRYPTION_KEY harus sama dengan yang dipakai sebelumnya agar token kanal tetap terbaca.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import insert, select

from engine.config import Settings
from engine.db import Base, make_session_factory


def copy_database(source_url: str, target_url: str) -> dict[str, int]:
    source = make_session_factory(source_url).kw["bind"]
    target = make_session_factory(target_url).kw["bind"]
    copied: dict[str, int] = {}
    with source.connect() as src, target.begin() as dst:
        for table in Base.metadata.sorted_tables:  # urutan mengikuti foreign key
            existing = set(dst.execute(select(table.c.id)).scalars())
            rows = [dict(r) for r in src.execute(select(table)).mappings() if r["id"] not in existing]
            if rows:
                dst.execute(insert(table), rows)
            copied[table.name] = len(rows)
    return copied


if __name__ == "__main__":
    source_url = sys.argv[1] if len(sys.argv) > 1 else "sqlite:///./persona.db"
    target_url = Settings.from_env().database_url
    if target_url.startswith("sqlite"):
        raise SystemExit("DATABASE_URL di .env masih SQLite. Isi dulu dengan connection string Supabase.")
    for name, count in copy_database(source_url, target_url).items():
        print(f"{name}: {count} baris disalin")
