import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.core import subtitle_baseline as baseline
from app.core.paths import AppPaths


FIXTURE = Path(__file__).parent / "fixtures" / "subtitle_selection.json"


class SubtitleSelectionTests(unittest.TestCase):
    def test_uses_coarse_samples_from_legacy_results_and_only_refines_selection(self):
        with TemporaryDirectory() as directory:
            paths = AppPaths(Path(directory))
            video = paths.program_dir / "示例 视频.mkv"
            region = (0, 0, 100, 40)
            refined = {"text": "我不能", "start": 0.75, "end": 1.25}
            with (patch.object(baseline, "get_paths", return_value=paths),
                  patch.object(baseline, "load_ocr") as load_ocr,
                  patch.object(baseline, "refine_occurrences", return_value=([refined], 4, 0.25)) as refine):
                result = baseline.refine_selected_occurrence(video, region, FIXTURE, 2)
            self.assertEqual(refine.call_args.args[3:6], (
                region, load_ocr.return_value, [{"text": "我不能", "start": 1.0, "end": 1.0}],
            ))
            self.assertEqual(refine.call_args.args[6], json.loads(FIXTURE.read_text(encoding="utf-8"))["samples"])
            self.assertEqual(result["occurrences"], [refined])
            self.assertEqual(result["boundary_ocr_calls"], 4)

    def test_rejects_out_of_range_selection_before_loading_ocr(self):
        with patch.object(baseline, "load_ocr") as load_ocr:
            with self.assertRaisesRegex(ValueError, "序号 3 超出范围"):
                baseline.refine_selected_occurrence(Path("example.mkv"), (0, 0, 100, 40), FIXTURE, 3)
            load_ocr.assert_not_called()
