import sqlite3

import pytest
from sqlalchemy import select

from engine.db import Client, ClientIntakeForm, make_session_factory
from engine.services import form_from_row, save_intake, upsert_client
from engine.schemas import ClientInfo, CloneProfile, PersonaConfig


def old_database(path):
    """Database dari versi sebelum kolom clone_profile dan provider ada."""
    factory = make_session_factory(f"sqlite:///{path}")
    factory.kw["bind"].dispose()
    con = sqlite3.connect(path)
    for table, column in (("client_intake_forms", "clone_profile"), ("messages", "provider")):
        con.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    con.commit()
    cols = lambda t: {r[1] for r in con.execute(f"pragma table_info({t})")}
    assert "clone_profile" not in cols("client_intake_forms") and "provider" not in cols("messages")
    con.close()


def test_old_database_gets_missing_columns_and_keeps_its_rows(tmp_path):
    path = tmp_path / "lama.db"
    old_database(path)
    con = sqlite3.connect(path)
    con.execute("insert into clients (id, company_name, contact_person, contact_email, position, industry, phone, created_at) "
                "values ('11111111111111111111111111111111','Lama','L','lama@x.id','','','','2026-01-01 00:00:00')")
    con.commit(); con.close()

    factory = make_session_factory(f"sqlite:///{path}")
    con = sqlite3.connect(path)
    assert "clone_profile" in {r[1] for r in con.execute("pragma table_info(client_intake_forms)")}
    assert "provider" in {r[1] for r in con.execute("pragma table_info(messages)")}
    assert con.execute("select count(*) from clients").fetchone() == (1,)
    con.close()

    with factory() as db:
        client = upsert_client(db, ClientInfo(company_name="Lama", contact_person="L", contact_email="lama@x.id"))
        row = save_intake(db, client, PersonaConfig(
            persona_name="Rani", primary_goal=["x"], tone_style=["Santai"], clone_profile=CloneProfile(owner_name="Rani")))
        db.commit()
        assert form_from_row(client, row).persona.clone_profile.owner_name == "Rani"


def test_rows_written_before_the_migration_read_as_empty_not_error(tmp_path):
    path = tmp_path / "lama2.db"
    old_database(path)
    con = sqlite3.connect(path)
    con.execute("insert into clients values ('22222222222222222222222222222222','C','P','c@x.id','','','','2026-01-01 00:00:00')")
    con.execute("insert into client_intake_forms (id, client_id, persona_name, primary_goal, tone_style, keywords, dos_and_donts, off_limit_topics, handover_triggers, channels, is_active, created_at) "
                "values ('33333333333333333333333333333333','22222222222222222222222222222222','Bud','g','t','[]','{}','[]','{}','[]',1,'2026-01-01 00:00:00')")
    con.commit(); con.close()
    factory = make_session_factory(f"sqlite:///{path}")
    with factory() as db:
        row = db.scalars(select(ClientIntakeForm)).one()
        assert row.clone_profile is None
        client = db.get(Client, row.client_id)
        assert form_from_row(client, row).persona.clone_profile is None


def test_current_database_is_left_alone(tmp_path):
    from engine.db import add_missing_columns

    factory = make_session_factory(f"sqlite:///{tmp_path / 'baru.db'}")
    assert add_missing_columns(factory.kw["bind"]) == []
