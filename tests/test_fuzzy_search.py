from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.core.fuzzy_search import substring_edit_distance
from app.core.vector_index import import_annotations, search_fuzzy


FIXTURES = Path(__file__).parent / "fixtures"


class FuzzySearchTests(unittest.TestCase):
    def test_local_distance_handles_single_edits(self):
        sample = json.loads((FIXTURES / "fuzzy_queries.json").read_text(encoding="utf-8"))
        for query, target, edits in sample["queries"]:
            with self.subTest(query=query):
                self.assertEqual(substring_edit_distance(query, target), edits)
                self.assertEqual(substring_edit_distance(query, sample["source"]), edits)
        self.assertGreater(substring_edit_distance("等你离开", sample["source"]), 1)

    def test_search_preserves_exact_priority_scope_and_occurrences(self):
        with TemporaryDirectory(prefix="容错 台词 ") as directory:
            root = Path(directory)
            index = root / "索引.sqlite3"
            fixture = root / "字幕.tsv"
            fixture.write_text(
                "fixture\t1\t2\t等我回来\nfixture\t3\t4\t等我回来！\n"
                "fixture\t5\t6\t请等我回来以后再出发\nfixture\t7\t8\t等你回来\n",
                encoding="utf-8",
            )
            with patch("app.core.vector_index.refresh_embeddings", return_value=0):
                import_annotations(index, fixture, "甲", "01", "一.mkv", None)
                import_annotations(index, fixture, "甲", "02", "二.mkv", None)

            exact = search_fuzzy(index, "等我回来！", work="甲", episode="01")
            self.assertEqual([r["edit_distance"] for r in exact], [0, 0, 1])
            self.assertEqual(exact[0]["text"], "等我回来")
            self.assertEqual([r["start"] for r in exact[0]["occurrences"]], [1, 3])
            self.assertTrue(all(item["episode"] == "01" for r in exact for item in r["occurrences"]))
            self.assertEqual(search_fuzzy(index, "等我回未", episode="01")[0]["text"], "等我回来")
            self.assertEqual(search_fuzzy(index, "等未"), [])
            self.assertEqual(search_fuzzy(index, "等我", work="乙"), [])
            with closing(sqlite3.connect(index)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM embeddings").fetchone()[0], 0)
