import json
from pathlib import Path
import unittest
from unittest.mock import patch

from app.core.search_fusion import fuse_rankings
from app.core.vector_index import search_fused


FIXTURE = Path(__file__).parent / "fixtures" / "rrf_rankings.json"


class SearchFusionTests(unittest.TestCase):
    def test_literal_priority_rank_fusion_and_occurrence_deduplication(self):
        sample = json.loads(FIXTURE.read_text(encoding="utf-8"))
        routes = [[{"text": text, "score": 99.0, "occurrences": [{"start": 1}, {"start": 3}]}
                   for text in route] for route in sample["routes"]]
        for count, expected in enumerate(sample["expected"], 2):
            results = fuse_rankings(sample["query"], routes[:count])
            self.assertEqual([item["text"] for item in results], expected)
            self.assertEqual(results[0]["occurrences"], [{"start": 1}, {"start": 3}])
        self.assertAlmostEqual(fuse_rankings(sample["query"], routes)[0]["score"], 1/64 + 2/61)
        self.assertEqual(fuse_rankings(sample["query"], [[], []]), [])

    def test_fusion_uses_same_scope_for_each_route(self):
        database, encoder = Path("样例.sqlite3"), object()
        scope = {"work": "作品", "episode": "01"}
        with (patch("app.core.vector_index.search_index", return_value=[]) as semantic,
              patch("app.core.vector_index.search_keywords", return_value=[]) as keyword,
              patch("app.core.vector_index.search_fuzzy", return_value=[]) as fuzzy):
            self.assertEqual(search_fused(database, "关门", encoder, **scope), [])
            fuzzy.assert_not_called()
            self.assertEqual(search_fused(database, "关门", encoder, include_fuzzy=True, **scope), [])
            semantic.assert_called_with(database, "关门", encoder, **scope)
            keyword.assert_called_with(database, "关门", **scope)
            fuzzy.assert_called_once_with(database, "关门", **scope)
