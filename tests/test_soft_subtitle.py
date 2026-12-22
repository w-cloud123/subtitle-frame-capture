from io import BytesIO
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from app.core.media_tools import run_media_tool
from app.core.paths import AppPaths, get_paths
from app.core.screenshots import capture_adjacent, capture_occurrence, capture_selected_png
from app.core.soft_subtitle import export_frame, import_ass, parse_ass, subtitle_tracks


FIXTURE = Path(__file__).parent / "fixtures" / "styled_dialogue.ass"
EXPECTED = {"source_type": "soft_subtitle", "text": "中文,试验\n下一行 你", "start": 0.5, "end": 1.5}


class SoftSubtitleTests(unittest.TestCase):
    def test_reads_text_but_excludes_comments_and_drawings(self):
        script = FIXTURE.read_text(encoding="utf-8")
        self.assertEqual(parse_ass(script, FIXTURE), [EXPECTED])
        invalid = script.replace("0:00:01.50", "0:00:00.50", 1)
        with self.assertRaisesRegex(ValueError, r"styled_dialogue\.ass 第 \d+ 行.*结束时间"):
            parse_ass(invalid, FIXTURE)

    def test_selects_embedded_track_and_renders_both_sources(self):
        paths = get_paths()
        with TemporaryDirectory(prefix="ASS 测试 ") as directory:
            temp = Path(directory)
            export_paths = AppPaths(temp)
            export_paths.ffmpeg.parent.mkdir()
            for name in ("ffmpeg.exe", "ffprobe.exe", "libfribidi-0.dll"):
                source = paths.ffmpeg.with_name(name)
                if name != "libfribidi-0.dll" or source.is_file():
                    shutil.copyfile(source, export_paths.ffmpeg.with_name(name))
            external = temp / "外挂字幕 [中文],'.ass"
            shutil.copyfile(FIXTURE, external)
            srt = temp / "other.srt"
            srt.write_text("1\n00:00:00,500 --> 00:00:01,500\nother track\n", encoding="utf-8")
            video = temp / "内嵌样例 [中文];'.mkv"
            run_media_tool([
                str(paths.ffmpeg), "-v", "error", "-f", "lavfi", "-i", "color=black:s=320x180:r=8:d=2",
                "-i", str(srt), "-i", str(external), "-map", "0:v:0", "-map", "1:s:0", "-map", "2:s:0",
                "-metadata:s:s:1", "language=zho", "-c:v", "ffv1", "-c:s", "copy", "-output_ts_offset", "7", str(video),
            ])
            tracks, _ = subtitle_tracks(paths.ffmpeg, video)
            self.assertEqual([(item["track"], item["index"]) for item in tracks], [(1, 2)])
            with self.assertRaisesRegex(ValueError, "没有编号 0 的内嵌 ASS 轨"):
                import_ass(paths.ffmpeg, video, None, 0)
            embedded, metadata = import_ass(paths.ffmpeg, video, None, 1)
            self.assertEqual(float(metadata["start_time"]), 7.0)
            self.assertEqual(embedded, [EXPECTED])
            self.assertEqual(import_ass(paths.ffmpeg, video, external, None)[0], embedded)

            original = temp / "内嵌.png"
            sidecar = temp / "外挂.png"
            blank = temp / "字幕前.png"
            export_frame(export_paths, video, None, 1, 1.0, original, metadata)
            export_frame(export_paths, video, external, None, 1.0, sidecar, metadata)
            export_frame(export_paths, video, None, 1, 0.25, blank, metadata)
            self.assertEqual(original.read_bytes(), sidecar.read_bytes())
            with Image.open(original) as image:
                rgb = image.convert("RGB")
                self.assertEqual(rgb.size, (320, 180))
                self.assertLess(rgb.getbbox()[3], 90)
                self.assertTrue(any(red > 150 and green > 150 and blue < 80 for red, green, blue in rgb.getdata()))
            with Image.open(blank) as image:
                self.assertIsNone(image.convert("RGB").getbbox())

    def test_desktop_frames_apply_attachment_fonts_to_external_ass(self):
        fixtures = FIXTURE.parent / "ass_render"
        video = fixtures / "内嵌 字体 [样例] ;'.mkv"
        missing = fixtures / "内嵌 无字体.mkv"
        sidecar = fixtures / "外挂 [中文],'.ass"
        rows, _ = import_ass(get_paths().ffmpeg, video, sidecar, None)
        line = next(item for item in rows if item["start"] <= 2 < item["end"])
        embedded = dict(line, path=str(video), episode="01", ass_track=1, ass_path=None)
        external = dict(embedded, ass_path=str(sidecar), ass_track=None)
        with TemporaryDirectory(prefix="ASS 原图 ") as folder:
            paths = AppPaths(Path(folder))
            with patch.object(AppPaths, "ffmpeg", get_paths().ffmpeg):
                attached = capture_selected_png(paths, embedded, 2.0, False)
                rendered = capture_selected_png(paths, external, 2.0, False)
                fallback = capture_selected_png(paths, dict(external, path=str(missing)), 2.0, False)
                self.assertEqual(rendered, attached)
                self.assertNotEqual(rendered, fallback)
                self.assertEqual(capture_adjacent(paths, external, 1.875, 1), (2.0, rendered))
                with capture_occurrence(paths, external) as frames:
                    self.assertTrue(frames)
                    for seconds, frame in frames:
                        self.assertLess(seconds, external["end"])
                        with Image.open(BytesIO(frame.read_bytes())) as image:
                            self.assertIsNotNone(image.convert("RGB").getbbox())
            self.assertEqual(list(paths.cache_dir.iterdir()), [])
