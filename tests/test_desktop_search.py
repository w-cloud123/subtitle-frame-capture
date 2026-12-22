from os import utime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from app.core.e5_encoder import E5Config
from app.core.media_tools import run_media_tool
from app.core.paths import AppPaths, get_paths
from app.core.vector_index import import_annotations, indexed_media, insert_occurrences, open_index, relink_indexed_media
from app.ui.search_api import SearchApi
from tests.test_vector_index import FIXTURE, SampleEncoder


class DesktopSearchTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory(prefix="桌面 检索 ")))
        self.paths = AppPaths(folder)
        self.database = self.paths.prepare_data_dir() / "subtitle-index.sqlite3"
        self.encoder = SampleEncoder(folder, E5Config("fixture"))
        for model_part in ("model.onnx", "tokenizer.json"):
            (folder / model_part).write_text("fixture", encoding="utf-8")
        self.api = SearchApi(self.paths)

    def test_scope_limits_results_and_keeps_all_occurrences(self):
        import_annotations(self.database, FIXTURE, "作品甲", "01", "示例 01.mp4", self.encoder)
        import_annotations(self.database, FIXTURE, "作品乙", "02", "示例 02.mp4", self.encoder)
        self.assertEqual(self.api.library(), {"works": [
            {"name": "作品乙", "episodes": ["02"]}, {"name": "作品甲", "episodes": ["01"]},
        ]})
        with patch("app.ui.search_api.load_e5_encoder", return_value=self.encoder) as load:
            combined = self.api.search("abc会赢的", None, None)["results"][0]
            filtered = self.api.search("abc会赢的", "作品乙", "02")["results"][0]
            empty = self.api.search("abc会赢的", "作品乙", "01")["results"]
        self.assertEqual(combined["text"], "abc会赢的")
        self.assertEqual(len(combined["occurrences"]), 4)
        self.assertEqual([(o["episode"], o["start"]) for o in filtered["occurrences"]], [("02", 1.0), ("02", 3.0)])
        self.assertEqual(empty, [])
        load.assert_called_once_with()

    def test_browse_groups_and_orders_only_the_selected_episode(self):
        with open_index(self.database, create=True) as db:
            later = indexed_media(db, "作品甲", "01", "后段.mp4")
            insert_occurrences(db, later, [(5, 6, "ＡＢＣ，会赢的！"), (6, 7, "稍后见")])
            earlier = indexed_media(db, "作品甲", "01", "先段.mp4")
            insert_occurrences(db, earlier, [(1, 2, "我相信abc会赢的"), (3, 4, "abc会赢的")])
            other = indexed_media(db, "作品甲", "02", "别集.mp4")
            insert_occurrences(db, other, [(0, 1, "abc会赢的")])
            another_work = indexed_media(db, "作品乙", "01", "别的作品.mp4")
            insert_occurrences(db, another_work, [(0, 1, "abc会赢的")])
            db.execute("PRAGMA user_version=1")
        with patch("app.ui.search_api.load_e5_encoder") as load:
            response = self.api.browse_episode("作品甲", "01")
        load.assert_not_called()
        groups = response["results"]
        self.assertEqual([group["text"] for group in groups], ["我相信abc会赢的", "abc会赢的", "稍后见"])
        self.assertEqual([item["start"] for item in groups[1]["occurrences"]], [3, 5])
        self.assertEqual([item["raw_text"] for item in groups[1]["occurrences"]], ["abc会赢的", "ＡＢＣ，会赢的！"])
        self.assertEqual(self.api.browse_episode("作品乙", "02")["results"], [])
        self.assertIn("请先选择", self.api.browse_episode("作品甲", None)["error"])

    def test_browse_and_search_keep_independent_preview_positions(self):
        import_annotations(self.database, FIXTURE, "作品", "01", "示例.mp4", self.encoder)
        browse = self.api.browse_episode("作品", "01")
        with patch("app.ui.search_api.load_e5_encoder", return_value=self.encoder):
            search = self.api.search("abc会赢的", None, None)
        with patch.object(self.api._preview, "candidates", return_value=[{"time": 3.5}]) as capture:
            self.api.preview(browse["browse_id"], 1, 2, True)
            capture.assert_called_once_with(browse["results"][0]["occurrences"][1], True)
            self.api.browse_episode("作品", "01")
            self.assertIn("已变化", self.api.preview(browse["browse_id"], 1, 2, True)["error"])
            self.assertEqual(self.api.preview(search["search_id"], 1, 2, True), {"candidates": [{"time": 3.5}]})
            with patch.object(self.api._build, "run", return_value={"count": 1}):
                self.api.build_episode(None, None, None, None, None, None, None)
            self.assertIn("已变化", self.api.preview(search["search_id"], 1, 2, True)["error"])

    def test_correction_refreshes_sidebar_and_search_and_preserves_the_source_occurrence(self):
        import_annotations(self.database, FIXTURE, "作品", "01", "示例.mp4", self.encoder)
        browse = self.api.browse_episode("作品", "01")
        selected = (browse["browse_id"], 1, 2)
        with patch("app.ui.search_api.load_e5_encoder", return_value=self.encoder):
            search = self.api.search("abc会赢的", None, None)
            self.assertIn("请输入", self.api.correct_subtitle(*selected, "！？")["error"])
            self.assertTrue(self.api.correct_subtitle(*selected, "必胜无疑")["updated"])
            self.assertIn("已变化", self.api.preview(*selected, True)["error"])
            self.assertIn("已变化", self.api.preview(search["search_id"], 1, 2, True)["error"])
            reopened = SearchApi(self.paths)
            match = reopened.search("必胜无疑", None, None)
        occurrence = match["results"][0]["occurrences"][0]
        self.assertEqual(occurrence, dict(browse["results"][0]["occurrences"][1], search_text="必胜无疑"))
        groups = reopened.browse_episode("作品", "01")["results"]
        self.assertEqual([(g["text"], len(g["occurrences"])) for g in groups][:2], [
            ("abc会赢的", 1), ("必胜无疑", 1),
        ])
        self.encoder.calls.clear()
        corrected = (match["search_id"], 1, 1)
        self.assertFalse(reopened.correct_subtitle(*corrected, "必胜无疑")["updated"])
        self.assertEqual(self.encoder.calls, [])

    def test_search_history_restores_scope_and_caps_recent_successful_searches(self):
        import_annotations(self.database, FIXTURE, "作品甲", "01", "示例.mp4", self.encoder)
        self.assertEqual(self.api.search_history(), {"entries": []})
        with patch("app.ui.search_api.load_e5_encoder", return_value=self.encoder):
            for index in range(21):
                self.api.search(f" 搜索 {index} ", "作品甲", "01")
            self.api.search("搜索 20", None, "01")
            self.api.search("搜索 2", "作品甲", "01")
            self.api.search("搜索 20", "作品甲", "02")
        reopened = SearchApi(self.paths)
        entries = reopened.search_history()["entries"]
        self.assertEqual(len(entries), 20)
        self.assertEqual(entries[:4], [
            {"query": "搜索 20", "work": "作品甲", "episode": "02"},
            {"query": "搜索 2", "work": "作品甲", "episode": "01"},
            {"query": "搜索 20", "work": None, "episode": "01"},
            {"query": "搜索 20", "work": "作品甲", "episode": "01"},
        ])
        self.assertEqual(sum(entry["query"] == "搜索 2" for entry in entries), 1)
        self.assertFalse(any(entry["query"] == "搜索 0" for entry in entries))
        before = self.database.read_bytes()
        self.assertEqual(reopened.clear_search_history(), {"entries": []})
        self.assertEqual(SearchApi(self.paths).search_history(), {"entries": []})
        self.assertFalse((self.paths.data_dir / "search-history.json").exists())
        self.assertEqual(self.database.read_bytes(), before)

    def test_history_failure_does_not_discard_search_results_or_overwrite_history(self):
        import_annotations(self.database, FIXTURE, "作品", "01", "示例.mp4", self.encoder)
        history = self.paths.data_dir / "search-history.json"
        with patch("app.ui.search_api.load_e5_encoder", side_effect=RuntimeError("fixture")):
            with self.assertLogs("app.ui.search_api", "ERROR"):
                self.assertIn("error", self.api.search("会赢的", None, None))
        self.assertFalse(history.exists())
        history.write_bytes(b"broken JSON")
        with patch("app.ui.search_api.load_e5_encoder", return_value=self.encoder):
            with self.assertLogs("app.ui.search_api", "ERROR"):
                result = self.api.search("会赢的", None, None)
                self.assertTrue(result["results"])
                self.assertIn("history_error", result)
                self.assertIn("error", self.api.search_history())
        self.assertEqual(history.read_bytes(), b"broken JSON")
        self.assertEqual(self.api.clear_search_history(), {"entries": []})
        self.assertNotIn("history_error", self.api.search("会赢的", None, None))
        before = history.read_bytes()
        with patch("app.ui.search_history.Path.replace", side_effect=PermissionError("fixture")):
            with self.assertLogs("app.ui.search_api", "ERROR"):
                self.assertIn("history_error", self.api.search("关灯", None, None))
        self.assertEqual(history.read_bytes(), before)
        self.assertEqual({file.name for file in self.paths.data_dir.iterdir()},
                         {"search-history.json", "subtitle-index.sqlite3"})

    def test_missing_index_and_invalid_query_are_reported_before_loading_model(self):
        with self.assertLogs("app.ui.search_api", "WARNING"):
            library = self.api.library()
            self.assertIn("尚未建立", library["error"])
            self.assertTrue(library["empty"])
        with patch("app.ui.search_api.load_e5_encoder") as load:
            self.assertIn("请输入", self.api.search("？！", None, None)["error"])
        load.assert_not_called()

    def test_model_load_failure_is_reported_and_can_be_retried(self):
        import_annotations(self.database, FIXTURE, "作品", "01", "示例.mp4", self.encoder)
        with patch("app.ui.search_api.load_e5_encoder", side_effect=[RuntimeError("fixture"), self.encoder]):
            with self.assertLogs("app.ui.search_api", "ERROR"):
                self.assertIn("语义模型加载失败", self.api.search("会赢的", None, None)["error"])
            self.assertTrue(self.api.search("会赢的", None, None)["results"])

    def test_preview_uses_the_selected_occurrence_and_rejects_stale_results(self):
        import_annotations(self.database, FIXTURE, "作品", "01", "示例 01.mp4", self.encoder)
        with patch("app.ui.search_api.load_e5_encoder", return_value=self.encoder):
            first = self.api.search("abc会赢的", None, None)
            with patch.object(self.api._preview, "candidates", return_value=[{"time": 3.5}]) as capture:
                result = self.api.preview(first["search_id"], 1, 2, True)
                capture.assert_called_once_with(first["results"][0]["occurrences"][1], True)
            self.assertEqual(result, {"candidates": [{"time": 3.5}]})
            with self.assertLogs("app.ui.search_api", "ERROR"):
                missing = self.api.preview(first["search_id"], 1, 2, True)["error"]
            self.assertIn("示例 01.mp4", missing)
            self.api.search("把灯关上", None, None)
        self.assertIn("检索结果已变化", self.api.preview(first["search_id"], 1, 2, True)["error"])

    def test_relink_previews_before_saving_and_preserves_occurrences(self):
        original = self.paths.program_dir / "第 01 集.mp4"
        moved = self.paths.program_dir / "搬到这里" / "原视频 新名称.mp4"
        moved.parent.mkdir()
        ffmpeg = get_paths().ffmpeg
        subtitle = FIXTURE.with_name("packaged_subtitle.png")
        run_media_tool([str(ffmpeg), "-v", "error", "-loop", "1", "-i", str(subtitle), "-t", "9",
                        "-pix_fmt", "yuv420p", str(original)])
        import_annotations(self.database, FIXTURE, "原作品", "01", original.name, self.encoder)
        import_annotations(self.database, FIXTURE, "另一个作品", "02", "第 02 集.mp4", self.encoder)
        original.rename(moved)
        before = self.database.read_bytes()
        native = Mock()
        native.create_file_dialog.side_effect = [None, (str(moved),), (str(moved),)]

        with (patch.object(AppPaths, "ffmpeg", ffmpeg),
              patch("app.ui.search_api.load_e5_encoder", return_value=self.encoder),
              patch("app.ui.search_api.webview.windows", [native])):
            search = self.api.search("abc会赢的", "原作品", "01")
            selected = (search["search_id"], 1, 2)
            self.assertTrue(self.api.preview(*selected, False).get("can_relink"))
            self.assertEqual(self.api.choose_relink_video(*selected), {"cancelled": True})
            self.assertEqual(self.database.read_bytes(), before)

            preview = self.api.choose_relink_video(*selected)
            self.assertTrue(preview.get("token"), preview)
            self.assertTrue(preview["image"].startswith("data:image/png;base64,"))
            self.assertLessEqual(3.0, preview["time"])
            self.assertLessEqual(preview["time"], 4.0)
            self.assertEqual(self.database.read_bytes(), before)
            self.assertIn("已失效", self.api.confirm_relink_video(search["search_id"], 1, 1, preview["token"])["error"])

            stamp = moved.stat()
            utime(moved, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 2_000_000_000))
            self.assertIn("发生了变化", self.api.confirm_relink_video(*selected, preview["token"])["error"])
            self.assertEqual(self.database.read_bytes(), before)

            preview = self.api.choose_relink_video(*selected)
            self.assertEqual(self.api.confirm_relink_video(*selected, preview["token"]), {"updated": True})
            candidates = self.api.preview(*selected, False)["candidates"]
            saved = self.paths.program_dir / "重新定位 截图.png"
            with patch("app.ui.search_api.choose_png", return_value=saved):
                result = self.api.export_frame(*selected, candidates[0]["time"], False, "save")
                self.assertIn("原图已保存", result.get("message", ""), result)
            with Image.open(saved) as image:
                self.assertEqual(image.size, (640, 360))

            reopened = SearchApi(self.paths).search("abc会赢的", None, None)
            occurrences = reopened["results"][0]["occurrences"]
            self.assertEqual([(item["episode"], item["start"], Path(item["path"])) for item in occurrences], [
                ("01", 1.0, moved.relative_to(self.paths.program_dir)),
                ("01", 3.0, moved.relative_to(self.paths.program_dir)),
                ("02", 1.0, Path("第 02 集.mp4")),
                ("02", 3.0, Path("第 02 集.mp4")),
            ])

    def test_v1_relink_keeps_both_records_when_path_conflicts(self):
        import_annotations(self.database, FIXTURE, "作品", "01", "旧.mp4", self.encoder)
        import_annotations(self.database, FIXTURE, "作品", "01", "已入库.mp4", self.encoder)
        with open_index(self.database) as db:
            for field in ("video_width", "video_height", "subtitle_region"):
                db.execute(f"ALTER TABLE media_files DROP COLUMN {field}")
            db.execute("PRAGMA user_version=1")
        source = {"work": "作品", "episode": "01", "path": "旧.mp4"}

        with self.assertRaisesRegex(ValueError, "已关联"):
            relink_indexed_media(self.database, source, "已入库.mp4")
        relink_indexed_media(self.database, source, "新.mp4")
        with open_index(self.database) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertEqual([tuple(row) for row in db.execute(
                "SELECT id, path FROM media_files ORDER BY id"
            )], [(1, "新.mp4"), (2, "已入库.mp4")])
            self.assertEqual([tuple(row) for row in db.execute(
                "SELECT media_id, COUNT(*) FROM line_occurrences GROUP BY media_id ORDER BY media_id"
            )], [(1, 4), (2, 4)])
