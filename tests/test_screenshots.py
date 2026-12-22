from base64 import b64decode
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from app.core.media_tools import run_media_tool
from app.core.paths import AppPaths, get_paths
from app.core.screenshots import capture_occurrence, export_screenshots, read_occurrence
from app.ui.screenshot_preview import ScreenshotPreview


FIXTURE = Path(__file__).parent / "fixtures" / "screenshot_selection.json"


class ScreenshotTests(unittest.TestCase):
    def test_selects_occurrence_and_rejects_out_of_range(self):
        self.assertEqual(read_occurrence(FIXTURE, 1, 2)["episode"], "02")
        with self.assertRaisesRegex(ValueError, "出现序号 3 超出范围"):
            read_occurrence(FIXTURE, 1, 3)
        with self.assertRaisesRegex(ValueError, "结果序号 0 超出范围"):
            read_occurrence(FIXTURE, 0, 1)

    def test_exports_actual_source_frames_and_preserves_visible_text_in_border(self):
        ffmpeg = get_paths().ffmpeg
        with TemporaryDirectory(prefix="原图 测试 ") as temporary:
            root = Path(temporary)
            paths = AppPaths(root)
            run_media_tool([
                str(ffmpeg), "-v", "error", "-f", "lavfi",
                "-i", "color=black:s=160x96:r=8:d=2",
                "-vf", "drawbox=x=0:y=12:w=160:h=68:color=red:t=fill,"
                       "drawbox=x=70:y=85:w=20:h=6:color=white:t=fill:enable='gte(t,1)'",
                "-c:v", "ffv1", str(root / "原 视频.mkv"),
            ])
            first = read_occurrence(FIXTURE, 1, 1)
            second = read_occurrence(FIXTURE, 1, 2)
            with patch.object(AppPaths, "ffmpeg", ffmpeg):
                initial = export_screenshots(paths, first, root / "裁剪")
                protected = export_screenshots(paths, second, root / "保护")
                full = export_screenshots(paths, second, root / "完整", crop=False)
                one_frame = export_screenshots(
                    paths, dict(second, start=1.5, end=1.5), root / "单帧",
                )
                preview = ScreenshotPreview(paths)
                with patch("app.ui.screenshot_preview.capture_occurrence", wraps=capture_occurrence) as capture:
                    first_view = preview.candidates(first, True)
                    cropped_view = preview.candidates(second, True)
                    full_view = preview.candidates(second, False)
                self.assertEqual(capture.call_count, 2)
            self.assertEqual(len(initial["candidates"]), 3)
            self.assertEqual([c["time"] for c in initial["candidates"]], [0.5, 0.625, 0.75])
            self.assertTrue(all(c["crop"] == [0, 12, 160, 80] for c in initial["candidates"]))
            self.assertEqual(protected["episode"], "02")
            self.assertEqual([c["time"] for c in one_frame["candidates"]], [1.5])
            candidate = protected["candidates"][0]
            self.assertEqual(candidate["crop"], [0, 12, 160, 91])
            with Image.open(candidate["path"]) as cropped, Image.open(full["candidates"][0]["path"]) as source:
                self.assertEqual(source.size, (160, 96))
                self.assertEqual(cropped.tobytes(), source.crop((0, 12, 160, 91)).tobytes())
                self.assertGreater(min(cropped.convert("RGB").getpixel((75, 75))), 200)
            self.assertEqual([frame["time"] for frame in first_view], [0.5, 0.625, 0.75])
            self.assertEqual([frame["time"] for frame in cropped_view], [frame["time"] for frame in full_view])
            self.assertTrue(all(second["start"] <= frame["time"] <= second["end"] for frame in cropped_view))
            for view, size, subtitle_y in ((cropped_view, (160, 79), 75), (full_view, (160, 96), 87)):
                frame = b64decode(view[0]["image"].partition(",")[2])
                with Image.open(BytesIO(frame)) as image:
                    self.assertEqual(image.size, size)
                    self.assertGreater(min(image.getpixel((75, subtitle_y))), 200)
            self.assertEqual(list(paths.cache_dir.iterdir()), [])
