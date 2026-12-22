import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
import weakref

import numpy as np
from PIL import Image
from rapidocr_onnxruntime.ch_ppocr_det.utils import DetPreProcess

from app.core.paths import AppPaths, get_paths
from app.core.subtitle_baseline import (
    detector_preprocess_with_lookup, install_detector_lookup, load_ocr, reading_order, run_media_tool,
    apply_bilingual_bottom, bilingual_retry_frames, queue_bilingual_bottom, recognize, sample_frames,
)


class SubtitleBaselineTests(unittest.TestCase):
    def test_ocr_threads_are_explicit_and_within_cpu_count(self):
        for available, expected in ((24, 8), (4, 4), (None, 1)):
            with (self.subTest(available=available),
                  patch("app.core.subtitle_baseline.cpu_count", return_value=available),
                  patch("app.core.subtitle_baseline.RapidOCR") as constructor,
                  patch("app.core.subtitle_baseline.InferenceSession")):
                self.assertIs(load_ocr(), constructor.return_value)
                constructor.assert_called_once_with(intra_op_num_threads=expected)

    def test_only_detection_uses_cpu_memory_arena(self):
        with patch("app.core.subtitle_baseline.cpu_count", return_value=1):
            ocr = load_ocr()

        detector = ocr.text_det.infer.session
        self.assertEqual(detector.get_providers(), ["CPUExecutionProvider"])
        self.assertTrue(detector.get_session_options().enable_cpu_mem_arena)
        self.assertFalse(ocr.text_cls.infer.session.get_session_options().enable_cpu_mem_arena)
        self.assertFalse(ocr.text_rec.session.session.get_session_options().enable_cpu_mem_arena)

    def test_lookup_preserves_detector_input_for_uint8_formats(self):
        reference = DetPreProcess(736, "min")
        lookup = detector_preprocess_with_lookup(lambda _: reference)(1280)
        pixels = np.arange(256, dtype=np.uint8)
        color_ramp = np.stack((pixels, pixels[::-1], np.roll(pixels, 16)), axis=-1)
        tiled = np.tile(color_ramp, (129, 2, 1))
        for image in (tiled, tiled[::2, ::2], np.zeros((85, 319, 3), dtype=np.uint8),
                      np.full((77, 327, 3), 255, dtype=np.uint8)):
            with self.subTest(shape=image.shape, contiguous=image.flags.c_contiguous):
                expected = reference(image)
                actual = lookup(image)
                self.assertEqual((expected.shape, expected.dtype), (actual.shape, actual.dtype))
                self.assertEqual(expected.tobytes(), actual.tobytes())

    def test_lookup_leaves_unsupported_configurations_on_original_path(self):
        for reference in (DetPreProcess(704, "min"), DetPreProcess(736, "max"),
                          DetPreProcess(736, "min", mean=[0.2, 0.3, 0.4])):
            self.assertIs(detector_preprocess_with_lookup(lambda _: reference)(1280), reference)
        reference = DetPreProcess(736, "min")
        image = np.ones((71, 129, 3), dtype=np.float32)
        actual = detector_preprocess_with_lookup(lambda _: reference)(1280)(image)
        np.testing.assert_array_equal(actual, reference(image))

    def test_lookup_is_enabled_only_by_explicit_experiment_setting(self):
        for value in ("", "1"):
            with (self.subTest(value=value), patch.dict(os.environ, {"SUBTITLETOOL_OCR_DETECTOR_LUT": value}),
                  patch("app.core.subtitle_baseline.RapidOCR"),
                  patch("app.core.subtitle_baseline.InferenceSession"),
                  patch("app.core.subtitle_baseline.install_detector_lookup") as adapter):
                load_ocr()
                self.assertEqual(adapter.call_count, int(value == "1"))

    def test_installed_lookup_does_not_keep_detector_session_alive(self):
        class Detector:
            def get_preprocess(self, _):
                return DetPreProcess(736, "min")

        detector = Detector()
        reference = weakref.ref(detector)
        self.assertTrue(install_detector_lookup(detector))
        installed = detector.get_preprocess
        self.assertTrue(callable(installed(320)))
        del detector
        self.assertIsNone(reference())

    def test_reading_order_recovers_rows_and_columns(self):
        fixture = Path(__file__).parent / "fixtures" / "subtitle_order.json"
        sample = json.loads(fixture.read_text(encoding="utf-8"))
        actual = reading_order(sample["detections"])
        self.assertEqual([line["text"] for line in actual], sample["expected"])
        self.assertEqual(actual[0]["confidence"], 0.92)

    def test_bilingual_bottom_retries_a_complete_pair_only(self):
        def line(text, top, bottom):
            return ([[4, top], [49, top], [49, bottom], [4, bottom]], text, 0.97)

        original = [line("GET READY", 2, 21), line("准各", 27, 39)]
        valid = [line("GET READY", 2, 21), line("准备", 27, 46)]
        unreadable = [line("GET READY", 2, 21), line("RHK", 27, 46)]
        changed_upper = [line("GET GO", 2, 21), line("准备", 27, 46)]
        for initial, expanded, attempts, expected in (
            (original, valid, 1, ["GET READY", "准备"]),
            (original, unreadable, 1, ["GET READY", "准各"]),
            (original, changed_upper, 1, ["GET READY", "准各"]),
            (original[:1], valid, 0, ["GET READY"]),
            ([line("制作人员", 2, 21), original[1]], valid, 0, ["制作人员", "准各"]),
            ([original[0], line("准各", 25, 34)], valid, 0, ["GET READY", "准各"]),
        ):
            with self.subTest(initial=initial, expanded=expanded):
                ocr = Mock(side_effect=[(initial, None), (expanded, None)])
                pending = {}
                actual = queue_bilingual_bottom(ocr, b"original", 40, 500_000, pending)
                self.assertEqual(len(pending), attempts)
                if pending:
                    frame = Mock(stem="500000")
                    frame.read_bytes.return_value = b"expanded"
                    load = Mock(return_value=("selected", [frame]))
                    apply_bilingual_bottom(ocr, load, pending, None, None)
                    load.assert_called_once_with((500_000,))
                self.assertEqual([line["text"] for line in actual], expected)
                self.assertEqual(ocr.call_count, 1 + attempts)

    def test_bilingual_retry_preserves_unchanged_text_confidence(self):
        upper = ([[3, 3], [45, 3], [45, 20], [3, 20]], "GET READY", 0.96)
        lower = ([[4, 23], [45, 23], [45, 39], [4, 39]], "准备", 0.84)
        proposal = (lower[0], lower[1], 0.99)
        ocr = Mock(side_effect=[([upper, lower], None), ([upper, proposal], None)])
        pending = {}
        result = queue_bilingual_bottom(ocr, b"original", 40, 500_000, pending)
        frame = Mock(stem="500000")
        frame.read_bytes.return_value = b"larger"
        apply_bilingual_bottom(ocr, lambda _: ("selected", [frame]), pending, None, None)
        self.assertEqual(result[1]["confidence"], 0.84)

    def test_selective_retry_falls_back_if_an_exact_frame_is_missing(self):
        wanted = (500_000, 1_000_000)
        full = [Path("500000.png"), Path("1000000.png"), Path("1500000.png")]
        with (TemporaryDirectory() as temp,
              patch("app.core.subtitle_baseline.sample_frames", side_effect=[full[:1], full]) as sampler):
            mode, frames = bilingual_retry_frames(Path("ffmpeg.exe"), Path("video.mkv"), Path(temp),
                                                   (0, 0, 60, 40), 2, 0, None, wanted, None)
        self.assertEqual((mode, frames), ("full", full))
        self.assertEqual(sampler.call_args_list[0].kwargs["selected_pts"], wanted)
        self.assertNotIn("selected_pts", sampler.call_args_list[1].kwargs)

    def test_cancellation_during_selective_retry_reaches_the_caller(self):
        class Cancelled(Exception):
            pass

        def aborted():
            raise Cancelled()

        with (TemporaryDirectory() as temp,
              patch("app.core.subtitle_baseline.sample_frames", side_effect=Cancelled) as sampler):
            with self.assertRaises(Cancelled):
                bilingual_retry_frames(Path("ffmpeg.exe"), Path("video.mkv"), Path(temp),
                                       (0, 0, 60, 40), 2, 0, None, (500_000,), aborted)
            sampler.assert_called_once()

    def test_bilingual_retry_is_opt_in_at_the_recognition_entry_point(self):
        frame_shape = np.zeros((40, 60), dtype=np.uint8)
        light_box = [[3, 3], [45, 3], [45, 20], [3, 20]]
        bottom_box = [[4, 23], [45, 23], [45, 39], [4, 39]]
        original = [(light_box, "GET READY", 0.96), (bottom_box, "准各", 0.96)]
        repaired = [(light_box, "GET READY", 0.96), (bottom_box, "准备", 0.96)]

        def frames(_ffmpeg, _video, folder, _region, _fps, _start, _duration, *, cancelled, bottom_margin=0, selected_pts=None):
            timestamps = selected_pts or (500_000, 1_000_000, 1_500_000)
            output = []
            for pts in timestamps:
                path = folder / f"{pts}.png"
                path.write_bytes(b"larger" if bottom_margin else b"original")
                output.append(path)
            return output

        for enabled in ("0", "1"):
            with (self.subTest(enabled=enabled), TemporaryDirectory() as temp,
                  patch.dict(os.environ, {"SUBTITLETOOL_OCR_BILINGUAL_BOTTOM_RETRY": enabled}),
                  patch("app.core.subtitle_baseline.sample_frames", side_effect=frames) as sampler,
                  patch("app.core.subtitle_baseline.load_ocr") as load,
                  patch("app.core.subtitle_baseline.cv2.imdecode", return_value=frame_shape),
                  patch("app.core.subtitle_change.subtitle_outline",
                        side_effect=[("text", frame_shape), ("text", frame_shape), ("blank", None)])):
                independent = [(light_box, "NEXT SCENE", 0.97)]
                load.return_value.side_effect = [(original, None), (independent, None), (repaired, None)]
                result = recognize(Path("sample.mkv"), (0, 0, 60, 40), 2, 0, None, paths=AppPaths(Path(temp)))
                expected = ["GET READY", "准备" if enabled == "1" else "准各"]
                self.assertEqual([[line["text"] for line in sample["lines"]] for sample in result["samples"]],
                                 [expected, expected, ["NEXT SCENE"]])
                self.assertEqual(result["ocr_calls"], 2)
                self.assertEqual(result["ocr_actions"], {"periodic": 1, "reuse": 1, "changed": 1})
                self.assertEqual(sampler.call_count, 2 if enabled == "1" else 1)
                if enabled == "1":
                    self.assertEqual(sampler.call_args.kwargs["bottom_margin"], 8)
                    self.assertEqual(sampler.call_args.kwargs["selected_pts"], (500_000,))

    def test_sampling_preserves_source_timestamps_and_exact_crop(self):
        ffmpeg = get_paths().ffmpeg
        with TemporaryDirectory(prefix="字幕 样例 ") as temporary:
            folder = Path(temporary)
            video = folder / "抽帧 样例.mkv"
            crops = folder / "字幕 区域"
            crops.mkdir()
            run_media_tool([
                str(ffmpeg), "-v", "error", "-f", "lavfi", "-i",
                "color=c=black:s=160x96:r=8:d=3", "-c:v", "ffv1", str(video),
            ])
            frames = sample_frames(ffmpeg, video, crops, (5, 7, 61, 35), 2, 0.625, 1)
            self.assertEqual([int(frame.stem) for frame in frames], [625_000, 1_000_000, 1_500_000])
            with Image.open(frames[0]) as image:
                self.assertEqual(image.size, (61, 35))

            with self.assertRaisesRegex(ValueError, "超出.*视频画面"):
                sample_frames(ffmpeg, video, crops, (155, 7, 61, 35), 2, 0, 1)

            extra = folder / "补帧"
            extra.mkdir()
            extended = sample_frames(ffmpeg, video, extra, (5, 58, 61, 35), 2, 0.625, 1, bottom_margin=8)
            self.assertEqual([frame.stem for frame in extended], [frame.stem for frame in frames])
            with Image.open(extended[0]) as image:
                self.assertEqual(image.size, (61, 38))
            self.assertEqual(sample_frames(ffmpeg, video, extra, (5, 61, 61, 35), 2, 0, 1,
                                           bottom_margin=8), [])
            selected = folder / "精确时间补帧"
            selected.mkdir()
            sparse = sample_frames(ffmpeg, video, selected, (5, 58, 61, 35), 2, 0.625, 1,
                                   bottom_margin=8, selected_pts=(1_000_000, 1_500_000))
            self.assertEqual([p.stem for p in sparse], ["1000000", "1500000"])
            self.assertEqual([p.read_bytes() for p in sparse], [p.read_bytes() for p in extended[1:]])
