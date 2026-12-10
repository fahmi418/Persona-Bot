"""LLM lewat endpoint kompatibel OpenAI: Gemini (utama), lalu Groq, lalu NVIDIA NIM sebagai cadangan.

Orkestrasi: model boleh memanggil tool (web_search, fetch_url) beberapa putaran sebelum
memberi jawaban akhir. Jika provider utama gagal (limit, 5xx, jaringan), provider berikutnya dicoba.
"""

import logging
from dataclasses import dataclass
from typing import Protocol

import openai
from openai import OpenAI

from .config import Settings
from .tools import ToolBox

log = logging.getLogger(__name__)

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
GROQ_BASE_URL = "https://api.groq.com/openai/v1"
NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"


class LLMError(Exception):
    """Semua provider gagal atau tidak ada yang dikonfigurasi."""


@dataclass
class LLMResult:
    text: str
    tokens: int = 0
    refused: bool = False
    provider: str = ""


class LLMProvider(Protocol):
    def complete(self, system: str, messages: list[dict], tools: ToolBox | None = None) -> LLMResult: ...


class OpenAICompatProvider:
    def __init__(
        self,
        name: str,
        client: OpenAI,
        model: str,
        max_tokens: int,
        max_tool_rounds: int = 3,
        reasoning_effort: str = "",
        vision: bool = True,
    ):
        self.vision = vision
        self.name = name
        self.client = client
        self.model = model
        self.max_tokens = max_tokens
        self.max_tool_rounds = max_tool_rounds
        self.reasoning_effort = reasoning_effort

    def complete(self, system: str, messages: list[dict], tools: ToolBox | None = None) -> LLMResult:
        convo = [{"role": "system", "content": system}, *messages]
        tokens = 0
        for round_no in range(self.max_tool_rounds + 1):
            params: dict = dict(model=self.model, messages=convo, max_tokens=self.max_tokens)
            if self.reasoning_effort:
                params["reasoning_effort"] = self.reasoning_effort
            if tools is not None and round_no < self.max_tool_rounds:
                params.update(tools=tools.specs, tool_choice="auto")
            try:
                resp = self.client.chat.completions.create(**params)
            except openai.OpenAIError as exc:
                raise LLMError(f"{self.name}: {exc}") from exc
            if not resp.choices:
                raise LLMError(f"{self.name}: respons kosong")

            choice = resp.choices[0]
            tokens += resp.usage.total_tokens if resp.usage else 0
            calls = choice.message.tool_calls
            if not calls or tools is None:
                text = (choice.message.content or "").strip()
                return LLMResult(text, tokens, refused=choice.finish_reason == "content_filter", provider=self.name)

            convo.append(choice.message.model_dump(exclude_none=True))
            for call in calls:
                log.info("Tool %s dipanggil oleh %s", call.function.name, self.name)
                convo.append(
                    {"role": "tool", "tool_call_id": call.id, "content": tools.run(call.function.name, call.function.arguments)}
                )
        raise LLMError(f"{self.name}: loop tool tidak selesai")


class FallbackProvider:
    def __init__(self, providers: list[OpenAICompatProvider]):
        self.providers = providers

    def complete(self, system: str, messages: list[dict], tools: ToolBox | None = None) -> LLMResult:
        if not self.providers:
            raise LLMError("belum ada API key LLM (set GEMINI_API_KEY dan/atau GROQ_API_KEY)")
        needs_vision = any(isinstance(m.get("content"), list) for m in messages)
        candidates = [p for p in self.providers if p.vision or not needs_vision]
        if not candidates:
            raise LLMError("tidak ada provider yang mendukung gambar")
        last: LLMError | None = None
        for provider in candidates:
            try:
                return provider.complete(system, messages, tools)
            except LLMError as exc:
                log.warning("Provider %s gagal, mencoba berikutnya: %s", provider.name, exc)
                last = exc
        raise LLMError(f"semua provider gagal; terakhir: {last}")


def build_llm(settings: Settings) -> FallbackProvider:
    """Urutan: Gemini, Groq, NVIDIA. Provider tanpa API key dilewati."""
    providers = []
    timeout = settings.llm_timeout
    if settings.gemini_api_key:
        client = OpenAI(api_key=settings.gemini_api_key, base_url=GEMINI_BASE_URL, timeout=timeout, max_retries=1)
        providers.append(
            OpenAICompatProvider(
                "gemini", client, settings.gemini_model, settings.llm_max_tokens,
                settings.max_tool_rounds, settings.gemini_reasoning_effort,
            )
        )
    if settings.groq_api_key:
        client = OpenAI(api_key=settings.groq_api_key, base_url=GROQ_BASE_URL, timeout=timeout, max_retries=1)
        providers.append(
            OpenAICompatProvider(
                "groq", client, settings.groq_model, settings.llm_max_tokens, settings.max_tool_rounds, vision=False
            )
        )
    if settings.nvidia_api_key:
        client = OpenAI(api_key=settings.nvidia_api_key, base_url=NVIDIA_BASE_URL, timeout=timeout, max_retries=1)
        providers.append(
            OpenAICompatProvider(
                "nvidia", client, settings.nvidia_model, settings.llm_max_tokens, settings.max_tool_rounds, vision=True
            )
        )
    if not providers:
        log.warning("GEMINI_API_KEY, GROQ_API_KEY, dan NVIDIA_API_KEY kosong: chat gagal sampai salah satunya diisi.")
    return FallbackProvider(providers)
