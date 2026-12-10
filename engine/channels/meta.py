"""Instagram DM, Facebook Messenger, dan WhatsApp Cloud API (semua lewat webhook Meta)."""

from .base import AttachmentRef, ChannelAdapter, ChannelError, Incoming

UNSUPPORTED_REPLY = "Maaf, aku baru bisa membaca pesan teks ya."


class InstagramAdapter(ChannelAdapter):
    """Instagram Messaging API, dua jenis token:

    IG...  Instagram Login -> graph.instagram.com/me
    EAA... Facebook Login for Business -> graph.facebook.com/{ig_id} (ig_id wajib diisi)
    """

    name = "instagram"
    max_bytes = 950  # batas Instagram: 1000 byte per pesan teks

    def _base(self, creds: dict) -> str:
        host = "graph.facebook.com" if self._is_facebook(creds) else "graph.instagram.com"
        return creds.get("api_base") or f"https://{host}/{self.graph_version}"

    @staticmethod
    def _is_facebook(creds: dict) -> bool:
        return creds.get("access_token", "").startswith("EAA")

    def _node(self, creds: dict) -> str:
        return creds.get("ig_id", "") if self._is_facebook(creds) else "me"

    def _auth(self, creds: dict) -> dict:
        return {"Authorization": f"Bearer {creds['access_token']}"}

    def _send_one(self, creds: dict, recipient: str, text: str) -> None:
        self.request(
            "POST",
            f"{self._base(creds)}/{self._node(creds)}/messages",
            headers=self._auth(creds),
            json={"recipient": {"id": recipient}, "message": {"text": text}},
        )

    def typing(self, creds: dict, recipient: str, message_id: str | None = None) -> None:
        self.request(
            "POST", f"{self._base(creds)}/{self._node(creds)}/messages", headers=self._auth(creds),
            json={"recipient": {"id": recipient}, "sender_action": "typing_on"},
        )

    def download(self, creds: dict, ref: AttachmentRef) -> tuple[bytes, str]:
        if ref.data is not None:
            return ref.data, ref.mime
        data, ctype = self.fetch_bytes(ref.url)
        return data, ref.mime or ctype

    def verify(self, creds: dict) -> tuple[str, str]:
        if not creds.get("access_token"):
            raise ChannelError("instagram: access_token wajib diisi")
        if self._is_facebook(creds):
            ig_id = creds.get("ig_id", "").strip()
            if not ig_id.isdigit():
                raise ChannelError("instagram: token EAA butuh ID akun Instagram (angka)")
            info = self.request(
                "GET", f"{self._base(creds)}/{ig_id}", headers=self._auth(creds), params={"fields": "id,username"}
            )
            if not info.get("id"):
                raise ChannelError("instagram: akun tidak bisa dibaca dengan token ini")
            return str(info["id"]), f"@{info.get('username', '')}"
        me = self.request(
            "GET", f"{self._base(creds)}/me", headers=self._auth(creds), params={"fields": "user_id,username"}
        )
        ig_id = me.get("user_id") or me.get("id")
        if not ig_id:
            raise ChannelError(f"instagram: respons tidak memuat id akun: {me}")
        return str(ig_id), f"@{me.get('username', '')}"


class MessengerAdapter(ChannelAdapter):
    """Facebook Messenger (Page access token)."""

    name = "messenger"
    max_bytes = 1900  # batas Messenger: 2000 karakter

    def _base(self, creds: dict) -> str:
        return creds.get("api_base") or f"https://graph.facebook.com/{self.graph_version}"

    def _send_one(self, creds: dict, recipient: str, text: str) -> None:
        self.request(
            "POST",
            f"{self._base(creds)}/me/messages",
            params={"access_token": creds["access_token"]},
            json={"recipient": {"id": recipient}, "messaging_type": "RESPONSE", "message": {"text": text}},
        )

    def typing(self, creds: dict, recipient: str, message_id: str | None = None) -> None:
        self.request(
            "POST", f"{self._base(creds)}/me/messages", params={"access_token": creds["access_token"]},
            json={"recipient": {"id": recipient}, "sender_action": "typing_on"},
        )

    def download(self, creds: dict, ref: AttachmentRef) -> tuple[bytes, str]:
        if ref.data is not None:
            return ref.data, ref.mime
        data, ctype = self.fetch_bytes(ref.url)
        return data, ref.mime or ctype

    def verify(self, creds: dict) -> tuple[str, str]:
        if not creds.get("access_token"):
            raise ChannelError("messenger: access_token (Page) wajib diisi")
        me = self.request("GET", f"{self._base(creds)}/me", params={"access_token": creds["access_token"]})
        if not me.get("id"):
            raise ChannelError(f"messenger: respons tidak memuat id page: {me}")
        return str(me["id"]), me.get("name", "")


class WhatsAppAdapter(ChannelAdapter):
    """WhatsApp Business Cloud API. external_id = phone_number_id."""

    name = "whatsapp"
    max_bytes = 4000

    def _base(self, creds: dict) -> str:
        return creds.get("api_base") or f"https://graph.facebook.com/{self.graph_version}"

    def _auth(self, creds: dict) -> dict:
        return {"Authorization": f"Bearer {creds['access_token']}"}

    def _send_one(self, creds: dict, recipient: str, text: str) -> None:
        self.request(
            "POST",
            f"{self._base(creds)}/{creds['phone_number_id']}/messages",
            headers=self._auth(creds),
            json={"messaging_product": "whatsapp", "to": recipient, "type": "text", "text": {"body": text}},
        )

    def typing(self, creds: dict, recipient: str, message_id: str | None = None) -> None:
        """WhatsApp: indikator mengetik menempel pada tanda 'dibaca' untuk pesan masuk terakhir."""
        if not message_id:
            return
        self.request(
            "POST", f"{self._base(creds)}/{creds['phone_number_id']}/messages", headers=self._auth(creds),
            json={"messaging_product": "whatsapp", "status": "read", "message_id": message_id,
                  "typing_indicator": {"type": "text"}},
        )

    def download(self, creds: dict, ref: AttachmentRef) -> tuple[bytes, str]:
        if ref.data is not None:
            return ref.data, ref.mime
        info = self.request("GET", f"{self._base(creds)}/{ref.file_id}", headers=self._auth(creds))
        if not info.get("url"):
            raise ChannelError("whatsapp: media tidak punya url")
        data, ctype = self.fetch_bytes(info["url"], headers=self._auth(creds))
        return data, ref.mime or info.get("mime_type") or ctype

    def verify(self, creds: dict) -> tuple[str, str]:
        if not creds.get("access_token") or not creds.get("phone_number_id"):
            raise ChannelError("whatsapp: access_token dan phone_number_id wajib diisi")
        info = self.request(
            "GET",
            f"{self._base(creds)}/{creds['phone_number_id']}",
            headers=self._auth(creds),
            params={"fields": "display_phone_number,verified_name"},
        )
        return str(creds["phone_number_id"]), info.get("display_phone_number", "")


def meta_account_keys(payload: dict) -> list[str]:
    """external_id akun yang disebut payload webhook (untuk lookup dan verifikasi tanda tangan)."""
    keys = []
    for entry in payload.get("entry", []):
        if payload.get("object") == "whatsapp_business_account":
            for change in entry.get("changes", []):
                pid = change.get("value", {}).get("metadata", {}).get("phone_number_id")
                if pid:
                    keys.append(str(pid))
        elif entry.get("id"):
            keys.append(str(entry["id"]))
    return keys


def parse_messaging(payload: dict, accounts: dict[str, str]) -> tuple[list[Incoming], list[tuple[str, str]]]:
    """Parse payload Instagram (`object=instagram`) atau Messenger (`object=page`).

    accounts: external_id -> channel_account_id. Return (pesan, [(account_id, user_id) untuk non-teks]).
    """
    incoming, unsupported = [], []
    for entry in payload.get("entry", []):
        account_id = accounts.get(str(entry.get("id")))
        if not account_id:
            continue
        for event in entry.get("messaging", []):
            message = event.get("message")
            sender = str(event.get("sender", {}).get("id", ""))
            if not message or message.get("is_echo") or not sender or sender == str(entry["id"]):
                continue
            refs = [
                AttachmentRef("image" if a.get("type") == "image" else "document", url=a["payload"]["url"])
                for a in message.get("attachments", [])
                if a.get("type") in ("image", "file") and a.get("payload", {}).get("url")
            ]
            if message.get("text") or refs:
                incoming.append(Incoming(account_id, sender, message.get("text", ""), message.get("mid"), attachments=refs))
            else:
                unsupported.append((account_id, sender))
    return incoming, unsupported


def parse_whatsapp(payload: dict, accounts: dict[str, str]) -> tuple[list[Incoming], list[tuple[str, str]]]:
    incoming, unsupported = [], []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            account_id = accounts.get(str(value.get("metadata", {}).get("phone_number_id")))
            if not account_id:
                continue
            for msg in value.get("messages", []):
                sender = str(msg.get("from", ""))
                media = msg.get(msg["type"], {}) if msg.get("type") in ("image", "document") else None
                if msg.get("type") == "text" and msg.get("text", {}).get("body"):
                    incoming.append(Incoming(account_id, sender, msg["text"]["body"], msg.get("id")))
                elif media and media.get("id"):
                    ref = AttachmentRef(msg["type"], media.get("mime_type", ""), media.get("filename", ""), file_id=media["id"])
                    incoming.append(Incoming(account_id, sender, media.get("caption", ""), msg.get("id"), attachments=[ref]))
                elif sender:
                    unsupported.append((account_id, sender))
    return incoming, unsupported
