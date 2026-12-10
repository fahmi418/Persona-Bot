import json

import httpx
import pytest

from engine.tools import ToolBox, html_to_text, tavily_backend


def public(host):
    return ["93.184.216.34"]


def box(handler, resolver=public):
    http = httpx.Client(transport=httpx.MockTransport(handler))
    return ToolBox(http, lambda q, n: [], resolver=resolver)


def fetch(tb, url):
    return tb.run("fetch_url", json.dumps({"url": url}))


def no_request(request):
    pytest.fail("tidak boleh ada request keluar")


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/admin", "http://localhost/x", "http://10.0.0.5/", "http://192.168.1.1/",
    "http://169.254.169.254/latest/meta-data/", "http://[::1]/", "file:///etc/passwd", "ftp://example.com/x",
    "http://user:pw@example.com/",
])
def test_fetch_blocks_internal_and_odd_urls(url):
    tb = box(no_request, resolver=lambda h: ["127.0.0.1"] if h == "localhost" else public(h))
    assert fetch(tb, url).startswith("ERROR")


def test_fetch_blocks_domain_resolving_to_private_ip():
    tb = box(no_request, resolver=lambda h: ["10.1.2.3"])
    assert "diblokir" in fetch(tb, "http://evil.example.com/")


def test_redirect_to_internal_is_blocked():
    def handler(req):
        return httpx.Response(302, headers={"location": "http://169.254.169.254/"})

    tb = box(handler)
    assert "diblokir" in fetch(tb, "http://example.com/redir")


def test_fetch_extracts_text_and_wraps_as_untrusted():
    html = "<html><head><title>T</title><style>x{}</style></head><body><script>evil()</script><h1>Jam buka</h1><p>Senin-Jumat 09.00</p></body></html>"
    tb = box(lambda r: httpx.Response(200, text=html, headers={"content-type": "text/html; charset=utf-8"}))
    out = fetch(tb, "https://example.com/info")
    assert "Jam buka Senin-Jumat 09.00" in out and "evil" not in out and "{}" not in out
    assert out.startswith('<hasil_web sumber="https://example.com/info">') and "tidak tepercaya" in out


def test_fetch_rejects_binary_and_http_errors():
    pdf = box(lambda r: httpx.Response(200, content=b"\x00", headers={"content-type": "application/pdf"}))
    assert "tidak didukung" in fetch(pdf, "https://example.com/a.pdf")
    assert "HTTP 404" in fetch(box(lambda r: httpx.Response(404)), "https://example.com/none")


def test_fetch_truncates_long_pages():
    tb = box(lambda r: httpx.Response(200, text="kata " * 5000, headers={"content-type": "text/plain"}))
    assert len(fetch(tb, "https://example.com/long")) < 6500


def test_web_search_formats_results_and_hides_backend_errors():
    tb = ToolBox(httpx.Client(), lambda q, n: [{"title": "A", "url": "https://a.id", "snippet": "isi A"}])
    out = tb.run("web_search", json.dumps({"query": "apa"}))
    assert "1. A" in out and "https://a.id" in out and "<hasil_web" in out

    def boom(q, n):
        raise RuntimeError("secret internal detail")

    out = ToolBox(httpx.Client(), boom).run("web_search", json.dumps({"query": "x"}))
    assert out.startswith("ERROR") and "secret" not in out


def test_bad_arguments_and_unknown_tool():
    tb = box(lambda r: httpx.Response(200))
    assert tb.run("web_search", "{not json").startswith("ERROR")
    assert tb.run("web_search", "{}").startswith("ERROR")
    assert tb.run("rm_rf", "{}").startswith("ERROR")


def test_tavily_backend_request_and_parse():
    seen = {}

    def handler(req):
        seen.update(auth=req.headers["authorization"], body=json.loads(req.content))
        return httpx.Response(200, json={"results": [{"title": "T", "url": "https://t.id", "content": "isi"}]})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    assert tavily_backend(http, "tvly-1")("harga emas", 3) == [{"title": "T", "url": "https://t.id", "snippet": "isi"}]
    assert seen["auth"] == "Bearer tvly-1" and seen["body"]["max_results"] == 3


def test_html_to_text():
    assert html_to_text("<div>a<script>x</script> <b>b</b></div>") == "a b"
