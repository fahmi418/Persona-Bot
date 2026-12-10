from sqlalchemy import select

from engine.db import Client, make_session_factory, postgres_options
from scripts.pindah_db import copy_database


def test_prepared_statements_off_only_for_transaction_pooler():
    base = "postgresql+psycopg://postgres.ref:pw@aws-0-x.pooler.supabase.com"
    assert postgres_options(f"{base}:6543/postgres")["connect_args"] == {"prepare_threshold": None}
    assert "connect_args" not in postgres_options(f"{base}:5432/postgres")


def test_copy_database_is_repeatable(tmp_path):
    src, dst = f"sqlite:///{tmp_path / 'a.db'}", f"sqlite:///{tmp_path / 'b.db'}"
    with make_session_factory(src)() as db:
        db.add(Client(company_name="Rani", contact_person="Rani", contact_email="r@x.id"))
        db.commit()
    assert copy_database(src, dst)["clients"] == 1
    assert copy_database(src, dst)["clients"] == 0
    with make_session_factory(dst)() as db:
        assert db.scalars(select(Client.company_name)).all() == ["Rani"]
