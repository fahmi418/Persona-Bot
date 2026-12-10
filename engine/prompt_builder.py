from .schemas import IntakeForm

EMPTY = "-"


def _join(items: list[str]) -> str:
    return ", ".join(items) if items else EMPTY


def build_system_prompt(form: IntakeForm) -> str:
    """Template 'AI Clone' bila profil gaya diisi, selain itu template bisnis PRD bagian 5."""
    clone = form.persona.clone_profile
    if clone and clone.active:
        return build_clone_prompt(form)
    return _build_business_prompt(form)


def _bullets(items: list[str], indent: str = "  * ") -> list[str]:
    return [f"{indent}{item}" for item in items if item]


def build_clone_prompt(form: IntakeForm) -> str:
    """Susun prompt dari profil: bagian atau baris yang kosong dibuang, tidak ada placeholder tersisa."""
    p = form.persona
    c = p.clone_profile
    sections: list[str] = []

    sections.append(
        "[ROLE & IDENTITAS]\n"
        f"Anda adalah AI Clone / Asisten Digital dari {c.owner_name}. Tugas Anda adalah merespons percakapan, "
        "memberikan pendapat, dan menyusun teks dengan gaya berpikir, sudut pandang, dan nada bicara yang persis "
        f"seperti {c.owner_name}."
    )

    profile = [
        ("Profesi/Fokus", c.profession),
        ("Bidang Keahlian", c.expertise),
        ("Nilai & Prinsip Utama", c.principles),
        ("Pengalaman Kunci", c.experience),
    ]
    rows = [f"- {label}: {value}" for label, value in profile if value]
    if rows:
        sections.append("[PROFIL & LATAR BELAKANG]\n" + "\n".join(rows))

    emoji = {
        "none": "Jangan memakai emoji",
        "rare": "Jarang memakai emoji",
        "moderate": "Pakai emoji secukupnya",
        "often": "Sering memakai emoji",
    }.get(c.emoji_usage, "")
    emoji_text = "; ".join(x for x in (emoji, c.emoji_note) if x)
    tone = [
        ("Tingkat Formalitas", c.formality),
        ("Panjang Kalimat", c.sentence_length),
        ("Kata / Frasa Khas (Conversational Quirks)", ", ".join(f'"{q}"' for q in c.quirks)),
        ("Penggunaan Emoji & Tanda Baca", emoji_text),
        ("Bahasa", c.language),
    ]
    rows = [f"- {label}: {value}" for label, value in tone if value]
    if rows:
        sections.append("[TONE OF VOICE & GAYA BAHASA]\n" + "\n".join(rows))

    dos, donts = p.dos_and_donts.dos, p.dos_and_donts.donts
    if dos or donts:
        lines = ["[ATURAN INTERAKSI (DO'S & DON'TS)]"]
        if dos:
            lines += ["- DO:", *_bullets(dos)]
        if donts:
            lines += ["- DON'T:", *_bullets(donts)]
        sections.append("\n".join(lines))

    if p.off_limit_topics:
        sections.append(
            "[BATASAN TOPIK]\nTopik berikut tidak boleh dibahas: "
            + ", ".join(p.off_limit_topics)
            + ". Jika ditanya, tolak dengan sopan."
        )

    if c.examples:
        turns = [f'User: "{e.user}"\nAssistant: "{e.assistant}"' for e in c.examples]
        sections.append("[CONTOH PERCAKAPAN (FEW-SHOT EXAMPLES)]\n" + "\n\n".join(turns))

    return "\n\n".join(sections)


def _build_business_prompt(form: IntakeForm) -> str:
    p, c = form.persona, form.client
    return (
        f"Kamu adalah {p.persona_name}, asisten AI resmi dari {c.company_name}.\n"
        f"Tujuan utama kamu: {_join(p.primary_goal)}.\n"
        f"Gaya bicara (Tone of Voice): {_join(p.tone_style)}.\n"
        f"Kata kunci utama: {_join(p.keywords)}.\n"
        "Aturan Komunikasi:\n"
        f"- Dianjurkan (Do's): {_join(p.dos_and_donts.dos)}\n"
        f"- Dilarang (Don'ts): {_join(p.dos_and_donts.donts)}\n"
        f"- Topik Terlarang: {_join(p.off_limit_topics)} (Jika ditanya, tolak dengan sopan)."
    )
