"""Small helper routes used by the reference-board UI."""

from __future__ import annotations

from .nodes import _input_path, video_has_audio
from .refs import RefBoardError, parse_media_state

_REGISTERED = False


def register_routes() -> None:
    global _REGISTERED
    if _REGISTERED:
        return
    try:
        from aiohttp import web
        from server import PromptServer
    except Exception:
        return

    routes = PromptServer.instance.routes

    @routes.post("/h3_ref_board/media_info")
    async def media_info(request):
        try:
            payload = await request.json()
            state = parse_media_state({
                "images": [],
                "videos": [payload],
                "audios": [],
            })
            item = state["videos"][0]
            path = _input_path(item)
            return web.json_response({
                "file": item["file"],
                "has_audio": video_has_audio(path),
            })
        except (RefBoardError, ValueError, KeyError, TypeError) as exc:
            return web.json_response({"error": str(exc)}, status=400)

    _REGISTERED = True
