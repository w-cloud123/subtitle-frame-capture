from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from app.core.media_tools import run_media_tool
from app.core.paths import AppPaths, get_paths
from app.core.screenshots import capture_adjacent
from app.core.subtitle_regions import save_subtitle_region
from app.core.vector_index import import_annotations
from app.ui.frame_step import FrameStepper, review_text
from tests.test_vector_index import FIXTURE


class FrameStepTests(unittest.TestCase):
    def setUp(self):
        self.paths = AppPaths(Path(self.enterContext(TemporaryDirectory(prefix="移帧 测试 "))))
        self.database = self.paths.prepare_data_dir() / "subtitle-index.sqlite3"
        self.occurrence = {"work": "样例", "episode": "01", "path": "原 视频.mkv", "raw_text": "计划已经完成"}
        with patch("app.core.vector_index.refresh_embeddings", return_value=0):
            import_annotations(self.database, FIXTURE, "样例", "01", self.occurrence["path"], None)

    def test_adjacent_frames_follow_variable_timestamps_and_stop_at_boundaries(self):
        ffmpeg = get_paths().ffmpeg
        run_media_tool([
            str(ffmpeg), "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x96:r=8:d=2",
            "-vf", "select='eq(n,0)+eq(n,2)+eq(n,7)+eq(n,8)+eq(n,13)'", "-fps_mode", "vfr",
            "-c:v", "ffv1", str(self.paths.program_dir / self.occurrence["path"]),
        ])
        with patch.object(AppPaths, "ffmpeg", ffmpeg):
            for start, direction, expected in ((0, 1, 0.25), (0.25, 1, 0.875), (0.875, -1, 0.25),
                                                (0.875, 1, 1.0), (1.625, -1, 1.0)):
                time, payload = capture_adjacent(self.paths, self.occurrence, start, direction)
                self.assertEqual(time, expected)
                self.assertTrue(payload.startswith(b"\x89PNG"))
            self.assertIsNone(capture_adjacent(self.paths, self.occurrence, 0, -1))
            self.assertIsNone(capture_adjacent(self.paths, self.occurrence, 1.625, 1))
        self.assertEqual(list(self.paths.cache_dir.iterdir()), [])

    def test_three_review_statuses_use_normalized_text(self):
        self.assertEqual(review_text("计划已经完成！", "计划已经完成"), "same")
        self.assertEqual(review_text("计划已经完成", "计划已经完"), "uncertain")
        self.assertEqual(review_text("计划已经完成", "请把灯关上"), "changed")
        self.assertEqual(review_text("计划已经完成", ""), "changed")

    def test_review_uses_only_the_saved_box_and_returns_frame_when_unavailable(self):
        with BytesIO() as stream:
            Image.new("RGB", (160, 96), "white").save(stream, format="PNG")
            captured = (1.125, stream.getvalue())
        stepper = FrameStepper(self.paths, self.database)
        with patch("app.ui.frame_step.capture_adjacent", return_value=captured), \
                patch("app.ui.frame_step.load_ocr", side_effect=[RuntimeError("fixture"), object()]) as load, \
                patch("app.ui.frame_step.recognize_lines", return_value=[{"text": "计划已经完成"}]) as recognize:
            self.assertEqual(stepper.step(self.occurrence, 1, 1)["review"], "missing_region")
            load.assert_not_called()
            save_subtitle_region(self.database, 1, self.occurrence["path"], (160, 96), [0.25, 0.75, 0.75, 1])
            with self.assertLogs("app.ui.frame_step", "ERROR"):
                failed = stepper.step(self.occurrence, 1, 1)
            self.assertEqual(failed["review"], "error")
            self.assertEqual(failed["frame"]["time"], 1.125)
            self.assertEqual(stepper.step(self.occurrence, 1, 1)["review"], "same")
            recognize.assert_called_once()
            with Image.open(BytesIO(recognize.call_args.args[1])) as cropped:
                self.assertEqual(cropped.size, (80, 24))
