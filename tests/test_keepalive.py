import threading

import httpx

from engine import app as app_module


def test_keep_alive_pings_own_public_url(app_factory, platforms, monkeypatch):
    monkeypatch.setattr(app_module, "KEEP_ALIVE_SECONDS", 0.01)
    engine = app_factory().state.engine
    stop = threading.Event()
    seen = []

    def get(url, **kwargs):
        seen.append(url)
        stop.set()
        raise httpx.ConnectError("mati")  # kegagalan tidak boleh menghentikan server

    engine.http.get = get
    app_module._keep_alive_loop(engine, stop)
    assert seen == ["https://bot.example.com/healthz"]
