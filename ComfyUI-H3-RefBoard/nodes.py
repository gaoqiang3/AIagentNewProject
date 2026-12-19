"""MiniMax H3 reference board node.

Uploads live on the node. The prompt can mention them with @图1 / @视频1 / @音频1.
Encoding is delegated to the official MiniMaxH3ReferenceToVideo node.
"""

from __future__ import annotations

import hashlib
import os

from .refs import (
    H3_FPS,
    RefBoardError,
    annotated_name,
    assign_labels,
    parse_media_state,
    resample_frame_indices,
    rewrite_prompt,
)

MAX_RESOLUTION = 16384


def _official_node():
    try:
        from comfy_extras.nodes_minimax_h3 import MiniMaxH3ReferenceToVideo
    except ImportError as exc:
        raise RuntimeError(
            "当前 ComfyUI 没有 MiniMax H3 参考转视频节点。请先更新 ComfyUI，再使用这个参考板。"
        ) from exc
    return MiniMaxH3ReferenceToVideo


def _input_path(item: dict) -> str:
    import folder_paths

    name = annotated_name(item)
    if not folder_paths.exists_annotated_filepath(name):
        raise RefBoardError(f"找不到参考文件：{name}")
    return folder_paths.get_annotated_filepath(name)


def _load_image(item: dict):
    import nodes

    image, _mask = nodes.LoadImage().load_image(annotated_name(item))
    return image


def _load_audio_file(item: dict) -> dict:
    from comfy_extras.nodes_audio import load as load_audio

    waveform, sample_rate = load_audio(_input_path(item))
    return {"waveform": waveform.unsqueeze(0), "sample_rate": sample_rate}


def video_has_audio(path: str) -> bool:
    import av

    with av.open(path) as container:
        return any(stream.type == "audio" for stream in container.streams)


def _load_video(item: dict):
    from comfy_api.latest import InputImpl

    components = InputImpl.VideoFromFile(_input_path(item)).get_components()
    frames = components.images
    src_fps = float(components.frame_rate) if components.frame_rate else H3_FPS
    indices = resample_frame_indices(int(frames.shape[0]), src_fps, H3_FPS)
    frames = frames[indices]
    if int(frames.shape[0]) < 5:
        raise RefBoardError(
            f"参考视频 {item['file']} 重采样到 24 fps 后不足 5 帧，请换一段更长的视频"
        )

    audio = None
    if item.get("use_audio", True) and components.audio is not None:
        waveform = components.audio.get("waveform")
        if waveform is not None and waveform.numel() > 0:
            audio = {
                "waveform": waveform,
                "sample_rate": int(components.audio["sample_rate"]),
            }
    return frames, audio


def _prepare_references(media_state: str):
    state = parse_media_state(media_state)

    for item in state["videos"]:
        item["has_audio"] = bool(item.get("use_audio", True)) and video_has_audio(_input_path(item))

    labels = assign_labels(state)

    ref_images = {}
    for item in labels["images"]:
        ref_images[f"ref_image_{item['index'] - 1}"] = _load_image(item)

    ref_videos = {}
    ref_video_audios = {}
    for item in labels["videos"]:
        frames, audio = _load_video(item)
        slot = item["index"] - 1
        ref_videos[f"ref_video_{slot}"] = frames
        if audio is not None and item.get("audio_index"):
            ref_video_audios[f"ref_video_audio_{slot}"] = audio

    ref_audios = {}
    for item in labels["audios"]:
        ref_audios[f"ref_audio_{item['slot'] - 1}"] = _load_audio_file(item)

    return labels, ref_images, ref_videos, ref_video_audios, ref_audios


class MiniMaxH3RefBoard:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "clip": ("CLIP",),
                "prompt": ("STRING", {
                    "multiline": True,
                    "dynamicPrompts": True,
                    "default": "",
                    "tooltip": "用 @图1、@视频1、@音频1 引用本节点上传的参考。也可以继续写官方标签。",
                }),
                "width": ("INT", {"default": 1344, "min": 32, "max": MAX_RESOLUTION, "step": 32}),
                "height": ("INT", {"default": 768, "min": 32, "max": MAX_RESOLUTION, "step": 32}),
                "length": ("INT", {
                    "default": 124,
                    "min": 5,
                    "max": 3600,
                    "step": 17,
                    "tooltip": "24 fps 下的帧数。124 大约 5 秒。",
                }),
                "ref_image_size": (["match", "max"], {"default": "match"}),
                "media_state": ("STRING", {
                    "default": '{"images":[],"videos":[],"audios":[]}',
                    "multiline": False,
                }),
            },
            "optional": {
                "vae": ("VAE",),
                "audio_vae": ("VAE",),
            },
        }

    RETURN_TYPES = ("CONDITIONING", "LATENT")
    RETURN_NAMES = ("正面", "Latent")
    FUNCTION = "encode"
    CATEGORY = "model/conditioning/minimax"
    DESCRIPTION = "在一个节点里上传参考图、视频和音频，提示词用 @ 引用，输出与 MiniMax H3 参考转视频相同。"

    def encode(self, clip, prompt, width, height, length, ref_image_size, media_state, vae=None, audio_vae=None):
        try:
            labels, ref_images, ref_videos, ref_video_audios, ref_audios = _prepare_references(media_state)
            rewritten = rewrite_prompt(prompt, labels)
        except RefBoardError as exc:
            raise ValueError(str(exc)) from exc

        official = _official_node()
        result = official.execute(
            clip,
            rewritten,
            width,
            height,
            length,
            ref_image_size=ref_image_size,
            vae=vae,
            audio_vae=audio_vae,
            ref_images=ref_images or None,
            ref_videos=ref_videos or None,
            ref_video_audios=ref_video_audios or None,
            ref_audios=ref_audios or None,
        )
        return (result[0], result[1])

    @classmethod
    def IS_CHANGED(cls, clip, prompt, width, height, length, ref_image_size, media_state, vae=None, audio_vae=None, **_kwargs):
        digest = hashlib.sha256()
        digest.update(str(prompt).encode("utf-8"))
        digest.update(str(media_state).encode("utf-8"))
        try:
            state = parse_media_state(media_state)
        except RefBoardError:
            return digest.hexdigest()
        for group in ("images", "videos", "audios"):
            for item in state[group]:
                try:
                    path = _input_path(item)
                except (RefBoardError, ValueError):
                    digest.update(annotated_name(item).encode("utf-8"))
                    continue
                digest.update(path.encode("utf-8"))
                digest.update(str(os.path.getmtime(path)).encode("utf-8"))
                digest.update(str(os.path.getsize(path)).encode("utf-8"))
        return digest.hexdigest()

    @classmethod
    def VALIDATE_INPUTS(cls, media_state, **_kwargs):
        try:
            state = parse_media_state(media_state)
            for group in ("images", "videos", "audios"):
                for item in state[group]:
                    _input_path(item)
        except (RefBoardError, ValueError) as exc:
            return str(exc)
        return True


NODE_CLASS_MAPPINGS = {
    "MiniMaxH3RefBoard": MiniMaxH3RefBoard,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "MiniMaxH3RefBoard": "MiniMax H3 参考板",
}
