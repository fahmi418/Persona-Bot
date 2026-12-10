import json

import fakeredis
import httpx
import pytest
from openai import OpenAI

from engine.config import Settings
from engine.llm import FallbackProvider, LLMError, OpenAICompatProvider, build_llm
from engine.memory import InMemoryStore, RedisStore
from engine.tools import ToolBox


def oa_client(handler):
    return OpenAI(
        api_key="k", base_url="https://llm.test/v1", max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )


def completion(text=None, tool_calls=None, finish="stop", total=20):
    message = {"role": "assistant", "content": text}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {
        "id": "c1", "object": "chat.completion", "created": 1, "model": "m",
        "choices": [{"index": 0, "message": message, "finish_reason": finish}],
        "usage": {"prompt_tokens": total - 5, "completion_tokens": 5, "total_tokens": total},
    }


def tool_call(name, args, cid="call_1"):
    return {"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def provider(handler, name="gemini", **kwargs):
    return OpenAICompatProvider(name, oa_client(handler), "model-x", 1000, **kwargs)


def toolbox(results):
    return ToolBox(httpx.Client(), lambda q, n: results, resolver=lambda h: ["93.184.216.34"])


USER_X = [{"role": "user", "content": "x"}]


def test_request_shape_and_token_count():
    seen = {}

    def handler(req):
        seen.update(url=str(req.url), auth=req.headers["authorization"], body=json.loads(req.content))
        return httpx.Response(200, json=completion(" Halo kak! "))

    result = provider(handler, reasoning_effort="low").complete("SYS", [{"role": "user", "content": "hai"}])
    assert (result.text, result.tokens, result.refused, result.provider) == ("Halo kak!", 20, False, "gemini")
    assert seen["url"] == "https://llm.test/v1/chat/completions" and seen["auth"] == "Bearer k"
    body = seen["body"]
    assert body["messages"] == [{"role": "system", "content": "SYS"}, {"role": "user", "content": "hai"}]
    assert body["reasoning_effort"] == "low" and "tools" not in body


def test_content_filter_is_reported_as_refused():
    result = provider(lambda r: httpx.Response(200, json=completion("", finish="content_filter"))).complete("S", USER_X)
    assert result.refused


def test_tool_loop_runs_search_then_answers():
    requests = []

    def handler(req):
        requests.append(json.loads(req.content))
        if len(requests) == 1:
            return httpx.Response(200, json=completion(None, [tool_call("web_search", {"query": "kurs dolar hari ini"})], "tool_calls", 30))
        return httpx.Response(200, json=completion("Kurs sekitar Rp16.000.", total=50))

    tb = toolbox([{"title": "Kurs", "url": "https://x.id", "snippet": "USD 16.000"}])
    result = provider(handler).complete("S", [{"role": "user", "content": "kurs?"}], tb)
    assert result.text == "Kurs sekitar Rp16.000." and result.tokens == 80
    assert [t["function"]["name"] for t in requests[0]["tools"]] == ["web_search", "fetch_url"]
    tool_msg = requests[1]["messages"][-1]
    assert tool_msg["role"] == "tool" and tool_msg["tool_call_id"] == "call_1" and "USD 16.000" in tool_msg["content"]
    assert requests[1]["messages"][-2]["tool_calls"][0]["function"]["name"] == "web_search"


def test_tool_rounds_are_capped():
    calls = []

    def handler(req):
        body = json.loads(req.content)
        calls.append(body)
        if "tools" in body:
            return httpx.Response(200, json=completion(None, [tool_call("web_search", {"query": "x"})], "tool_calls"))
        return httpx.Response(200, json=completion("Jawaban akhir tanpa tool."))

    result = provider(handler, max_tool_rounds=2).complete("S", USER_X, toolbox([]))
    assert result.text == "Jawaban akhir tanpa tool." and len(calls) == 3 and "tools" not in calls[-1]


def test_api_errors_become_llm_error():
    with pytest.raises(LLMError, match="gemini"):
        provider(lambda r: httpx.Response(429, json={"error": {"message": "quota"}})).complete("S", USER_X)


def test_fallback_to_groq_when_gemini_fails():
    gemini = provider(lambda r: httpx.Response(503, json={"error": {"message": "down"}}), name="gemini")
    groq = provider(lambda r: httpx.Response(200, json=completion("dari groq")), name="groq")
    result = FallbackProvider([gemini, groq]).complete("S", USER_X)
    assert (result.text, result.provider) == ("dari groq", "groq")


def test_primary_is_used_when_healthy():
    gemini = provider(lambda r: httpx.Response(200, json=completion("dari gemini")), name="gemini")
    groq = provider(lambda r: pytest.fail("groq tidak boleh dipanggil"), name="groq")
    assert FallbackProvider([gemini, groq]).complete("S", USER_X).provider == "gemini"


def test_all_providers_failing_raises():
    def bad(r):
        return httpx.Response(500, json={"error": {"message": "x"}})

    with pytest.raises(LLMError, match="semua provider gagal"):
        FallbackProvider([provider(bad, name="gemini"), provider(bad, name="groq")]).complete("S", USER_X)


def test_build_llm_orders_and_skips_missing_keys():
    all_keys = Settings(gemini_api_key="a", groq_api_key="b", nvidia_api_key="c")
    assert [p.name for p in build_llm(all_keys).providers] == ["gemini", "groq", "nvidia"]
    assert [p.name for p in build_llm(Settings(groq_api_key="b", nvidia_api_key="c")).providers] == ["groq", "nvidia"]
    assert [p.name for p in build_llm(Settings(nvidia_api_key="c")).providers] == ["nvidia"]
    with pytest.raises(LLMError, match="API key"):
        build_llm(Settings()).complete("S", USER_X)
    gemini = build_llm(Settings(gemini_api_key="a")).providers[0]
    assert str(gemini.client.base_url).startswith("https://generativelanguage.googleapis.com/v1beta/openai")
    assert gemini.reasoning_effort == "low"
    nvidia = build_llm(Settings(nvidia_api_key="c")).providers[0]
    assert str(nvidia.client.base_url).startswith("https://integrate.api.nvidia.com/v1")
    assert nvidia.model == "nvidia/nemotron-3.5-super-vl-120b-a12b" and nvidia.vision and not build_llm(Settings(groq_api_key="b")).providers[0].vision


def test_chain_reaches_nvidia_when_gemini_and_groq_fail():
    def bad(r):
        return httpx.Response(429, json={"error": {"message": "quota"}})

    chain = FallbackProvider([
        provider(bad, name="gemini"), provider(bad, name="groq"),
        provider(lambda r: httpx.Response(200, json=completion("dari nvidia")), name="nvidia"),
    ])
    assert chain.complete("S", USER_X).provider == "nvidia"


def test_images_skip_groq_and_use_nvidia_when_gemini_is_down():
    image_msg = [{"role": "user", "content": [{"type": "text", "text": "x"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA=="}}]}]
    gemini = provider(lambda r: httpx.Response(503, json={"error": {"message": "down"}}), name="gemini")
    groq = OpenAICompatProvider("groq", oa_client(lambda r: pytest.fail("groq tidak boleh menerima gambar")), "m", 100, vision=False)
    nvidia = provider(lambda r: httpx.Response(200, json=completion("terlihat sebuah kopi")), name="nvidia")
    assert FallbackProvider([gemini, groq, nvidia]).complete("S", image_msg).text == "terlihat sebuah kopi"


@pytest.fixture(params=["memory", "redis"])
def store(request):
    if request.param == "memory":
        return InMemoryStore()
    return RedisStore("", client=fakeredis.FakeRedis(decode_responses=True))


def test_store_window_trim_and_clear(store):
    for i in range(30):
        store.append("c1", "user", str(i), 20)
    window = store.window("c1")
    assert len(window) == 20 and window[0] == {"role": "user", "content": "10"}
    store.clear("c1")
    assert store.window("c1") == []


def test_store_dedupe_and_counter(store):
    assert store.seen_before("k", 60) is False
    assert store.seen_before("k", 60) is True
    assert [store.incr("n", 60) for _ in range(3)] == [1, 2, 3]


def test_store_lock_is_reentrant_across_calls(store):
    with store.lock("a"):
        pass
    with store.lock("a"):
        pass
