from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from app.core.e5_encoder import DIMENSIONS, E5Config
from app.core.vector_index import (
    SCHEMA_VERSION, correct_occurrence, import_annotations, normalize_text, open_index, search_index, search_keywords,
)


FIXTURE = Path(__file__).parent / "fixtures" / "vector_index.tsv"


class SampleEncoder:
    def __init__(self, model_dir, config):
        self.model_dir = model_dir
        self.config = config
        self.calls = []

    def encode(self, texts):
        self.calls.append(list(texts))
        vectors = np.zeros((len(texts), DIMENSIONS), dtype=np.float32)
        vectors[:, 0] = 1
        return vectors


class VectorIndexTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory(prefix="台词 索引 ")))
        self.database = folder / "结果.sqlite3"
        for name in ("model.onnx", "tokenizer.json"):
            (folder / name).write_text("fixture", encoding="utf-8")
        self.encoder = SampleEncoder(folder, E5Config("fixture"))

    def test_reopens_and_ranks_exact_before_partial_with_all_positions(self):
        build = import_annotations(self.database, FIXTURE, "作品", "01", "示例 视频.mkv", self.encoder)
        self.assertEqual(build, {"occurrences": 4, "vectors_computed": 3})
        repeat = import_annotations(self.database, FIXTURE, "作品", "01", "示例 视频.mkv", self.encoder)
        self.assertEqual(repeat, {"occurrences": 4, "vectors_computed": 0})
        self.assertEqual(len(self.encoder.calls), 1)
        matches = search_index(self.database, "ABC，会赢的", self.encoder, work="作品", episode="01")
        self.assertEqual([row["text"] for row in matches[:2]], ["abc会赢的", "我相信abc会赢的"])
        self.assertEqual([(o["start"], o["raw_text"]) for o in matches[0]["occurrences"]],
                         [(1.0, "ＡＢＣ，会赢的！"), (3.0, "abc会赢的")])
        self.assertEqual(search_index(self.database, "会赢", self.encoder, episode="02"), [])
        self.assertEqual(self.encoder.calls[-1], ["abc会赢的"])

    def test_correction_splits_then_merges_one_occurrence_and_reuses_vectors(self):
        import_annotations(self.database, FIXTURE, "作品", "01", "示例 视频.mkv", self.encoder)
        original = search_keywords(self.database, "ABC会赢的")[0]["occurrences"]
        selected = original[1]
        with open_index(self.database) as db:
            for field in ("video_width", "video_height", "subtitle_region"):
                db.execute(f"ALTER TABLE media_files DROP COLUMN {field}")
            db.execute("PRAGMA user_version=1")
        self.encoder.calls.clear()

        self.assertTrue(correct_occurrence(self.database, selected, "必胜无疑！", self.encoder))
        self.assertEqual(self.encoder.calls, [["必胜无疑"]])
        corrected = search_keywords(self.database, "必胜无疑")[0]["occurrences"][0]
        self.assertEqual(corrected, dict(selected, search_text="必胜无疑！"))
        self.assertEqual(search_keywords(self.database, "ABC会赢的")[0]["occurrences"], original[:1])
        self.assertEqual(search_index(self.database, "必胜无疑", self.encoder)[0]["occurrences"], [corrected])

        with self.assertRaisesRegex(ValueError, "已变化"):
            correct_occurrence(self.database, selected, "过时的修正", self.encoder)
        self.encoder.calls.clear()
        self.assertTrue(correct_occurrence(self.database, corrected, "ABC 会赢的", self.encoder))
        self.assertTrue(correct_occurrence(
            self.database, dict(corrected, search_text="ABC 会赢的"), "ＡＢＣ，会赢的！", self.encoder,
        ))
        self.assertEqual(self.encoder.calls, [["abc 会赢的"]])
        self.assertEqual(search_keywords(self.database, "必胜无疑"), [])
        self.assertEqual(search_keywords(self.database, "ABC会赢的")[0]["occurrences"], [
            original[0], dict(selected, search_text="ＡＢＣ，会赢的！"),
        ])
        with open_index(self.database) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM text_groups").fetchone()[0], 3)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0], 3)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_correction_rolls_back_if_the_new_vector_cannot_be_created(self):
        import_annotations(self.database, FIXTURE, "作品", "01", "示例 视频.mkv", self.encoder)
        selected = search_keywords(self.database, "请把灯关上")[0]["occurrences"][0]
        before = self.database.read_bytes()
        with patch.object(self.encoder, "encode", side_effect=RuntimeError("测试编码失败")):
            with self.assertRaisesRegex(RuntimeError, "测试编码失败"):
                correct_occurrence(self.database, selected, "麻烦关灯", self.encoder)
        self.assertEqual(self.database.read_bytes(), before)
        self.assertEqual(search_keywords(self.database, "麻烦关灯"), [])

    def test_config_and_file_changes_only_rebuild_vectors(self):
        import_annotations(self.database, FIXTURE, "作品", "01", "样例.mkv", self.encoder)
        with closing(sqlite3.connect(self.database)) as db:
            before = db.execute("SELECT * FROM line_occurrences ORDER BY id").fetchall()
        changed = SampleEncoder(self.encoder.model_dir, E5Config("fixture", prefix="passage: "))
        search_index(self.database, "会赢", changed)
        self.assertEqual([len(batch) for batch in changed.calls], [3, 1])
        (changed.model_dir / "tokenizer.json").write_text("changed", encoding="utf-8")
        search_index(self.database, "会赢", changed)
        self.assertEqual([len(batch) for batch in changed.calls], [3, 1, 3, 1])
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT * FROM line_occurrences ORDER BY id").fetchall(), before)

    def test_ass_upgrade_keeps_legacy_rows_and_indexes(self):
        for version in (1, 2):
            with self.subTest(version=version):
                path = self.database.with_name(f"旧库 {version}.sqlite3")
                import_annotations(path, FIXTURE, "作品", "01", "示例 视频.mkv", self.encoder)
                with closing(sqlite3.connect(path)) as db, db:
                    db.execute("DROP TABLE ass_sources")
                    if version == 1:
                        for name in ("video_width", "video_height", "subtitle_region"):
                            db.execute(f"ALTER TABLE media_files DROP COLUMN {name}")
                    db.execute(f"PRAGMA user_version={version}")
                    previous = [db.execute(f"SELECT * FROM {table}").fetchall()
                                for table in ("line_occurrences", "text_groups", "embeddings")]
                keyword = search_keywords(path, "abc会赢的")
                with open_index(path, upgrade_for_ass=True) as db:
                    self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
                    self.assertEqual(db.execute("SELECT * FROM ass_sources").fetchall(), [])
                    self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
                    self.assertEqual(db.execute("SELECT subtitle_region FROM media_files").fetchone()[0], None)
                    for table, rows in zip(("line_occurrences", "text_groups", "embeddings"), previous):
                        self.assertEqual([tuple(row) for row in db.execute(f"SELECT * FROM {table}")], rows)
                self.assertEqual(search_keywords(path, "abc会赢的"), keyword)

    def test_ass_upgrade_rolls_back_if_the_transaction_fails(self):
        import_annotations(self.database, FIXTURE, "作品", "01", "示例 视频.mkv", self.encoder)
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("DROP TABLE ass_sources")
            for name in ("video_width", "video_height", "subtitle_region"):
                db.execute(f"ALTER TABLE media_files DROP COLUMN {name}")
            db.execute("PRAGMA user_version=1")
        before = self.database.read_bytes()
        with self.assertRaisesRegex(RuntimeError, "建库失败"):
            with open_index(self.database, upgrade_for_ass=True) as db:
                db.execute("INSERT INTO ass_sources(media_id, track) VALUES (1, 0)")
                raise RuntimeError("建库失败")
        self.assertEqual(self.database.read_bytes(), before)
        self.assertTrue(search_keywords(self.database, "abc会赢的"))

    def test_unsupported_schema_is_reported_without_mutating_database(self):
        with closing(sqlite3.connect(self.database)) as db:
            db.execute("PRAGMA user_version=99")
        with self.assertRaisesRegex(RuntimeError, "数据库版本 99"):
            search_index(self.database, "会赢", self.encoder)
        self.assertEqual(self.encoder.calls, [])

    def test_normalization_collapses_whitespace_and_keeps_traditional_text(self):
        self.assertEqual(normalize_text(" ＡＢＣ，  勝利！ "), "abc 勝利")
