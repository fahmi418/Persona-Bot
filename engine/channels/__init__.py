import httpx

from .baileys import BaileysAdapter
from .base import AttachmentRef, ChannelAdapter, ChannelError, Incoming
from .meta import InstagramAdapter, MessengerAdapter, WhatsAppAdapter
from .telegram import TelegramAdapter
from .web import WebAdapter

__all__ = ["AttachmentRef", "ChannelAdapter", "ChannelError", "Incoming", "build_adapters"]


def build_adapters(
    http: httpx.Client,
    graph_version: str,
    retry_delay: float,
    max_download: int = 10 * 1024 * 1024,
    url_check=None,
    bridge_url: str = "",
    bridge_token: str = "",
) -> dict[str, ChannelAdapter]:
    classes = (TelegramAdapter, InstagramAdapter, MessengerAdapter, WhatsAppAdapter, BaileysAdapter, WebAdapter)
    return {
        cls.name: cls(http, graph_version, retry_delay, max_download, url_check, bridge_url, bridge_token)
        for cls in classes
    }
