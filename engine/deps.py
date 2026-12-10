from fastapi import Depends, Header, HTTPException, Request

from .core import Engine
from .security import safe_equals


def get_engine(request: Request) -> Engine:
    return request.app.state.engine


def require_admin(
    engine: Engine = Depends(get_engine),
    x_api_key: str | None = Header(default=None),
) -> None:
    key = engine.settings.admin_api_key
    if not key:
        raise HTTPException(503, "ADMIN_API_KEY belum diatur di server")
    if not safe_equals(key, x_api_key or ""):
        raise HTTPException(401, "API key tidak valid")


def client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    ip = forwarded or (request.client.host if request.client else None)
    return ip[:45] if ip else None
