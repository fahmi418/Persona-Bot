"""Membuat balasan terasa diketik manusia: pecah jadi beberapa gelembung + jeda mengetik."""

import random
import re
from dataclasses import dataclass

READ_PAUSE = (0.4, 1.0)  # jeda "membaca" sebelum mulai mengetik
BETWEEN_PAUSE = (0.3, 0.8)  # jeda antar gelembung
SMALL_BUBBLE = 70  # gelembung lebih pendek dari ini digabung dengan tetangganya


@dataclass(frozen=True)
class Segment:
    text: str
    typing_seconds: float


def plain_chat(text: str) -> str:
    """Buang markdown: kanal chat menampilkan tanda ** dan # apa adanya."""
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"\1 (\2)", text)
    text = re.sub(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1", r"\2", text)
    text = re.sub(r"(?m)^\s{0,3}#{1,6}\s+", "", text)
    text = re.sub(r"(?m)^(\s*)[-*]\s+", "\\1• ", text)
    return text.replace("`", "")


def split_bubbles(text: str, max_bubbles: int) -> list[str]:
    """Pecah di baris kosong. Daftar/langkah (baris berbullet) tetap utuh dalam satu gelembung."""
    parts = [p.strip() for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
    if len(parts) <= 1:
        return parts or [text.strip()]
    merged: list[str] = []
    for part in parts:
        if merged and (len(part) < SMALL_BUBBLE or len(merged[-1]) < SMALL_BUBBLE) and not _is_list(part):
            merged[-1] = f"{merged[-1]}\n\n{part}"
        elif merged and _is_list(part):
            merged[-1] = f"{merged[-1]}\n\n{part}"
        else:
            merged.append(part)
    while len(merged) > max_bubbles:
        i = min(range(len(merged) - 1), key=lambda j: len(merged[j]) + len(merged[j + 1]))
        merged[i : i + 2] = [f"{merged[i]}\n\n{merged[i + 1]}"]
    return merged


def _is_list(part: str) -> bool:
    return bool(re.match(r"\s*([-*•]|\d+[.)])\s+", part))


def humanize(
    text: str,
    cps: float = 28.0,
    max_seconds: float = 6.0,
    max_bubbles: int = 3,
    rng: random.Random | None = None,
) -> list[Segment]:
    """Segmen berisi teks dan lama mengetik (detik). Tanpa jitter bila rng=None."""
    jitter = (lambda lo, hi: (lo + hi) / 2) if rng is None else rng.uniform
    segments = []
    for i, bubble in enumerate(split_bubbles(text, max_bubbles)):
        pause = jitter(*(READ_PAUSE if i == 0 else BETWEEN_PAUSE))
        seconds = min(len(bubble) / max(cps, 1.0), max_seconds)
        segments.append(Segment(bubble, round(pause + seconds, 2)))
    return segments
