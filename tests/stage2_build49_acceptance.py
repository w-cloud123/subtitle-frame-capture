import argparse
import json
from pathlib import Path

from app.core.e5_encoder import load_e5_encoder
from app.core.paths import get_paths
from app.core.vector_index import (
    import_annotations,
    normalize_text,
    open_index,
    read_groups,
    search_fused,
    search_fuzzy,
    search_index,
    search_keywords,
)


BUILD_WORK = "假面骑士Build"
BUILD_EPISODE = "49"
BUILD_VIDEO = "假面骑士Build 第49集（最终话） 1280x720.mp4"
ZZZ_WORK = "假面骑士ZZZ"
ZZZ_EPISODE = "01"
ZZZ_VIDEO = "假面骑士ZZZ-第01集.mp4"


def build_index(output, build_ocr, zzz_ocr):
    output.mkdir()
    encoder = load_e5_encoder()
    database = output / "cross-work.sqlite3"
    summary = []
    for work, episode, video, source in (
        (ZZZ_WORK, ZZZ_EPISODE, ZZZ_VIDEO, zzz_ocr),
        (BUILD_WORK, BUILD_EPISODE, BUILD_VIDEO, build_ocr),
    ):
        candidates = json.loads(source.read_text(encoding="utf-8-sig"))["occurrences"]
        lines = []
        for item in candidates:
            if normalize_text(item["text"]):
                text = " ".join(item["text"].splitlines())
                lines.append(f"ocr\t{item['start']}\t{item['end']}\t{text}\n")
        annotations = output / f"ocr-{episode}.tsv"
        annotations.write_text("".join(lines), encoding="utf-8")
        result = import_annotations(database, annotations, work, episode, video, encoder)
        summary.append({"episode": episode, "ocr_candidates": len(candidates), **result})
    return summary


def comparable(text):
    return normalize_text(text).replace(" ", "")


def check_index(output, target, time, queries):
    database = output / "cross-work.sqlite3"
    with open_index(database) as index:
        works = set(row[0] for row in index.execute("SELECT name FROM works"))
        groups = len(read_groups(index, None, None))
    if works != {BUILD_WORK, ZZZ_WORK}:
        raise ValueError(f"验收索引 {database} 缺少预期作品")

    def matching_occurrence(item):
        return (item["work"] == BUILD_WORK and item["episode"] == BUILD_EPISODE
                and item["start"] - 0.125 <= time <= item["end"] + 0.125)

    def rank(results):
        return next((number for number, line in enumerate(results, 1)
                     if comparable(line["text"]) == comparable(target)
                     and any(matching_occurrence(item) for item in line["occurrences"])), None)

    encoder = load_e5_encoder()
    comparisons = []
    for number, query in enumerate(queries, 1):
        semantic = search_index(database, query, encoder)
        groups_build = search_index(database, query, encoder, work=BUILD_WORK, episode=BUILD_EPISODE)
        groups_zzz = search_index(database, query, encoder, work=ZZZ_WORK, episode=ZZZ_EPISODE)
        if not groups_build or not groups_zzz or any(
            (item["work"], item["episode"]) != (work, episode)
            for results, work, episode in ((groups_build, BUILD_WORK, BUILD_EPISODE),
                                            (groups_zzz, ZZZ_WORK, ZZZ_EPISODE))
            for line in results for item in line["occurrences"]
        ):
            raise ValueError("限制作品和集数的结果与查询范围不一致")
        ranks = {
            "semantic": rank(semantic),
            "keyword": rank(search_keywords(database, query)),
            "fuzzy": rank(search_fuzzy(database, query)),
            "rrf": rank(search_fused(database, query, encoder)),
            "rrf-fuzzy": rank(search_fused(database, query, encoder, include_fuzzy=True)),
            "scoped_semantic": rank(groups_build),
        }
        target_rank = ranks["semantic"]
        if target_rank is not None:
            occurrences = semantic[target_rank - 1]["occurrences"]
            selection = next(index for index, item in enumerate(occurrences, 1) if matching_occurrence(item))
            (output / f"query-{number}.json").write_text(
                json.dumps({"results": semantic}, ensure_ascii=False, indent=2), encoding="utf-8",
            )
        else:
            selection = None
        comparisons.append({"query": number, "ranks": ranks, "occurrence": selection})
    return {"works": len(works), "groups": groups, "queries": comparisons}


def main():
    parser = argparse.ArgumentParser(description="阶段二跨作品样例验收。")
    actions = parser.add_subparsers(dest="action", required=True)
    build = actions.add_parser("build")
    build.add_argument("output", type=Path)
    build.add_argument("build_ocr", type=Path)
    check = actions.add_parser("check")
    check.add_argument("output", type=Path)
    check.add_argument("target")
    check.add_argument("time", type=float)
    check.add_argument("queries", nargs="+")
    args = parser.parse_args()
    paths = get_paths()
    output = paths.program_dir / args.output
    if args.action == "build":
        result = build_index(output, paths.program_dir / args.build_ocr,
                             paths.data_dir / "validation" / "stage1-episode01-8threads.json")
    else:
        result = check_index(output, args.target, args.time, args.queries)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
