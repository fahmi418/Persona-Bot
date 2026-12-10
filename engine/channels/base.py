import logging
import time
from dataclasses import dataclass, field
from typing import Callable

import httpx

log = logging.getLogger(__name__)


class ChannelError(Exception):
    """Gagal berkomunikasi dengan platform kanal (kredensial salah, API menolak, dsb.)."""


@dataclass
class AttachmentRef:
    """Rujukan lampiran dari platform; byte diunduh nanti, setelah pengguna setuju (consent)."""

    kind: str  # 'image' | 'document'
    mime: str = ""
    filename: str = ""
    url: str = ""
    file_id: str = ""  # Telegram file_id / WhatsApp media_id
    data: bytes | None = None  # sudah ada (upload web)


@dataclass
class Incoming:
    """Satu pesan masuk dari end-user, sudah dinormalisasi lintas kanal."""

    channel_account_id: str
    end_user_ref: str
    text: str
    message_id: str | None = None
    ip: str | None = None
    attachments: list[AttachmentRef] = field(default_factory=list)


def chunk_text(text: str, limit: int) -> list[str]:
    """Pecah teks panjang di batas baris/kata; `limit` dalam byte UTF-8."""
    chunks, rest = [], text.strip()
    while rest:
        if len(rest.encode()) <= limit:
            chunks.append(rest)
            break
        cut = len(rest)
        while len(rest[:cut].encode()) > limit:
            cut -= 1
        window = rest[:cut]
        split = max(window.rfind("\n"), window.rfind(" "))
        if split < cut // 2:
            split = cut
        chunks.append(rest[:split].strip())
        rest = rest[split:].strip()
    return [c for c in chunks if c]


class ChannelAdapter:
    name = ""
    max_bytes = 4000

    def __init__(
        self,
        http: httpx.Client,
        graph_version: str = "v21.0",
        retry_delay: float = 1.0,
        max_download: int = 10 * 1024 * 1024,
        url_check: Callable[[str], None] | None = None,
        bridge_url: str = "",
        bridge_token: str = "",
    ):
        self.http = http
        self.graph_version = graph_version
        self.retry_delay = retry_delay
        self.max_download = max_download
        self.url_check = url_check
        self.bridge_url = bridge_url.rstrip("/")
        self.bridge_token = bridge_token

    def send(self, creds: dict, recipient: str, text: str) -> None:
        for part in chunk_text(text, self.max_bytes):
            self._send_one(creds, recipient, part)

    def _send_one(self, creds: dict, recipient: str, text: str) -> None:
        raise NotImplementedError

    def verify(self, creds: dict) -> tuple[str, str]:
        """Cek kredensial ke platform. Return (external_id, label)."""
        raise NotImplementedError

    def typing(self, creds: dict, recipient: str, message_id: str | None = None) -> None:
        """Tampilkan indikator 'sedang mengetik' (best effort; bawaan: tidak melakukan apa-apa)."""

    def download(self, creds: dict, ref: AttachmentRef) -> tuple[bytes, str]:
        """Unduh lampiran. Return (byte, mime)."""
        if ref.data is not None:
            return ref.data, ref.mime
        raise ChannelError(f"{self.name}: unduh lampiran tidak didukung")

    def fetch_bytes(self, url: str, headers: dict | None = None) -> tuple[bytes, str]:
        """GET dengan batas ukuran; URL harus publik (bukan alamat internal)."""
        if self.url_check:
            try:
                self.url_check(url)
            except Exception as exc:
                raise ChannelError(f"{self.name}: URL lampiran ditolak ({exc})") from exc
        try:
            with self.http.stream("GET", url, headers=headers or {}, timeout=30, follow_redirects=False) as resp:
                if resp.status_code >= 300:
                    raise ChannelError(f"{self.name}: unduh lampiran gagal HTTP {resp.status_code}")
                if int(resp.headers.get("content-length") or 0) > self.max_download:
                    raise ChannelError(f"{self.name}: lampiran terlalu besar")
                body = bytearray()
                for chunk in resp.iter_bytes():
                    body += chunk
                    if len(body) > self.max_download:
                        raise ChannelError(f"{self.name}: lampiran terlalu besar")
                return bytes(body), resp.headers.get("content-type", "").split(";")[0].strip()
        except httpx.HTTPError as exc:
            raise ChannelError(f"{self.name}: koneksi unduh gagal ({type(exc).__name__})") from exc

    def request(self, method: str, url: str, **kwargs) -> dict:
        """HTTP call dengan satu kali retry untuk 429/5xx; lempar ChannelError bila gagal."""
        for attempt in (1, 2):
            try:
                resp = self.http.request(method, url, **kwargs)
            except httpx.HTTPError as exc:
                if attempt == 2:
                    raise ChannelError(f"{self.name}: koneksi gagal ({type(exc).__name__})") from exc
            else:
                if resp.status_code < 400:
                    return resp.json() if resp.content else {}
                if attempt == 2 or resp.status_code not in (429, 500, 502, 503, 504):
                    raise ChannelError(f"{self.name}: HTTP {resp.status_code} {resp.text[:300]}")
            time.sleep(self.retry_delay)
        raise ChannelError(f"{self.name}: gagal")
