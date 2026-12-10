import hashlib
import json
import re

import httpx
import pytest
from fastapi.testclient import TestClient

from engine.app import create_app
from engine.config import Settings
from engine.llm import LLMError, LLMResult
from tests.test_docx_parser import FILLED, SIGNATURE, fill

ADMIN = {"x-api-key": "adm"}
APP_SECRET = "appsecret"
PUBLIC_IP = "93.184.216.34"


class FakeLLM:
    """Balasan berurutan; item berupa Exception akan dilempar. Habis -> balasan default."""

    def __init__(self):
        self.script: list = []
        self.provider = "gemini"
        self.calls: list[tuple[str, list[dict]]] = []

    def complete(self, system, messages, tools=None):
        self.calls.append((system, [dict(m) for m in messages]))
        item = self.script.pop(0) if self.script else "Ini jawaban dari bot."
        if isinstance(item, Exception):
            raise item
        return LLMResult(item, tokens=10, provider=self.provider)


class FakeEmbedder:
    """Bag-of-words ter-hash: teks dengan kata sama punya cosine tinggi. Deterministik, tanpa jaringan."""

    DIM = 256

    def __init__(self):
        self.calls = 0
        self.fail = False

    def embed(self, texts):
        from engine.knowledge import EmbeddingError

        self.calls += 1
        if self.fail:
            raise EmbeddingError("embedding mati")
        out = []
        for text in texts:
            vec = [0.0] * self.DIM
            for word in re.findall(r"\w{3,}", text.lower()):
                vec[int(hashlib.md5(word.encode()).hexdigest(), 16) % self.DIM] += 1.0
            out.append(vec)
        return out


class FakePlatforms:
    """Mensimulasikan API Telegram dan Meta (+ CDN lampiran); mencatat setiap request keluar."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.files: dict[str, tuple[bytes, str]] = {}  # url -> (byte, content-type)
        self.media_info: dict[str, dict] = {}  # WhatsApp media id -> respons Graph
        self.fail_typing = False
        self.bridge_status = "qr"
        self.bridge_media: dict[str, tuple[bytes, str]] = {}

    def add_telegram_file(self, file_id: str, data: bytes, ctype: str, token: str = "123:abc") -> None:
        self.files[f"https://api.telegram.org/file/bot{token}/files/{file_id}"] = (data, ctype)

    def add_bridge_media(self, media_id: str, data: bytes, ctype: str) -> None:
        self.bridge_media[media_id] = (data, ctype)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if url in self.files:
            data, ctype = self.files[url]
            return httpx.Response(200, content=data, headers={"content-type": ctype})
        if "bridge.test/sessions/" in url:
            path = url.split("bridge.test", 1)[1]
            session_id = path.split("/")[2]
            if request.method == "POST" and path.endswith("/connect"):
                self.bridge_status = "qr"
                return httpx.Response(200, json={"session_id": session_id, "status": "qr", "qr": "data:image/png;base64,AAA", "phone": None, "name": None})
            if request.method == "GET" and path.endswith("/status"):
                return httpx.Response(200, json={
                    "session_id": session_id, "status": self.bridge_status,
                    "qr": "data:image/png;base64,AAA" if self.bridge_status == "qr" else None,
                    "phone": "628111" if self.bridge_status == "connected" else None,
                    "name": "Kopi" if self.bridge_status == "connected" else None,
                })
            if request.method == "POST" and path.endswith("/logout"):
                self.bridge_status = "logged_out"
                return httpx.Response(200, json={"status": "logged_out"})
            if request.method == "POST":
                return httpx.Response(200, json={"ok": True})
            if "/media/" in path:
                media_id = path.rsplit("/", 1)[-1]
                if media_id in self.bridge_media:
                    data, ctype = self.bridge_media[media_id]
                    return httpx.Response(200, content=data, headers={"content-type": ctype})
                return httpx.Response(404, json={"error": "tidak ada"})
        if "api.telegram.org" in url:
            if url.endswith("/getMe"):
                if "badtoken" in url:
                    return httpx.Response(401, json={"ok": False})
                return httpx.Response(200, json={"ok": True, "result": {"id": 777, "username": "kopi_bot"}})
            if "/getFile" in url:
                file_id = request.url.params["file_id"]
                return httpx.Response(200, json={"ok": True, "result": {"file_path": f"files/{file_id}"}})
            if "sendChatAction" in url and self.fail_typing:
                return httpx.Response(500, json={"ok": False})
            return httpx.Response(200, json={"ok": True, "result": True})
        if "graph.instagram.com" in url and request.method == "GET":
            return httpx.Response(200, json={"user_id": "1784", "username": "kopi.id"})
        if "graph.facebook.com" in url and request.method == "GET":
            media_id = url.split("graph.facebook.com/v21.0/")[-1].split("?")[0]
            if media_id in self.media_info:
                return httpx.Response(200, json=self.media_info[media_id])
            if "/me" in url:
                return httpx.Response(200, json={"id": "9001", "name": "Kopi Page"})
            return httpx.Response(200, json={"display_phone_number": "+62 812-0000"})
        return httpx.Response(200, json={"ok": True})

    def sent(self, contains: str) -> list[dict]:
        """Body JSON dari request POST keluar yang URL-nya memuat `contains`."""
        return [
            json.loads(r.content)
            for r in self.requests
            if r.method == "POST" and contains in str(r.url) and r.content
        ]

    def texts(self, contains: str) -> list[str]:
        out = []
        for body in self.sent(contains):
            if "sender_action" in body or "typing_indicator" in body or "action" in body:
                continue
            out.append(body.get("text") if isinstance(body.get("text"), str) else
                       body.get("message", {}).get("text") or body.get("text", {}).get("body"))
        return out

    def order(self) -> list[str]:
        """Urutan jenis request keluar: 'typing' / 'send' / lainnya."""
        kinds = []
        for r in self.requests:
            url = str(r.url)
            if r.method != "POST" or not r.content:
                continue
            body = json.loads(r.content)
            if "sendChatAction" in url or "sender_action" in body or "typing_indicator" in body:
                kinds.append("typing")
            elif "sendMessage" in url or "message" in body or ("messaging_product" in body and "text" in body):
                kinds.append("send")
        return kinds


@pytest.fixture
def llm():
    return FakeLLM()


@pytest.fixture
def embedder():
    return FakeEmbedder()


@pytest.fixture
def platforms():
    return FakePlatforms()


@pytest.fixture
def app_factory(llm, platforms, embedder):
    """Bangun app dengan override Settings dan kwargs Engine."""

    def build(settings_overrides: dict | None = None, **engine_kwargs):
        settings = Settings(
            **{
                "database_url": "sqlite://",
                "admin_api_key": "adm",
                "public_base_url": "https://bot.example.com",
                "meta_verify_token": "vt",
                "meta_app_secret": APP_SECRET,
                "idle_sweeper": False,
                "send_retry_delay": 0,
                "idle_minutes": 30,
                "typing_enabled": False,
                "rag_min_score": 0.25,
                "baileys_bridge_url": "http://bridge.test",
                "baileys_bridge_token": "bridge-token",
                **(settings_overrides or {}),
            }
        )
        engine_kwargs.setdefault("embedder", embedder)
        engine_kwargs.setdefault("resolver", lambda host: [PUBLIC_IP])
        http = httpx.Client(transport=httpx.MockTransport(platforms.handler))
        return create_app(settings, llm=llm, http=http, **engine_kwargs)

    return build


@pytest.fixture
def app(app_factory):
    return app_factory()


@pytest.fixture
def api(app):
    with TestClient(app) as client:
        yield client


@pytest.fixture
def engine(app):
    return app.state.engine


def create_client(api) -> str:
    """Klien dari formulir .docx terisi, lengkap dengan persona aktif."""
    data = fill(FILLED, SIGNATURE)
    res = api.post("/api/v1/intake/upload-docx", files={"file": ("f.docx", data)}, headers=ADMIN)
    assert res.status_code == 201, res.text
    return res.json()["client_id"]


@pytest.fixture
def client_id(api):
    return create_client(api)
