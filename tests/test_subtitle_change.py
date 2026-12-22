import json
from pathlib import Path
import unittest
from unittest.mock import Mock

import cv2
import numpy as np

from app.core.subtitle_change import SubtitleChangeDetector


FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "subtitle_changes.json").read_text(encoding="utf-8"))


def subtitle_frame(text, background=50):
    gray = np.full((72, 1280), background, np.uint8)
    origin = (40, 48)
    cv2.putText(gray, text, origin, cv2.FONT_HERSHEY_PLAIN, 2, 10, 6)
    cv2.putText(gray, text, origin, cv2.FONT_HERSHEY_PLAIN, 2, 255, 2)
    return gray


class SubtitleChangeTests(unittest.TestCase):
    def test_background_change_can_reuse_but_one_changed_letter_runs_ocr(self):
        detector = SubtitleChangeDetector()
        text = FIXTURE["long_line"]
        index = FIXTURE["changed_letter_index"]
        changed = text[:index] + FIXTURE["replacement"] + text[index + 1:]
        ocr = Mock(side_effect=[[{"text": text}], [{"text": changed}]])
        detector.process(0, subtitle_frame(text), ocr)
        noisy = subtitle_frame(text, 65)
        noisy[::7, ::11] = np.minimum(noisy[::7, ::11], 252)
        lines, action = detector.process(0.5, noisy, ocr)
        self.assertEqual((lines[0]["text"], action), (text, "reuse"))
        lines, action = detector.process(1.0, subtitle_frame(changed), ocr)
        self.assertEqual((lines[0]["text"], action), (changed, "changed"))
        self.assertEqual(ocr.call_count, 2)

    def test_blank_short_subtitle_and_bright_fallback(self):
        detector = SubtitleChangeDetector()
        dark = subtitle_frame("")
        bright = np.full_like(dark, 255)
        ocr = Mock(side_effect=[[], [{"text": "I"}], [], []])
        detector.process(0, dark, ocr)
        self.assertEqual(detector.process(0.5, dark, ocr), ([], "blank"))
        lines, _ = detector.process(1.0, subtitle_frame("I"), ocr)
        self.assertEqual(lines[0]["text"], "I")
        self.assertEqual(detector.process(1.5, dark, ocr), ([], "changed"))
        self.assertEqual(detector.process(2.0, bright, ocr), ([], "uncertain"))
        self.assertEqual(ocr.call_count, 4)

    def test_periodic_ocr_uses_elapsed_time_since_real_recognition(self):
        detector = SubtitleChangeDetector()
        frame = subtitle_frame(FIXTURE["long_line"])
        ocr = Mock(return_value=[{"text": "样例"}])
        self.assertEqual(detector.process(0, frame, ocr)[1], "periodic")
        self.assertEqual(detector.process(2.5, frame, ocr)[1], "reuse")
        self.assertEqual(detector.process(FIXTURE["refresh_at_seconds"], frame, ocr)[1], "periodic")
        self.assertEqual(ocr.call_count, 2)
