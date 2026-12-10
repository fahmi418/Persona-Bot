import pytest
from sqlalchemy import select

from engine.db import Message
from engine.emoji import limit_emojis, policy_for
from tests.test_engine import connect_telegram, consent, tg_say


@pytest.mark.parametrize("tone, expected", [
    (["Formal & Profesional"], 0),
    (["Formal & Profesional", "Ramah & Kasual"], 1),
    (["Ramah & Kasual", "Empatis & Edukatif"], 3),
    (["Empatis & Edukatif"], 2),
    ([], 2),
])
def test_policy_from_tone(tone, expected):
    assert policy_for(tone).max_per_reply == expected


def test_limit_keeps_first_n_and_tidies_spacing():
    assert limit_emojis("Halo 😊 kak 🙏 siap 👍 !", 2) == "Halo 😊 kak 🙏 siap!"
    assert limit_emojis("Halo 😊", 0) == "Halo"
    assert limit_emojis("Halo 😊", 1) == "Halo 😊"


def test_limit_treats_zwj_skin_tone_and_flags_as_one_emoji():
    assert limit_emojis("👨‍👩‍👧 👍🏽 🇮🇩 ok", 3) == "👨‍👩‍👧 👍🏽 🇮🇩 ok"
    assert limit_emojis("👍🏽🇮🇩", 1) == "👍🏽"


def test_plain_text_and_symbols_are_untouched():
    text = "Harga Rp10.000 (3x) #1 - 100% ok. © 2026"
    assert limit_emojis(text, 0) == text


def test_prompt_rule_mentions_limit_and_serious_topics():
    assert "maksimal 3" in policy_for(["Kasual"]).prompt_rule()
    assert "Jangan memakai emoji" in policy_for(["Formal"]).prompt_rule()


def test_reply_emojis_are_capped_end_to_end(api, client_id, engine, llm):
    """Persona dari formulir bertone 'Ramah & Kasual' + 'Empatis' -> maks 3."""
    aid = connect_telegram(api, client_id)["id"]
    consent(api, engine, aid)
    llm.script = ["Halo kak 😊🙏👍✨😅 siap dibantu 🎉"]
    tg_say(api, engine, aid, "Halo", 2)
    with engine.session() as db:
        reply = db.scalars(select(Message).where(Message.role == "assistant")).all()[-1].content
    assert reply == "Halo kak 😊🙏👍 siap dibantu"
    assert "maksimal 3" in llm.calls[0][0]
