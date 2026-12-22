import json
from functools import partial
from pathlib import Path
import unittest

from app.core.subtitle_boundaries import refine_subtitle_boundaries


class SubtitleBoundaryTests(unittest.TestCase):
    def test_stops_at_blanks_partial_lines_and_different_subtitles(self):
        fixture = Path(__file__).parent / "fixtures" / "subtitle_boundaries.json"
        sample = json.loads(fixture.read_text(encoding="utf-8"))
        read_times = set()

        def read_text(timestamp, text):
            read_times.add(timestamp)
            return text

        def read_window(left, right):
            return [
                (time, partial(read_text, time, text))
                for time, text in sample["frames"] if left < time < right
            ]

        result = refine_subtitle_boundaries(sample["occurrences"], sample["samples"], read_window)
        self.assertEqual(result, sample["expected"])
        self.assertNotIn(0.125, read_times)
        self.assertNotIn(1.25, read_times)
        self.assertEqual(sample["occurrences"][0]["start"], 0.5)

    def test_does_not_probe_beyond_outer_samples(self):
        samples = [{"time": 1.02}, {"time": 1.54}]
        original = [{"text": "样例", "start": 1.02, "end": 1.54}]

        def unexpected_window(*_args):
            self.fail("探查越过了样本范围")

        self.assertEqual(refine_subtitle_boundaries(original, samples, unexpected_window), original)
