import argparse
import hashlib
import json
import logging
import shutil
from collections import Counter
from pathlib import Path

from app.core.e5_encoder import load_e5_encoder
from app.core.paths import AppPaths
from app.core.vector_index import (
    browse_indexed_episode, indexed_media, insert_occurrences, normalize_text,
    open_index, read_annotations, refresh_embeddings,
)
from app.ui.search_api import SearchApi

SCOPES = {"b": ("假面骑士 Build", "49"), "z": ("假面骑士ZZZ", "01")}
TOLERANCE = 0.125


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(directory, name, payload):
    (directory / name).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )


def compact(text):
    return normalize_text(text).replace(" ", "")


def summarize(rows):
    total = len(rows)
    available = sum(row["ocr"] == "correct" for row in rows)
    hit = sum(row["rank"] is not None for row in rows)
    return {
        "total": total, "available": available, "hits": hit,
        "overall_rate": hit / total if total else None,
        "search_rate": hit / available if available else None,
        "ocr_status": dict(Counter(row["ocr"] for row in rows)),
        "ranks": dict(Counter(row["rank"] for row in rows if row["rank"] is not None)),
    }


def target_status(rows, start, end, expected):
    nearby = [row for row in rows if row["start"] <= end + TOLERANCE
              and row["end"] >= start - TOLERANCE]
    exact = {(row["start"], row["end"]) for row in nearby if compact(row["raw_text"]) == compact(expected)}
    return (("correct" if exact else "wrong" if nearby else "missing"), exact, nearby)


def main():
    parser = argparse.ArgumentParser(description="用固定题集评估桌面默认检索。")
    parser.add_argument("inputs", type=Path, help="固定题集及素材的 SHA-256 清单")
    parser.add_argument("workspace", type=Path, help="新的验收目录")
    args = parser.parse_args()
    output = args.workspace.resolve()
    database = output / "data/subtitle-index.sqlite3"
    inputs = {item["name"]: item for item in read(args.inputs)}

    def input_path(name):
        return Path(inputs[name]["path"])

    for item in inputs.values():
        with Path(item["path"]).open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != item["sha256"]:
                raise ValueError(f"验收输入已变更：{item['name']}，{item['path']}")

    questions = read(input_path("questions"))
    b49 = read(input_path("build49_annotations"))
    zzz = read_annotations(input_path("zzz01_annotations"))
    annotations = {
        **{f"b{i:02}": (item["start"], item["end"], item["text"]) for i, item in enumerate(b49, 1)},
        **{f"z{i:02}": item for i, item in enumerate(zzz, 1)},
    }
    probes = []
    for key, accurate, fuzzy, kind in questions["questions"]:
        expected = annotations[key][2]
        if accurate:
            assert compact(accurate) and compact(accurate) in compact(expected), key
            probes.append((key, accurate, "accurate"))
        if fuzzy:
            assert kind in {"typo", "paraphrase", "intent"} and compact(fuzzy) not in compact(expected), key
            probes.append((key, fuzzy, kind))
    assert len(probes) == 80 and sum(kind == "accurate" for _, _, kind in probes) == 40
    assert len(questions["explore"]) == 12
    print("Frozen 40 accurate + 40 fuzzy + 12 exploratory queries validated.", flush=True)

    output.mkdir()
    database.parent.mkdir()
    shutil.copyfile(input_path("build49_index"), database)
    z_items = read(input_path("zzz01_ocr"))["occurrences"]
    records = [
        (item["start"], item["end"], " ".join(item["text"].splitlines()))
        for item in z_items if normalize_text(item["text"])
    ]
    with open_index(database) as db:
        assert db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        media_id = indexed_media(db, *SCOPES["z"], "假面骑士ZZZ-第01集.mp4")
        insert_occurrences(db, media_id, records)
        recalculated = refresh_embeddings(db, load_e5_encoder())
        stored = dict(db.execute(
            "SELECT w.name, count(*) FROM line_occurrences l JOIN media_files m ON m.id=l.media_id "
            "JOIN works w ON w.id=m.work_id GROUP BY w.name",
        ).fetchall())
        assert stored == {SCOPES["b"][0]: 575, SCOPES["z"][0]: 372}, stored
        assert db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    index_sha256 = hashlib.sha256(database.read_bytes()).hexdigest()
    print(f"Local combined index: {stored}; recomputed {recalculated} vectors.", flush=True)
    indexed = {
        key: [row for group in browse_indexed_episode(database, *scope) for row in group["occurrences"]]
        for key, scope in SCOPES.items()
    }
    targets = {}
    for label, (start, end, expected) in annotations.items():
        status, exact, nearby = target_status(indexed[label[0]], start, end, expected)
        targets[label] = dict(ocr=status, exact=exact, nearby=nearby, expected=expected)
    write(output, "ocr-annotation-audit.json", [
        {"id": key, "ocr": data["ocr"], "expected": data["expected"], "positions": sorted(data["exact"]),
         "nearby": [{"text": item["raw_text"], "start": item["start"], "end": item["end"]} for item in data["nearby"]]}
        for key, data in targets.items()
    ])

    api = SearchApi(AppPaths(output))

    def search(query, scope=(None, None)):
        result = api.search(query, *scope)
        if "error" in result:
            raise RuntimeError(f"桌面检索失败：{query!r}，{scope}：{result['error']}")
        assert len(result["results"]) <= 10
        return result["results"]

    rows = []
    for number, (label, query, kind) in enumerate(probes, 1):
        target = targets[label]
        scope = SCOPES[label[0]]

        def rank(results):
            return next((index for index, hit in enumerate(results, 1)
                         if any((item["work"], item["episode"]) == scope
                                and (item["start"], item["end"]) in target["exact"]
                                and compact(item["raw_text"]) == compact(target["expected"])
                                for item in hit["occurrences"])), None)

        results = search(query)
        scoped_rank = rank(search(query, scope)) if target["ocr"] == "correct" else None
        rows.append({
            "target": label, "query": query, "kind": kind, "ocr": target["ocr"],
            "rank": rank(results), "scoped_rank": scoped_rank, "top10": [hit["text"] for hit in results],
        })
        if number % 20 == 0:
            print(f"Known-line queries measured: {number}/80", flush=True)
    write(output, "known-query-results.json", rows)
    explorations = [{"id": index, "query": query, "rule": rule, "results": [
        {"rank": rank, "text": hit["occurrences"][0]["raw_text"],
         "work": hit["occurrences"][0]["work"], "episode": hit["occurrences"][0]["episode"],
         "time": hit["occurrences"][0]["start"]}
        for rank, hit in enumerate(search(query), 1)
    ]} for index, (query, rule) in enumerate(questions["explore"], 1)]
    write(output, "exploratory-candidates.json", explorations)

    def score_sets(rs):
        return {
            "accurate": summarize([r for r in rs if r["kind"] == "accurate"]),
            "fuzzy": summarize([r for r in rs if r["kind"] != "accurate"]),
            **{kind: summarize([r for r in rs if r["kind"] == kind])
               for kind in ("typo", "paraphrase", "intent")},
        }

    summary = {
        "corpus": stored,
        "ocr_full_sample": dict(Counter(t["ocr"] for t in targets.values())),
        "ocr_by_episode": {x: dict(Counter(t["ocr"] for key, t in targets.items() if key.startswith(x)))
                           for x in SCOPES},
        "unfiltered": score_sets(rows),
        "episode_filtered": score_sets([dict(row, rank=row["scoped_rank"]) for row in rows]),
        "by_episode": {x: score_sets([row for row in rows if row["target"].startswith(x)]) for x in SCOPES},
        "evaluation_index_sha256": index_sha256,
        "evaluation_index_unchanged": hashlib.sha256(database.read_bytes()).hexdigest() == index_sha256,
    }
    assert summary["evaluation_index_unchanged"]
    write(output, "summary.json", summary)
    print(json.dumps({k: summary[k] for k in ("ocr_full_sample", "unfiltered", "episode_filtered")},
                     ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    main()
