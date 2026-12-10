"""Telegram long polling untuk dev lokal tanpa URL HTTPS publik.

Pakai: python -m engine.polling <channel_account_id>
Webhook bot dimatikan selama polling; dipasang lagi saat connect_channel dengan PUBLIC_BASE_URL https.
"""

import logging
import sys
import time
import uuid

from .channels import ChannelError
from .channels.telegram import UNSUPPORTED_REPLY, TelegramAdapter, parse_update
from .config import Settings
from .core import Engine
from .db import ChannelAccount
from .llm import build_llm
from .memory import make_store

log = logging.getLogger(__name__)


def poll(engine: Engine, account_id: str, max_cycles: int | None = None) -> None:
    with engine.session() as db:
        acct = db.get(ChannelAccount, uuid.UUID(account_id))
        if acct is None or acct.channel != "telegram":
            raise SystemExit("Akun Telegram tidak ditemukan")
        creds = engine.box.decrypt(acct.credentials_enc)
    adapter: TelegramAdapter = engine.channels["telegram"]
    adapter.delete_webhook(creds)
    offset, cycles = None, 0
    while max_cycles is None or cycles < max_cycles:
        cycles += 1
        try:
            updates = adapter.get_updates(creds, offset)
        except ChannelError as exc:
            log.error("getUpdates gagal: %s", exc)
            time.sleep(3)
            continue
        for update in updates:
            offset = update["update_id"] + 1
            incoming, unsupported_chat = parse_update(account_id, update)
            if incoming:
                engine.handle_and_send(incoming)
            elif unsupported_chat:
                engine.notify_unsupported(account_id, unsupported_chat, UNSUPPORTED_REPLY)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    if len(sys.argv) != 2:
        raise SystemExit("Pemakaian: python -m engine.polling <channel_account_id>")
    settings = Settings.from_env()
    engine = Engine(settings, build_llm(settings), make_store(settings.redis_url))
    poll(engine, sys.argv[1])


if __name__ == "__main__":
    main()
