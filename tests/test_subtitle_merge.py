import json
from pathlib import Path
import unittest

from app.core.subtitle_merge import merge_subtitle_samples


class SubtitleMergeTests(unittest.TestCase):
    def test_preserves_line_order_and_splits_changes_and_blanks(self):
        fixture = Path(__file__).parent / "fixtures" / "subtitle_merge.json"
        sample = json.loads(fixture.read_text(encoding="utf-8"))
        self.assertEqual(merge_subtitle_samples(sample["samples"]), sample["expected"])

    def test_returns_no_occurrences_for_blank_frames(self):
        self.assertEqual(merge_subtitle_samples([{"time": 0.5, "lines": []}]), [])
