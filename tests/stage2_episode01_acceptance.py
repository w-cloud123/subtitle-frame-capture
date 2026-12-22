import argparse
from collections import defaultdict
import json
from pathlib import Path

from app.core.e5_encoder import load_e5_encoder
from app.core.paths import get_paths
from app.core.vector_index import (
    import_annotations,
    normalize_text,
    open_index,
    read_annotations,
    read_groups,
    search_fused,
    search_fuzzy,
    search_index,
    search_keywords,
)


WORK = "假面骑士ZZZ"
EPISODE = "01"
VIDEO = "假面骑士ZZZ-第01集.mp4"
REPEATED_LINE = "经历这么多生死危机"
TIME_TOLERANCE = 0.125


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def occurrence_times(item):
    return item["start"], item["end"]


def same_subtitle(first, second):
    return normalize_text(first).replace(" ", "") == normalize_text(second).replace(" ", "")


def build(output, items):
    output.mkdir()
    records = [
        (item["start"], item["end"], " ".join(item["text"].splitlines()))
        for item in items if normalize_text(item["text"])
    ]
    tsv = output / "ocr.tsv"
    tsv.write_text("".join(f"ocr\t{start}\t{end}\t{text}\n" for start, end, text in records), encoding="utf-8")
    result = import_annotations(output / "ocr.sqlite3", tsv, WORK, EPISODE, VIDEO, load_e5_encoder())
    return {"ocr_candidates": len(items), "empty_after_normalization": len(items) - len(records), **result}


def score(database, validation, items):
    annotations = read_annotations(validation / "stage1-episode01-annotations.tsv")
    exact_times = {}
    statuses = {}
    for number, (start, end, text) in enumerate(annotations, 1):
        nearby = [item for item in items if item["start"] <= end + TIME_TOLERANCE
                  and item["end"] >= start - TIME_TOLERANCE and normalize_text(item["text"])]
        exact_times[number] = {occurrence_times(item) for item in nearby if same_subtitle(item["text"], text)}
        statuses[number] = "correct" if exact_times[number] else ("wrong" if nearby else "missing")

    scope = {"work": WORK, "episode": EPISODE}
    encoder = load_e5_encoder()
    searches = {
        "semantic": lambda query: search_index(database, query, encoder, **scope),
        "keyword": lambda query: search_keywords(database, query, **scope),
        "fuzzy": lambda query: search_fuzzy(database, query, **scope),
        "rrf": lambda query: search_fused(database, query, encoder, **scope),
        "rrf-fuzzy": lambda query: search_fused(database, query, encoder, include_fuzzy=True, **scope),
    }
    rows = []
    for question in read_json(validation / "stage2-search-rankings.json")["queries"]:
        number = question["annotation"]
        expected = annotations[number - 1][2]
        if not same_subtitle(expected, question["expected"]):
            raise ValueError(f"原检索题的目标与第 {number} 条人工标注不一致")
        ranks = {}
        for mode, search in searches.items():
            results = search(question["query"])
            ranks[mode] = next((rank for rank, result in enumerate(results, 1)
                                if same_subtitle(result["text"], expected)
                                and any(occurrence_times(item) in exact_times[number]
                                        for item in result["occurrences"])), None)
        rows.append({"annotation": number, "kind": question["kind"], "ocr": statuses[number], "ranks": ranks})
    return statuses, rows


def check(output, validation, items):
    database = output / "ocr.sqlite3"
    expected_positions = defaultdict(list)
    for item in items:
        text = normalize_text(item["text"])
        if text:
            expected_positions[text].append(occurrence_times(item))
    with open_index(database) as db:
        stored = read_groups(db, WORK, EPISODE)
    positions = {group["text"]: [occurrence_times(item) for item in group["occurrences"]]
                 for group in stored.values()}
    if positions != expected_positions:
        raise ValueError(f"重新打开索引 {database} 后，台词或出现位置与实际 OCR 输出不一致")

    repeated = search_keywords(database, REPEATED_LINE, work=WORK, episode=EPISODE)[0]
    repeat_times = [occurrence_times(item) for item in repeated["occurrences"]]
    if repeated["text"] != REPEATED_LINE or len(repeat_times) != 2:
        raise ValueError("重复台词的文字或出现次数不符")
    selection = output / "repeated-line.json"
    selection.write_text(json.dumps({"results": [repeated]}, ensure_ascii=False, indent=2), encoding="utf-8")

    statuses, rows = score(database, validation, items)
    return {
        "groups": len(positions),
        "repeated_groups": sum(len(times) > 1 for times in positions.values()),
        "screenshot_selection": str(selection),
        "sample_annotations": statuses,
        "queries": rows,
    }


def main():
    parser = argparse.ArgumentParser(description="阶段二第 01 集串联验收。")
    parser.add_argument("action", choices=("build", "check"))
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    paths = get_paths()
    validation = paths.data_dir / "validation"
    output = paths.program_dir / args.output
    items = read_json(validation / "stage1-episode01-8threads.json")["occurrences"]
    result = build(output, items) if args.action == "build" else check(output, validation, items)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
