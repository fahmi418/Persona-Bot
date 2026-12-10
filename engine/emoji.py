"""Kebijakan emoji per persona: panduan di prompt + batas yang dipaksakan kode.

Model sering melebihi atau menyalahi instruksi gaya, jadi jumlah emoji dibatasi lagi setelah
balasan jadi. Tidak ada panggilan LLM tambahan.
"""

import re
from dataclasses import dataclass

_BASE = r"[☀-➿⭐⭕⤴⤵〰〽㊗㊙\U0001F000-\U0001FAFF]"
EMOJI_RE = re.compile(
    rf"[\U0001F1E6-\U0001F1FF]{{2}}|{_BASE}(?:️|[\U0001F3FB-\U0001F3FF]|‍{_BASE}️?)*"
)

PALETTE = "😊 ramah/sapaan, 🙏 terima kasih atau maaf, 👍 setuju/berhasil, 😅 canggung ringan, ✨ kabar baik"


@dataclass(frozen=True)
class EmojiPolicy:
    max_per_reply: int

    def prompt_rule(self) -> str:
        if self.max_per_reply == 0:
            return "\n- Jangan memakai emoji."
        return (
            f"\n- Pakai emoji secukupnya agar terasa hangat, maksimal {self.max_per_reply} per balasan, "
            f"pilih yang sesuai suasana ({PALETTE}). Jangan pakai emoji saat pengguna sedang kesal, komplain, "
            "atau membahas hal serius (uang, hukum, kesehatan)."
        )


def policy_for(tone_style: list[str]) -> EmojiPolicy:
    """Turunkan batas emoji dari pilihan Tone of Voice di formulir."""
    tone = " ".join(tone_style).lower()
    formal = "formal" in tone or "profesional" in tone
    warm = any(word in tone for word in ("ramah", "kasual", "empatis"))
    if formal and not warm:
        return EmojiPolicy(0)
    if formal:
        return EmojiPolicy(1)
    return EmojiPolicy(3 if "kasual" in tone else 2)


EMOJI_LEVELS = {"none": 0, "rare": 1, "moderate": 2, "often": 4}


def policy_for_persona(persona) -> EmojiPolicy:
    """Pilihan emoji eksplisit di profil gaya menang atas tebakan dari Tone of Voice."""
    clone = persona.clone_profile
    if clone and clone.active and clone.emoji_usage in EMOJI_LEVELS:
        return EmojiPolicy(EMOJI_LEVELS[clone.emoji_usage])
    return policy_for(persona.tone_style)


def limit_emojis(text: str, max_count: int) -> str:
    """Pertahankan `max_count` emoji pertama, buang sisanya, rapikan spasi."""
    seen = 0

    def keep(match: re.Match) -> str:
        nonlocal seen
        seen += 1
        return match.group(0) if seen <= max_count else ""

    out = EMOJI_RE.sub(keep, text)
    if seen > max_count:
        out = re.sub(r"[ \t]+([.,!?;:])", r"\1", re.sub(r"[ \t]{2,}", " ", out))
        out = re.sub(r"[ \t]+\n", "\n", out)
    return out.strip()
