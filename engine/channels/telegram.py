from .base import AttachmentRef, ChannelAdapter, ChannelError, Incoming

API = "https://api.telegram.org"
UNSUPPORTED_REPLY = "Maaf, aku baru bisa membaca pesan teks ya."


class TelegramAdapter(ChannelAdapter):
    name = "telegram"
    max_bytes = 4000

    def _url(self, creds: dict, method: str) -> str:
        return f"{API}/bot{creds['bot_token']}/{method}"

    def _send_one(self, creds: dict, recipient: str, text: str) -> None:
        self.request("POST", self._url(creds, "sendMessage"), json={"chat_id": recipient, "text": text})

    def verify(self, creds: dict) -> tuple[str, str]:
        if not creds.get("bot_token"):
            raise ChannelError("telegram: bot_token wajib diisi")
        me = self.request("GET", self._url(creds, "getMe"))
        if not me.get("ok"):
            raise ChannelError("telegram: token ditolak")
        bot = me["result"]
        return str(bot["id"]), f"@{bot.get('username', '')}"

    def typing(self, creds: dict, recipient: str, message_id: str | None = None) -> None:
        self.request("POST", self._url(creds, "sendChatAction"), json={"chat_id": recipient, "action": "typing"})

    def download(self, creds: dict, ref: AttachmentRef) -> tuple[bytes, str]:
        if ref.data is not None:
            return ref.data, ref.mime
        info = self.request("GET", self._url(creds, "getFile"), params={"file_id": ref.file_id})
        path = info.get("result", {}).get("file_path")
        if not path:
            raise ChannelError("telegram: getFile tidak memberi file_path")
        data, ctype = self.fetch_bytes(f"{API}/file/bot{creds['bot_token']}/{path}")
        return data, ref.mime or ctype

    def set_webhook(self, creds: dict, url: str) -> None:
        body = {"url": url, "secret_token": creds["webhook_secret"], "allowed_updates": ["message"]}
        res = self.request("POST", self._url(creds, "setWebhook"), json=body)
        if not res.get("ok"):
            raise ChannelError(f"telegram: setWebhook gagal: {res}")

    def delete_webhook(self, creds: dict) -> None:
        self.request("POST", self._url(creds, "deleteWebhook"))

    def get_updates(self, creds: dict, offset: int | None, timeout: int = 25) -> list[dict]:
        body = {"timeout": timeout, "allowed_updates": ["message"]}
        if offset is not None:
            body["offset"] = offset
        return self.request("POST", self._url(creds, "getUpdates"), json=body, timeout=timeout + 10).get("result", [])


def group_chatid_request(update: dict) -> str | None:
    """Perintah /chatid di grup: dipakai untuk mencari TEAM_CHAT_ID."""
    msg = update.get("message") or {}
    chat = msg.get("chat", {})
    command = (msg.get("text") or "").strip().split(" ")[0].split("@")[0].lower()
    if chat.get("type") in ("group", "supergroup") and command == "/chatid":
        return str(chat["id"])
    return None


def parse_update(account_id: str, update: dict) -> tuple[Incoming | None, str | None]:
    """Return (pesan untuk pipeline, chat_id yang perlu diberi catatan 'tidak didukung')."""
    msg = update.get("message")
    if not msg or msg.get("chat", {}).get("type") != "private" or msg.get("from", {}).get("is_bot"):
        return None, None
    chat_id = str(msg["chat"]["id"])
    text = msg.get("text")
    attachment = _attachment(msg)
    if attachment:
        return Incoming(account_id, chat_id, msg.get("caption", ""), f"{update.get('update_id')}", attachments=[attachment]), None
    if not text:
        return None, chat_id
    if text.strip().lower().startswith("/start"):
        text = "Halo"
    return Incoming(account_id, chat_id, text, f"{update.get('update_id')}"), None


def _attachment(msg: dict) -> AttachmentRef | None:
    photos = [p for p in msg.get("photo") or [] if p.get("file_id")]
    if photos:
        largest = max(photos, key=lambda p: p.get("file_size", 0) or p.get("width", 0))
        return AttachmentRef("image", "image/jpeg", file_id=largest["file_id"])
    doc = msg.get("document") or {}
    if doc.get("file_id"):
        return AttachmentRef("document", doc.get("mime_type", ""), doc.get("file_name", ""), file_id=doc["file_id"])
    return None
