from contextlib import nullcontext
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PIL import Image

from app.core.library_build import store_episode
from app.core.media_tools import run_media_tool
from app.core.paths import AppPaths, get_paths
from app.core.vector_index import correct_occurrence, list_indexed_episodes, open_index
from app.ui.search_api import SearchApi


class ReleaseSafetyTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="发布保护 ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.paths = AppPaths(self.root)
        self.paths.prepare_data_dir()
        self.database = self.paths.data_dir / "subtitle-index.sqlite3"
        self.item = {"work": "测试", "episode": "1", "path": "素材.mkv",
                     "size": (160, 96), "region": [0, 0.5, 1, 1]}
        self.lines = [{"start": 0.25, "end": 1.25, "text": "原始台词"}]

    def store(self, item, lines):
        with patch("app.core.library_build.refresh_embeddings"):
            return store_episode(self.database, item, lines, None, lambda: None, nullcontext)

    def test_exact_correction_survives_and_unmatched_rebuild_is_refused(self):
        self.assertEqual(self.store(self.item, self.lines * 2), 1)
        self.store(dict(self.item, episode="10"), self.lines)
        self.store(dict(self.item, episode="2"), self.lines)
        self.assertEqual(list_indexed_episodes(self.database)[0]["episodes"], ["1", "2", "10"])
        occurrence = dict(self.item, source_type="hard_subtitle", start=0.25, end=1.25,
                          raw_text="原始台词", search_text="原始台词")
        with patch("app.core.vector_index.refresh_embeddings"):
            self.assertTrue(correct_occurrence(self.database, occurrence, "修正台词", None))
        with open_index(self.database) as db:
            stored = db.execute("SELECT id, subtitle_region FROM media_files WHERE episode='1'").fetchone()
        rebuild = dict(self.item, id=stored[0], saved_region=stored[1])
        self.store(rebuild, self.lines)
        with self.assertRaisesRegex(RuntimeError, "无法匹配"):
            self.store(rebuild, [dict(self.lines[0], end=1.5)])
        backups = list((self.database.parent / "backups").glob("*.sqlite3"))
        self.assertEqual(len(backups), 1)
        for path in (self.database, backups[0]):
            with open_index(path, readonly=True) as db:
                rows = db.execute("SELECT media_id, search_text FROM line_occurrences ORDER BY media_id").fetchall()
                self.assertEqual([tuple(row) for row in rows], [(1, "修正台词"), (2, "原始台词"), (3, "原始台词")])

    def test_replacement_during_save_cannot_export_an_unpreviewed_frame(self):
        ffmpeg = get_paths().ffmpeg
        video = self.root / self.item["path"]
        destination = self.root / "frame.png"

        def sample(color):
            run_media_tool([str(ffmpeg), "-y", "-v", "error", "-f", "lavfi", "-i",
                            f"color={color}:s=160x96:r=8:d=2", "-c:v", "ffv1", str(video)])

        def choose_destination(_):
            sample("blue")
            return destination

        sample("red")
        occurrence = dict(self.item, source_type="hard_subtitle", start=0.25, end=1.25,
                          raw_text="原始台词", search_text="原始台词")
        api = SearchApi(self.paths)
        api._search_id = 2
        api._results = [{"occurrences": [occurrence]}]
        with patch.object(AppPaths, "ffmpeg", ffmpeg):
            selected = api.preview(2, 1, 1, False)["candidates"][0]
            stamp = selected["time"]
            with patch("app.ui.search_api.copy_png") as clipboard:
                self.assertIn("message", api.export_frame(2, 1, 1, stamp, False, "copy"))
                with Image.open(BytesIO(clipboard.call_args.args[0])) as copied:
                    self.assertGreater(copied.getpixel((12, 12))[0], 200)
            with patch("app.ui.search_api.choose_png", side_effect=choose_destination):
                self.assertIn("画面已变化", api.export_frame(2, 1, 1, stamp, False, "save")["error"])
            self.assertFalse(destination.exists())
            with patch("app.ui.search_api.copy_png") as clipboard:
                self.assertIn("画面已变化", api.export_frame(2, 1, 1, stamp, False, "copy")["error"])
                clipboard.assert_not_called()

    def test_old_ass_index_is_backed_up_before_explicit_upgrade(self):
        from app.core.vector_index import SCHEMA_VERSION

        if SCHEMA_VERSION < 3:
            self.skipTest("独立 ASS 版覆盖升级")
        self.store(self.item, self.lines)
        with open_index(self.database) as db:
            db.execute("DROP TABLE ass_sources")
            db.execute("PRAGMA user_version=2")
        with self.assertRaisesRegex(RuntimeError, "确认"):
            with open_index(self.database, upgrade_for_ass=True, confirm_ass_upgrade=False):
                self.fail("未经确认不应进入升级后的索引")
        with open_index(self.database, upgrade_for_ass=True) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 3)
        (backup,) = (self.database.parent / "backups").glob("*.sqlite3")
        with open_index(backup, readonly=True) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT search_text FROM line_occurrences").fetchone()[0], "原始台词")
