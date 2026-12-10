"""WhatsApp lewat wa-bridge Node.js (Baileys), bukan API resmi WhatsApp."""

import httpx

from .base import AttachmentRef, ChannelAdapter, ChannelError, Incoming


class BaileysAdapter(ChannelAdapter):
    name = "whatsapp_baileys"
    max_bytes = 4000

    def _base(self, creds: dict) -> str:
        return (creds.get("bridge_url") or self.bridge_url).rstrip("/")

    def _headers(self, creds: dict) -> dict:
        token = creds.get("bridge_token") or self.bridge_token
        return {"Authorization": f"Bearer {token}"} if token else {}

    def _session(self, creds: dict) -> str:
        session_id = creds.get("session_id")
        if not session_id:
            raise ChannelError("whatsapp baileys: session_id tidak ada di kredensial")
        return str(session_id)

    def _call(self, creds: dict, method: str, path: str, **kwargs) -> dict:
        url = f"{self._base(creds)}/sessions/{self._session(creds)}{path}"
        return self.request(method, url, headers=self._headers(creds), **kwargs)

    def _send_one(self, creds: dict, recipient: str, text: str) -> None:
        self._call(creds, "POST", "/send", json={"to": recipient, "text": text})

    def typing(self, creds: dict, recipient: str, message_id: str | None = None) -> None:
        self._call(creds, "POST", "/typing", json={"to": recipient})

    def connect(self, creds: dict, webhook_url: str | None = None, webhook_path: str | None = None) -> dict:
        body: dict = {}
        if webhook_url:
            body["webhook_url"] = webhook_url
        if webhook_path:
            body["webhook_path"] = webhook_path
        if creds.get("webhook_secret"):
            body["webhook_secret"] = creds["webhook_secret"]
        return self._call(creds, "POST", "/connect", json=body)

    def status(self, creds: dict) -> dict:
        return self._call(creds, "GET", "/status")

    def logout(self, creds: dict) -> dict:
        return self._call(creds, "POST", "/logout")

    def verify(self, creds: dict) -> tuple[str, str]:
        state = self.status(creds)
        if state.get("status") != "connected":
            raise ChannelError(f"whatsapp baileys: belum terhubung (status: {state.get('status')})")
        return str(state.get("phone") or self._session(creds)), str(state.get("name") or "")

    def download(self, creds: dict, ref: AttachmentRef) -> tuple[bytes, str]:
        if ref.data is not None:
            return ref.data, ref.mime
        url = f"{self._base(creds)}/sessions/{self._session(creds)}/media/{ref.file_id}"
        try:
            with self.http.stream("GET", url, headers=self._headers(creds), timeout=30) as resp:
                if resp.status_code >= 400:
                    raise ChannelError(f"whatsapp baileys: unduh media HTTP {resp.status_code}")
                if int(resp.headers.get("content-length") or 0) > self.max_download:
                    raise ChannelError("whatsapp baileys: lampiran terlalu besar")
                body = bytearray()
                for chunk in resp.iter_bytes():
                    body += chunk
                    if len(body) > self.max_download:
                        raise ChannelError("whatsapp baileys: lampiran terlalu besar")
                mime = ref.mime or resp.headers.get("content-type", "").split(";")[0].strip()
                return bytes(body), mime
        except httpx.HTTPError as exc:
            raise ChannelError(f"whatsapp baileys: koneksi unduh gagal ({type(exc).__name__})") from exc


def parse_baileys(account_id: str, payload: dict) -> list[Incoming]:
    incoming = []
    for item in payload.get("messages") or []:
        sender = str(item.get("from") or "").strip()
        if not sender:
            continue
        refs = [
            AttachmentRef(
                str(media.get("kind") or "document"),
                str(media.get("mime") or ""),
                str(media.get("filename") or ""),
                file_id=str(media.get("id")),
            )
            for media in item.get("media") or []
            if media.get("id")
        ]
        text = str(item.get("text") or "")
        if text or refs:
            incoming.append(Incoming(account_id, sender, text, item.get("id"), attachments=refs))
    return incoming
