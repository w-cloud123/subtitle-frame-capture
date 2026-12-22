import hashlib
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest
from unittest.mock import patch

from app.core.library_build import find_duplicates, media_path
from app.core.media_tools import run_media_tool
from app.core.paths import AppPaths, get_paths
from app.core.subtitle_regions import subtitle_media
from app.core.vector_index import list_indexed_episodes, search_keywords
from app.ui.library_build_api import LibraryBuildApi
from app.ui.search_api import SearchApi


FIXTURE = Path(__file__).resolve().parent / "fixtures" / "packaged_subtitle.png"
BOX = [24 / 640, 250 / 360, 616 / 640, 334 / 360]
SIZE = [640, 360]


class LibraryBuildTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="桌面 建库 ")))
        self.paths = AppPaths(self.root)
        self.database = self.paths.prepare_data_dir() / "subtitle-index.sqlite3"
        self.api = LibraryBuildApi(self.paths, self.database)
        self.video = self.root / "中文 视频.mp4"

    def add_fake_video(self, path, content=b"video"):
        path.write_bytes(content)
        return path

    def build(self, episode, *, video=None, media_id=None):
        video = video or self.video
        return self.api.run(str(video), self.api._version(video), SIZE, BOX, "验收", episode, media_id)

    @unittest.skipUnless(os.name == "nt", "Windows volumes")
    def test_cross_volume_paths(self):
        other = "D" if self.root.drive.upper() != "D:" else "E"
        for file in (Path(other + ":/字幕 目录/原片.mkv"), Path(other + ":/字幕 目录/外挂.ass"),
                     Path("//server/share/video.mkv")):
            stored = media_path(self.paths, file)
            self.assertEqual(stored, str(file))
            self.assertEqual(self.root / stored, file)

    def test_offline_drive_does_not_block_duplicate_check(self):
        self.database.touch()
        self.add_fake_video(self.video)
        row = {"work": "验收", "episode": "01", "path": self.video.name}
        offline = dict(row, path="unavailable.mp4")
        resolve = Path.resolve

        def simulate_disconnect(path):
            if path.name == offline["path"]:
                raise OSError("offline volume")
            return resolve(path)

        with patch("app.core.library_build.open_index") as index, patch.object(Path, "resolve", simulate_disconnect):
            db = index.return_value.__enter__.return_value
            db.execute.return_value.fetchone.return_value = (2,)
            db.execute.return_value.fetchall.return_value = [offline, row]
            self.assertEqual(find_duplicates(self.paths, self.database, self.video), [row])

    def test_build_paths_are_relative_to_the_program(self):
        self.assertEqual(Path(media_path(self.paths, self.video)), Path(self.video.name))
        sibling = self.root.parent / "其他 目录" / self.video.name
        self.assertEqual(Path(media_path(self.paths, sibling)), Path("..", "其他 目录", self.video.name))

    def test_real_fixture_preview_check_ocr_and_search(self):
        ffmpeg = get_paths().ffmpeg
        run_media_tool([str(ffmpeg), "-v", "error", "-loop", "1", "-i", str(FIXTURE), "-t", "2",
                        "-pix_fmt", "yuv420p", str(self.video)])
        with patch.object(AppPaths, "ffmpeg", ffmpeg):
            preview = self.api.preview(str(self.video), 0, True)
            self.assertEqual(preview["size"], SIZE, preview.get("error"))
            self.assertEqual(preview["duration"], 2)
            checked = self.api.check(str(self.video), preview["version"], SIZE, BOX, 2, 0)
            self.assertEqual([item["time"] for item in checked["samples"]], [0, .5, 1, 1.5])
            self.assertIn("计划已经完成", [line["text"] for line in checked["samples"][0]["lines"]])
            self.assertEqual(self.build("01"), {"count": 1})
            renamed = self.root / "不同 目录" / "改名.mp4"
            renamed.parent.mkdir()
            shutil.copyfile(self.video, renamed)
            self.assertEqual(self.api.preview(str(renamed), 0, True)["duplicates"],
                             [{"work": "验收", "episode": "01", "path": self.video.name}])
        self.assertEqual(search_keywords(self.database, "计划已经完成")[0]["text"], "计划已经完成")

    def test_ass_import_reopen_and_export_without_ocr(self):
        fixtures = FIXTURE.parent / "ass_render"
        video = self.root / "双字幕 中文.mkv"
        external = self.root / "外挂 [中文],'.ass"
        shutil.copyfile(fixtures / "内嵌 字体 [样例] ;'.mkv", video)
        shutil.copyfile(fixtures / "外挂 [中文],'.ass", external)
        api = SearchApi(self.paths)
        with (patch.object(AppPaths, "ffmpeg", get_paths().ffmpeg),
              patch("app.ui.library_build_api.recognize", side_effect=AssertionError("ASS 不调用 OCR")),
              patch("app.ui.frame_step.load_ocr", side_effect=AssertionError("ASS 移帧不调用 OCR"))):
            preview = api.build_preview(str(video), 0, True)
            self.assertEqual([(row["track"], row["index"]) for row in preview["tracks"]], [(1, 2)])
            for episode, choice in (("01", {"track": 1}), ("02", {"path": str(external)})):
                result = api.build_episode(str(video), preview["version"], preview["size"], None,
                                           "ASS 验收", episode, None, choice)
                self.assertEqual(result, {"count": 3})
            self.assertEqual(api.subtitle_media(), {"files": []})
            reopened = SearchApi(self.paths)
            self.assertEqual(reopened.library(), {"works": [{"name": "ASS 验收", "episodes": ["01", "02"]}]})
            files = []
            for episode in ("01", "02"):
                repeated = search_keywords(self.database, "合成台词", episode=episode)[0]["occurrences"]
                self.assertEqual(len(repeated), 2)
                search = reopened.search("AAA", "ASS 验收", episode)
                occurrence = search["results"][0]["occurrences"][0]
                selected = search["search_id"], 1, 1
                self.assertEqual(occurrence["source_type"], "soft_subtitle")
                self.assertEqual(occurrence["ass_track"], 1 if episode == "01" else None)
                self.assertEqual(occurrence["ass_path"], external.name if episode == "02" else None)
                self.assertTrue(reopened.preview(*selected, False)["candidates"])
                self.assertEqual(reopened.step_frame(*selected, 1.875, 1)["review"], "ass_visible")
                self.assertEqual(reopened.step_frame(*selected, 2.625, 1)["review"], "ass_outside")
                destination = self.root / f"第 {episode} 集.png"
                with (patch("app.ui.search_api.choose_png", return_value=destination),
                      patch("app.ui.search_api.copy_png") as clipboard):
                    self.assertIn("message", reopened.export_frame(*selected, 2.0, False, "save"))
                    self.assertIn("message", reopened.export_frame(*selected, 2.0, False, "copy"))
                payload = destination.read_bytes()
                clipboard.assert_called_once_with(payload)
                files.append(payload)
            self.assertEqual(files[0], files[1])

    def test_cancellation_and_failed_rebuild_rollback(self):
        self.add_fake_video(self.video)
        second = self.add_fake_video(self.root / "另 一集.mp4")
        build_module = "app.ui.library_build_api."
        old = {"occurrences": [{"start": 0, "end": 1, "text": "原来的台词"}]}
        new = {"occurrences": [{"start": 2, "end": 3, "text": "重新识别后的台词"}]}
        with patch(build_module + "recognize", return_value=old) as recognize, \
                patch(build_module + "load_e5_encoder", return_value=object()), \
                patch("app.core.library_build.refresh_embeddings", return_value=0) as vectors:
            self.assertEqual(self.build("01"), {"count": 1})
            def pause(*_):
                entered.set()
                if not resume.wait(10):
                    raise RuntimeError("test synchronization timeout")

            def cancel_during_write(episode, video, media_id=None):
                result = []
                worker = Thread(target=lambda: result.append(self.build(episode, video=video, media_id=media_id)))
                worker.start()
                try:
                    self.assertTrue(entered.wait(10))
                    self.assertTrue(self.api.cancel())
                finally:
                    resume.set()
                    worker.join(10)
                self.assertEqual(result, [{"cancelled": True}])
                entered.clear()
                resume.clear()

            entered, resume = Event(), Event()
            with self.database.open("rb") as original:
                original_hash = hashlib.file_digest(original, "sha256").digest()
            recognize.return_value = new
            vectors.side_effect = pause
            cancel_during_write("02", second)
            cancel_during_write("01", self.video, subtitle_media(self.database)[0]["id"])
            with self.database.open("rb") as original:
                self.assertEqual(hashlib.file_digest(original, "sha256").digest(), original_hash)
            self.assertEqual(list_indexed_episodes(self.database), [{"name": "验收", "episodes": ["01"]}])
            media_id = subtitle_media(self.database)[0]["id"]
            vectors.side_effect = RuntimeError("model unavailable")
            with self.assertLogs("app.ui.library_build_api", "ERROR"):
                self.assertIn("model unavailable", self.build("01", media_id=media_id)["error"])
            self.assertEqual(search_keywords(self.database, "原来的台词")[0]["text"], "原来的台词")
            vectors.side_effect = None
            self.assertEqual(self.build("01", media_id=media_id), {"count": 1})
        self.assertFalse(search_keywords(self.database, "原来的台词"))
        self.assertEqual(search_keywords(self.database, "重新识别后的台词")[0]["text"], "重新识别后的台词")

    def test_cancelled_first_build_does_not_create_index(self):
        self.add_fake_video(self.video)
        def finish_ocr(*args, **kwargs):
            self.assertTrue(self.api.cancel())
            kwargs["cancelled"]()
        with patch("app.ui.library_build_api.recognize", side_effect=finish_ocr):
            self.assertEqual(self.build("01"), {"cancelled": True})
        self.assertFalse(self.database.exists())


if __name__ == "__main__":
    unittest.main()
