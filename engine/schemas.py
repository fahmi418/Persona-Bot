from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


class DosAndDonts(BaseModel):
    dos: list[str] = Field(default_factory=list)
    donts: list[str] = Field(default_factory=list)


class HandoverTriggers(BaseModel):
    on_legal_complaint: bool = False
    on_high_value_transaction: bool = False
    on_user_request: bool = False
    on_lead_complete: bool = False
    on_repeat_failure_count: int = 0


class ClientInfo(BaseModel):
    """Bagian 1 formulir. company_name, contact_person, contact_email -> tabel `clients`."""

    contact_person: str = ""
    position: str = ""
    company_name: str = ""
    industry: str = ""
    contact_email: str = ""
    phone: str = ""


class ExampleTurn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    user: str = Field(min_length=1, max_length=1000)
    assistant: str = Field(min_length=1, max_length=2000)


class CloneProfile(BaseModel):
    """Profil gaya bicara 'AI Clone / Asisten Digital'. Panjang dibatasi agar prompt tidak membengkak."""

    model_config = ConfigDict(str_strip_whitespace=True)

    owner_name: str = Field("", max_length=100)
    profession: str = Field("", max_length=300)
    expertise: str = Field("", max_length=500)
    principles: str = Field("", max_length=600)
    experience: str = Field("", max_length=800)
    formality: Literal["", "Santai", "Semi-formal", "Formal"] = ""
    sentence_length: str = Field("", max_length=300)
    quirks: list[Annotated[str, Field(max_length=120)]] = Field(default_factory=list, max_length=15)
    emoji_usage: Literal["", "none", "rare", "moderate", "often"] = ""
    emoji_note: str = Field("", max_length=300)
    language: str = Field("", max_length=300)
    examples: list[ExampleTurn] = Field(default_factory=list, max_length=8)

    @property
    def active(self) -> bool:
        return bool(self.owner_name)


class PersonaConfig(BaseModel):
    """Bagian 2-3 formulir. Field bernama sama dengan kolom `client_intake_forms`."""

    persona_name: str = ""
    primary_goal: list[str] = Field(default_factory=list)
    tone_style: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    channels: list[str] = Field(default_factory=list)
    dos_and_donts: DosAndDonts = Field(default_factory=DosAndDonts)
    off_limit_topics: list[str] = Field(default_factory=list)
    handover_triggers: HandoverTriggers = Field(default_factory=HandoverTriggers)
    clone_profile: CloneProfile | None = None


class ConsentInfo(BaseModel):
    """Bagian 4-5 formulir. consent_text -> `consent_logs.consent_text`."""

    consent_text: str = ""
    signer_name: str = ""
    signer_position: str = ""
    signed_date: str = ""

    @property
    def consent_given(self) -> bool:
        return bool(self.signer_name and self.signed_date)


class IntakeForm(BaseModel):
    client: ClientInfo = Field(default_factory=ClientInfo)
    persona: PersonaConfig = Field(default_factory=PersonaConfig)
    consent: ConsentInfo = Field(default_factory=ConsentInfo)


class ParseResult(BaseModel):
    form: IntakeForm
    missing_fields: list[str] = Field(default_factory=list)
    consent_given: bool = False

    @property
    def ready(self) -> bool:
        return not self.missing_fields and self.consent_given
