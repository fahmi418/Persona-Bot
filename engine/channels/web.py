from .base import ChannelAdapter


class WebAdapter(ChannelAdapter):
    """Widget web: balasan dikembalikan langsung oleh endpoint chat, tidak ada push."""

    name = "web"

    def _send_one(self, creds: dict, recipient: str, text: str) -> None:
        return None

    def verify(self, creds: dict) -> tuple[str, str]:
        raise NotImplementedError("akun web dibuat tanpa verifikasi eksternal")
