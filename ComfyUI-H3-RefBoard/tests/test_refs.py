import importlib.util
import unittest
from pathlib import Path

REFS_PATH = Path(__file__).resolve().parents[1] / "refs.py"
SPEC = importlib.util.spec_from_file_location("h3_ref_board_refs", REFS_PATH)
refs = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(refs)

RefBoardError = refs.RefBoardError
assign_labels = refs.assign_labels
parse_media_state = refs.parse_media_state
resample_frame_indices = refs.resample_frame_indices
rewrite_prompt = refs.rewrite_prompt


def labels_for(images=0, videos=None, audios=0):
    videos = videos or []
    state = parse_media_state({
        "images": [{"file": f"img{i}.png"} for i in range(images)],
        "videos": videos,
        "audios": [{"file": f"aud{i}.wav"} for i in range(audios)],
    })
    for item, spec in zip(state["videos"], videos):
        item["has_audio"] = bool(spec.get("has_audio", False))
        item["use_audio"] = bool(spec.get("use_audio", True))
    return assign_labels(state)


class RefBoardTests(unittest.TestCase):
    def test_rewrite_image_mentions(self):
        labels = labels_for(images=2)
        prompt = rewrite_prompt("@图1 看向 ＠图片2，再看 @2", labels)
        self.assertEqual(prompt, "<Picture 1> 看向 <Picture 2>，再看 <Picture 2>")

    def test_keeps_official_tags(self):
        labels = labels_for(images=1)
        self.assertEqual(rewrite_prompt("<Picture 1> 转身", labels), "<Picture 1> 转身")

    def test_missing_image_raises(self):
        labels = labels_for(images=1)
        with self.assertRaises(RefBoardError):
            rewrite_prompt("@图2", labels)

    def test_video_soundtrack_takes_audio_number_first(self):
        labels = labels_for(
            videos=[{"file": "clip.mp4", "has_audio": True, "use_audio": True}],
            audios=1,
        )
        self.assertEqual(labels["videos"][0]["audio_index"], 1)
        self.assertEqual(labels["audios"][0]["index"], 2)
        prompt = rewrite_prompt("@视频1 的动作，音色用 @独立音频1，原声用 @音频1", labels)
        self.assertEqual(prompt, "<Video 1> 的动作，音色用 <Audio 2>，原声用 <Audio 1>")

    def test_disabled_soundtrack_does_not_take_audio_number(self):
        labels = labels_for(
            videos=[{"file": "clip.mp4", "has_audio": True, "use_audio": False}],
            audios=1,
        )
        self.assertIsNone(labels["videos"][0]["audio_index"])
        self.assertEqual(labels["audios"][0]["index"], 1)
        self.assertEqual(rewrite_prompt("@音频1", labels), "<Audio 1>")

    def test_rejects_path_escape(self):
        with self.assertRaises(RefBoardError):
            parse_media_state({"images": [{"file": "../secret.png"}]})
        with self.assertRaises(RefBoardError):
            parse_media_state({"images": [{"file": "a.png", "subfolder": "../"}]})

    def test_limits(self):
        with self.assertRaises(RefBoardError):
            parse_media_state({"images": [{"file": f"{i}.png"} for i in range(10)]})

    def test_resample_keeps_duration(self):
        indices = resample_frame_indices(30, 30, 24)
        self.assertEqual(len(indices), 24)
        self.assertEqual(indices[0], 0)
        self.assertEqual(indices[-1], 29)

    def test_official_tag_out_of_range(self):
        labels = labels_for(images=1)
        with self.assertRaises(RefBoardError):
            rewrite_prompt("<Video 1>", labels)


if __name__ == "__main__":
    unittest.main()
