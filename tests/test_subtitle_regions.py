from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.core.media_tools import run_media_tool
from app.core.paths import AppPaths, get_paths
from app.core.subtitle_regions import save_subtitle_region
from app.core.vector_index import import_annotations, search_keywords
from app.ui.subtitle_region_api import SubtitleRegionApi
from tests.test_vector_index import FIXTURE


class SubtitleRegionTests(unittest.TestCase):
    def setUp(self):
        self.paths = AppPaths(Path(self.enterContext(TemporaryDirectory(prefix="字幕 框 "))))
        self.database = self.paths.prepare_data_dir() / "subtitle-index.sqlite3"
        with patch("app.core.vector_index.refresh_embeddings", return_value=0):
            import_annotations(self.database, FIXTURE, "样例", "01", "示例 01.mkv", None)
            import_annotations(self.database, FIXTURE, "样例", "02", "示例 02.mkv", None)

    def test_frames_save_separate_regions_and_reopen(self):
        ffmpeg = get_paths().ffmpeg
        sizes = ([160, 96], [320, 180])
        regions = ([0.125, 0.75, 0.875, 0.95], [0.2, 0.15, 0.8, 0.4])
        api = SubtitleRegionApi(self.paths, self.database)
        files = api.media()["files"]
        self.assertEqual([item["episode"] for item in files], ["01", "02"])
        with patch.object(AppPaths, "ffmpeg", ffmpeg):
            for item, size, region in zip(files, sizes, regions, strict=True):
                run_media_tool([
                    str(ffmpeg), "-v", "error", "-f", "lavfi", "-i", f"color=blue:s={size[0]}x{size[1]}:d=2",
                    "-c:v", "ffv1", str(self.paths.program_dir / item["path"]),
                ])
                frame = api.frame(item["id"], item["time"])
                self.assertEqual(list(frame["size"]), size)
                self.assertTrue(frame["image"].startswith("data:image/png;base64,"))
                self.assertIsNone(frame["region"])
                self.assertEqual(api.save(item["id"], region), {"saved": True, "changed": True})
                self.assertFalse(api.save(item["id"], region)["changed"])
            reopened = SubtitleRegionApi(self.paths, self.database)
            for item, size, region in zip(files, sizes, regions, strict=True):
                frame = reopened.frame(item["id"], 0.4)
                self.assertEqual((list(frame["size"]), frame["region"]), (size, region))
            self.assertTrue(reopened.save(files[0]["id"], [0, 0.5, 1, 1])["changed"])
            self.assertEqual(reopened.frame(files[1]["id"], 0.5)["region"], regions[1])

    def test_legacy_database_keeps_search_and_rejects_region_writes(self):
        with closing(sqlite3.connect(self.database)) as db, db:
            for column in ("video_width", "video_height", "subtitle_region"):
                db.execute(f"ALTER TABLE media_files DROP COLUMN {column}")
            db.execute("PRAGMA user_version=1")
        self.assertEqual(search_keywords(self.database, "abc会赢的", episode="01")[0]["text"], "abc会赢的")
        with self.assertRaisesRegex(RuntimeError, "保留旧索引"):
            save_subtitle_region(self.database, 1, "示例 01.mkv", (160, 96), [0.1, 0.7, 0.9, 0.9])
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertNotIn("subtitle_region", [row[1] for row in db.execute("PRAGMA table_info(media_files)")])

    def test_rejects_empty_or_out_of_frame_box(self):
        for region in ([0.2, 0.9, 0.2, 1], [0, 0, 1.01, 1], [0, 0, 0.001, 1]):
            with self.assertRaisesRegex(ValueError, "重新框选"):
                save_subtitle_region(self.database, 1, "示例 01.mkv", (160, 96), region)
