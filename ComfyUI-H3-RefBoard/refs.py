"""Prompt mentions and reference-board state for MiniMax H3.

This module has no ComfyUI imports so the rewrite rules can be tested alone.
"""

from __future__ import annotations

import json
import re
from typing import Any

MAX_IMAGES = 9
MAX_VIDEOS = 3
MAX_AUDIOS = 3
H3_FPS = 24.0

EMPTY_STATE = {"images": [], "videos": [], "audios": []}

_FULLWIDTH_DIGITS = str.maketrans("０１２３４５６７８９", "0123456789")

# Longer aliases first so "@图片1" is not read as "@图" plus leftover text.
_MENTION_RE = re.compile(
    r"[@＠]\s*(?:"
    r"(?P<picture>图片|图像|图|picture|image|pic)\s*(?P<picture_n>\d+)"
    r"|(?P<video>视频|video|vid)\s*(?P<video_n>\d+)"
    r"|(?P<audio>独立音频|音频|声音|audio|aud)\s*(?P<audio_n>\d+)"
    r"|(?P<bare>\d+)"
    r")",
    re.IGNORECASE,
)

_OFFICIAL_TAG_RE = re.compile(
    r"<(?P<kind>Picture|Video|Audio)\s+(?P<n>\d+)>",
    re.IGNORECASE,
)


class RefBoardError(ValueError):
    """User-facing validation error for the reference board."""


def normalize_prompt(prompt: str) -> str:
    return (prompt or "").translate(_FULLWIDTH_DIGITS)


def parse_media_state(raw: Any) -> dict[str, list[dict[str, Any]]]:
    if raw is None or raw == "":
        data = dict(EMPTY_STATE)
    elif isinstance(raw, dict):
        data = raw
    elif isinstance(raw, str):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RefBoardError("参考素材列表不是有效的 JSON") from exc
    else:
        raise RefBoardError("参考素材列表格式无效")

    if not isinstance(data, dict):
        raise RefBoardError("参考素材列表格式无效")

    state = {
        "images": _clean_items(data.get("images"), "图片", MAX_IMAGES),
        "videos": _clean_items(data.get("videos"), "视频", MAX_VIDEOS, video=True),
        "audios": _clean_items(data.get("audios"), "音频", MAX_AUDIOS),
    }
    return state


def _clean_items(items: Any, label: str, limit: int, video: bool = False) -> list[dict[str, Any]]:
    if items is None:
        return []
    if not isinstance(items, list):
        raise RefBoardError(f"{label}列表格式无效")
    if len(items) > limit:
        raise RefBoardError(f"{label}最多 {limit} 个，当前是 {len(items)} 个")

    cleaned = []
    for index, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            raise RefBoardError(f"第 {index} 个{label}格式无效")
        filename = str(item.get("file") or "").strip()
        if not filename:
            raise RefBoardError(f"第 {index} 个{label}缺少文件名")
        if "/" in filename or "\\" in filename or filename in {".", ".."}:
            raise RefBoardError(f"第 {index} 个{label}的文件名无效")
        subfolder = str(item.get("subfolder") or "").replace("\\", "/").strip("/")
        if subfolder and any(part in {"", ".", ".."} for part in subfolder.split("/")):
            raise RefBoardError(f"第 {index} 个{label}的子目录无效")
        media_type = str(item.get("type") or "input")
        if media_type != "input":
            raise RefBoardError(f"第 {index} 个{label}必须来自 ComfyUI 的 input 目录")
        entry = {
            "file": filename,
            "subfolder": subfolder,
            "type": "input",
        }
        if video:
            entry["use_audio"] = bool(item.get("use_audio", True))
            if "has_audio" in item:
                entry["has_audio"] = bool(item.get("has_audio"))
        cleaned.append(entry)
    return cleaned


def annotated_name(item: dict[str, Any]) -> str:
    if item.get("subfolder"):
        return f"{item['subfolder']}/{item['file']}"
    return item["file"]


def assign_labels(state: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Map board order to the official 1-based Picture / Video / Audio labels.

    Video soundtracks take Audio numbers before standalone audio, matching
    MiniMaxH3ReferenceToVideo.
    """
    images = []
    for index, item in enumerate(state["images"], start=1):
        images.append({
            **item,
            "index": index,
            "mention": f"@图{index}",
            "tag": f"<Picture {index}>",
        })

    videos = []
    audio_number = 0
    for index, item in enumerate(state["videos"], start=1):
        soundtrack = None
        if item.get("use_audio", True) and item.get("has_audio", False):
            audio_number += 1
            soundtrack = audio_number
        videos.append({
            **item,
            "index": index,
            "mention": f"@视频{index}",
            "tag": f"<Video {index}>",
            "audio_index": soundtrack,
            "audio_mention": f"@音频{soundtrack}" if soundtrack else None,
            "audio_tag": f"<Audio {soundtrack}>" if soundtrack else None,
        })

    audios = []
    for slot, item in enumerate(state["audios"], start=1):
        audio_number += 1
        audios.append({
            **item,
            "slot": slot,
            "index": audio_number,
            "mention": f"@音频{audio_number}",
            "standalone_mention": f"@独立音频{slot}",
            "tag": f"<Audio {audio_number}>",
        })

    return {
        "images": images,
        "videos": videos,
        "audios": audios,
        "audio_count": audio_number,
    }


def rewrite_prompt(prompt: str, labels: dict[str, Any]) -> str:
    text = normalize_prompt(prompt)
    picture_count = len(labels["images"])
    video_count = len(labels["videos"])
    standalone = {item["slot"]: item["index"] for item in labels["audios"]}
    audio_count = labels["audio_count"]

    def replace(match: re.Match[str]) -> str:
        if match.group("picture"):
            number = int(match.group("picture_n"))
            _require_index("图", number, picture_count)
            return f"<Picture {number}>"
        if match.group("video"):
            number = int(match.group("video_n"))
            _require_index("视频", number, video_count)
            return f"<Video {number}>"
        if match.group("audio"):
            number = int(match.group("audio_n"))
            word = match.group("audio")
            if word == "独立音频":
                if number not in standalone:
                    raise RefBoardError(
                        f"提示词引用了 @独立音频{number}，但独立音频只有 {len(standalone)} 段"
                    )
                return f"<Audio {standalone[number]}>"
            _require_index("音频", number, audio_count)
            return f"<Audio {number}>"
        number = int(match.group("bare"))
        _require_index("图", number, picture_count)
        return f"<Picture {number}>"

    rewritten = _MENTION_RE.sub(replace, text)
    _validate_official_tags(rewritten, picture_count, video_count, audio_count)
    return rewritten


def _require_index(label: str, number: int, count: int) -> None:
    if number < 1 or number > count:
        raise RefBoardError(f"提示词引用了 @{label}{number}，但当前只有 {count} 个{label}")


def _validate_official_tags(prompt: str, pictures: int, videos: int, audios: int) -> None:
    limits = {"picture": pictures, "video": videos, "audio": audios}
    names = {"picture": "Picture", "video": "Video", "audio": "Audio"}
    for match in _OFFICIAL_TAG_RE.finditer(prompt):
        kind = match.group("kind").lower()
        number = int(match.group("n"))
        if number < 1 or number > limits[kind]:
            raise RefBoardError(
                f"提示词引用了 <{names[kind]} {number}>，但当前只有 {limits[kind]} 个对应参考"
            )


def resample_frame_indices(frame_count: int, src_fps: float, dst_fps: float = H3_FPS) -> list[int]:
    if frame_count <= 0:
        raise RefBoardError("参考视频没有解码出画面")
    if src_fps <= 0:
        src_fps = dst_fps
    if abs(src_fps - dst_fps) < 1e-3:
        return list(range(frame_count))
    duration = frame_count / src_fps
    out_count = max(1, int(round(duration * dst_fps)))
    indices = []
    for i in range(out_count):
        src_index = int(round(i * src_fps / dst_fps))
        indices.append(min(src_index, frame_count - 1))
    return indices
