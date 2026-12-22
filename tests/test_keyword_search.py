from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.core.vector_index import SCHEMA_VERSION, import_annotations, search_keywords


FIXTURE = Path(__file__).parent / "fixtures" / "keyword_index.tsv"


class KeywordSearchTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory(prefix="关键词 检索 ")))
        self.database = folder / "台词.sqlite3"
        with patch("app.core.vector_index.refresh_embeddings", return_value=0):
            import_annotations(self.database, FIXTURE, "甲", "01", "第一集.mkv", None)
            import_annotations(self.database, FIXTURE, "甲", "02", "第二集.mkv", None)
            import_annotations(self.database, FIXTURE, "乙", "01", "另一部.mkv", None)

    def test_short_query_keeps_occurrences_and_scope(self):
        one = search_keywords(self.database, "别！", work="甲", episode="01")
        self.assertEqual(one[0]["text"], "别")
        self.assertEqual([item["start"] for item in one[0]["occurrences"]], [1.0, 3.0])
        self.assertTrue(all(item["episode"] == "01" and item["work"] == "甲"
                            for result in one for item in result["occurrences"]))
        two = search_keywords(self.database, "别走", work="甲", episode="02")
        self.assertEqual(two[0]["text"], "别走")
        self.assertEqual(len(two), 3)
        self.assertEqual(search_keywords(self.database, "别走", work="不存在"), [])

    def test_fts_requires_contiguous_match_and_preserves_symbols(self):
        results = search_keywords(self.database, "别走，等等")
        self.assertEqual([result["text"] for result in results], ["别走等等我"])
        self.assertEqual(len(results[0]["occurrences"]), 3)
        self.assertEqual(search_keywords(self.database, "别走等我"), [])
        self.assertEqual(search_keywords(self.database, "abc + 1")[0]["text"], "abc + 1")
        with closing(sqlite3.connect(self.database)) as db:
            self.assertIsNone(db.execute(
                "SELECT name FROM sqlite_schema WHERE name='keyword_terms'"
            ).fetchone())
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
            self.assertEqual(db.execute("SELECT count(*) FROM embeddings").fetchone()[0], 0)
