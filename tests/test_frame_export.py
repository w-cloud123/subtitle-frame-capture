from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from app.core.media_tools import run_media_tool
from app.core.paths import AppPaths, get_paths
from app.core.screenshots import capture_adjacent, capture_selected_png, read_occurrence
from app.ui.frame_export import save_png
from app.ui.search_api import SearchApi
from tests.test_screenshots import FIXTURE


class FrameExportTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="保存 原图 ")))
        self.paths = AppPaths(self.root)
        self.item = read_occurrence(FIXTURE, 1, 1)
        self.api = SearchApi(self.paths)
        self.api._results = [{"occurrences": [self.item]}]

    def test_exact_frame_and_border_pixels_after_step(self):
        ffmpeg = get_paths().ffmpeg
        run_media_tool([
            str(ffmpeg), "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x72:rate=8:duration=2",
            "-vf", "pad=160:96:0:12,drawbox=x=60:y=85:w=40:h=6:color=white:t=fill,"
                   "select='eq(n,0)+eq(n,3)+eq(n,9)'", "-fps_mode", "vfr",
            "-c:v", "ffv1", str(self.root / self.item["path"]),
        ])
        with patch.object(AppPaths, "ffmpeg", ffmpeg):
            timestamp, stepped = capture_adjacent(self.paths, self.item, 0.375, 1)
            self.assertEqual(timestamp, 1.125)
            self.assertEqual(capture_selected_png(self.paths, self.item, timestamp, False), stepped)
            cropped = capture_selected_png(self.paths, self.item, timestamp, True)
            with Image.open(BytesIO(stepped)) as source, Image.open(BytesIO(cropped)) as image:
                self.assertEqual(image.size, (160, 79))
                self.assertEqual(image.tobytes(), source.crop((0, 12, 160, 91)).tobytes())
            with self.assertRaisesRegex(ValueError, "找不到所选"):
                capture_selected_png(self.paths, self.item, 1.124, False)

    def test_cancel_and_stale_result_do_not_decode(self):
        with patch("app.ui.search_api.choose_png", return_value=None) as dialog, \
                patch("app.ui.search_api.capture_selected_png") as capture:
            self.assertIn("error", self.api.export_frame(1, 1, 1, 0.5, True, "save"))
            dialog.assert_not_called()
            self.assertTrue(self.api.export_frame(0, 1, 1, 0.5, True, "save")["cancelled"])
            capture.assert_not_called()

    def test_can_save_same_png_after_clipboard_failure(self):
        output = self.root / "选中 帧.png"
        payload = (FIXTURE.parent / "packaged_subtitle.png").read_bytes()
        with patch("app.ui.search_api.capture_selected_png", return_value=payload) as capture, \
                patch("app.ui.search_api.copy_png", side_effect=OSError("clipboard busy")), \
                patch("app.ui.search_api.choose_png", return_value=output):
            with self.assertLogs("app.ui.search_api", "ERROR"):
                self.assertIn("也可以保存", self.api.export_frame(0, 1, 1, 0.5, True, "copy")["error"])
            self.assertIn(str(output), self.api.export_frame(0, 1, 1, 0.5, True, "save")["message"])
            capture.assert_called_with(self.paths, self.item, 0.5, True)
        self.assertEqual(output.read_bytes(), payload)

    def test_manual_crop_uses_original_pixels_and_preserves_visible_subtitle(self):
        ffmpeg = get_paths().ffmpeg
        run_media_tool([
            str(ffmpeg), "-v", "error", "-f", "lavfi", "-i", "color=navy:s=160x72:r=8:d=1",
            "-vf", "pad=160:96:0:12,drawbox=x=63:y=76:w=27:h=4:color=white:t=fill,"
                   "drawbox=x=61:y=85:w=30:h=4:color=white:t=fill",
            "-c:v", "ffv1", str(self.root / self.item["path"]),
        ])
        output = self.root / "手动裁剪.png"
        with (patch.object(AppPaths, "ffmpeg", ffmpeg),
              patch("app.ui.search_api.choose_png", return_value=output) as dialog,
              patch("app.ui.search_api.copy_png") as copy):
            source = self.api.crop_source(0, 1, 1, 0.5)
            self.assertEqual(source["size"], (160, 96))
            original = capture_selected_png(self.paths, self.item, 0.5, False)
            self.assertEqual(sha256(original).hexdigest(), source["frame_sha256"])
            for ratio, box in (("1:1", [30, 0, 126, 96]), ("4:3", [20, 0, 148, 96]), ("9:16", [50, 0, 104, 96])):
                with self.subTest(ratio=ratio):
                    settings = {"ratio": ratio, "box": box, "frame_sha256": source["frame_sha256"]}
                    self.assertIn("已复制", self.api.export_frame(0, 1, 1, 0.5, True, "copy", settings)["message"])
                    self.assertIn(str(output), self.api.export_frame(0, 1, 1, 0.5, False, "save", settings)["message"])
                    self.assertEqual(output.read_bytes(), copy.call_args.args[0])
                    with Image.open(BytesIO(original)) as frame, Image.open(output) as saved:
                        self.assertEqual(saved.tobytes(), frame.crop(tuple(box)).tobytes())
                        self.assertGreater(min(saved.getpixel((70 - box[0], 77))), 215)
                        self.assertGreater(min(saved.getpixel((70 - box[0], 86))), 215)
            dialog.reset_mock()
            with self.assertLogs("app.ui.search_api", "WARNING"):
                stale = self.api.export_frame(0, 1, 1, 0.5, False, "save", dict(settings, frame_sha256="old"))
                invalid = self.api.export_frame(0, 1, 1, 0.5, False, "save", dict(settings, box=[0, 0, 90, 96]))
            self.assertIn("画面已变化", stale["error"])
            self.assertIn("比例不符", invalid["error"])
            dialog.assert_not_called()

    def test_failed_replace_keeps_existing_file_and_cleans_staging(self):
        output = self.root / "原图.png"
        output.write_bytes(b"original")
        with patch.object(Path, "replace", side_effect=PermissionError("occupied")):
            with self.assertRaises(PermissionError):
                save_png(output, b"replacement")
        self.assertEqual(output.read_bytes(), b"original")
        self.assertEqual(list(self.root.iterdir()), [output])
