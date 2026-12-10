import hashlib
import hmac
import json
import logging

from cryptography.fernet import Fernet, InvalidToken

log = logging.getLogger(__name__)


class SecretBox:
    """Enkripsi kredensial kanal (token bot, access token) di database.

    Tanpa ENCRYPTION_KEY, kredensial disimpan apa adanya (hanya untuk dev).
    Buat key: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    """

    def __init__(self, key: str = ""):
        self._fernet = Fernet(key.encode()) if key else None
        if not key:
            log.warning("ENCRYPTION_KEY kosong: kredensial kanal disimpan tanpa enkripsi.")

    def encrypt(self, data: dict) -> str:
        raw = json.dumps(data)
        if self._fernet:
            return "enc:" + self._fernet.encrypt(raw.encode()).decode()
        return "plain:" + raw

    def decrypt(self, stored: str) -> dict:
        if not stored:
            return {}
        if stored.startswith("plain:"):
            return json.loads(stored[6:])
        if not self._fernet:
            raise ValueError("Kredensial terenkripsi tetapi ENCRYPTION_KEY belum diatur")
        try:
            return json.loads(self._fernet.decrypt(stored[4:].encode()))
        except InvalidToken as exc:
            raise ValueError("ENCRYPTION_KEY tidak cocok dengan data tersimpan") from exc


def verify_meta_signature(secret: str, body: bytes, header: str | None) -> bool:
    """Validasi header X-Hub-Signature-256 (HMAC-SHA256 dari body mentah)."""
    if not secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header[7:])


def safe_equals(a: str, b: str) -> bool:
    return bool(a) and bool(b) and hmac.compare_digest(a.encode(), b.encode())
