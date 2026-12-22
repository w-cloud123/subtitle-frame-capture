import argparse
from contextlib import contextmanager
from dataclasses import asdict
import hashlib
import json
import logging
import math
from pathlib import Path
import sqlite3
import unicodedata

import numpy as np

from .e5_encoder import DIMENSIONS, load_e5_encoder, model_fingerprint
from .fuzzy_search import fuzzy_matches
from .index_backup import backup_index
from .keyword_search import keyword_matches
from .paths import get_paths
from .search_fusion import fuse_rankings


LOGGER = logging.getLogger(__name__)
SCHEMA_VERSION = 3
NORMALIZATION_VERSION = 1
ASS_SOURCE_SCHEMA = """CREATE TABLE ass_sources (
    media_id INTEGER PRIMARY KEY REFERENCES media_files(id) ON DELETE CASCADE,
    track INTEGER CHECK(track >= 0), external_path TEXT,
    CHECK((track IS NULL) <> (external_path IS NULL))
)"""
SCHEMA = (
    """CREATE TABLE works (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE media_files (
        id INTEGER PRIMARY KEY, work_id INTEGER NOT NULL REFERENCES works(id),
        episode TEXT NOT NULL, path TEXT NOT NULL,
        video_width INTEGER, video_height INTEGER, subtitle_region TEXT,
        UNIQUE(work_id, episode, path)
    )""",
    """CREATE TABLE text_groups (
        group_key TEXT PRIMARY KEY, normalized_text TEXT NOT NULL,
        normalization_version INTEGER NOT NULL
    )""",
    """CREATE TABLE line_occurrences (
        id INTEGER PRIMARY KEY, media_id INTEGER NOT NULL REFERENCES media_files(id),
        source_type TEXT NOT NULL, start REAL NOT NULL, end REAL NOT NULL,
        raw_text TEXT NOT NULL, search_text TEXT NOT NULL,
        group_key TEXT NOT NULL REFERENCES text_groups(group_key),
        UNIQUE(media_id, source_type, start, end, raw_text)
    )""",
    "CREATE INDEX occurrences_group ON line_occurrences(group_key)",
    ASS_SOURCE_SCHEMA,
    """CREATE TABLE embeddings (
        group_key TEXT PRIMARY KEY REFERENCES text_groups(group_key),
        model_id TEXT NOT NULL, file_checksum TEXT NOT NULL, encoding_config TEXT NOT NULL,
        dimensions INTEGER NOT NULL, vector BLOB NOT NULL
    )""",
)


def normalize_text(text):
    text = unicodedata.normalize("NFKC", text)
    return " ".join("".join(
        char.lower() if "A" <= char <= "Z" else char
        for char in text if not unicodedata.category(char).startswith("P")
    ).split())


def read_annotations(path):
    occurrences = []
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        try:
            _, first, last, text = line.split("\t", 3)
            start, end = float(first), float(last)
            if not (math.isfinite(start) and math.isfinite(end) and 0 <= start <= end):
                raise ValueError("起止时间无效")
            if not normalize_text(text):
                raise ValueError("台词规范化后为空")
        except ValueError as error:
            raise ValueError(f"{path} 第 {number} 行：{error}") from error
        occurrences.append((start, end, text))
    if not occurrences:
        raise ValueError(f"{path} 没有台词记录")
    return occurrences


def model_identity(encoder):
    config = json.dumps(asdict(encoder.config), sort_keys=True, ensure_ascii=False)
    fingerprint = getattr(encoder, "fingerprint", None)
    if fingerprint is None:
        fingerprint = model_fingerprint(encoder.model_dir)
    elif not encoder.is_current():
        raise RuntimeError("模型文件已变化。请重新加载后重试。")
    return encoder.config.model, fingerprint, config


@contextmanager
def open_index(path, *, create=False, upgrade_for_ass=False, confirm_ass_upgrade=True, readonly=False):
    mode = "ro" if readonly else ("rwc" if create else "rw")
    try:
        db = sqlite3.connect(f"{path.resolve().as_uri()}?mode={mode}", uri=True)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN" if readonly else "BEGIN IMMEDIATE")
            with db:
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version == 0 and create and not db.execute(
                    "SELECT 1 FROM sqlite_schema WHERE type='table' LIMIT 1"
                ).fetchone():
                    for statement in SCHEMA:
                        db.execute(statement)
                    db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
                elif version in (1, 2) and upgrade_for_ass:
                    if not confirm_ass_upgrade:
                        raise ValueError("请先确认旧索引备份和 ASS 索引升级。")
                    backup = backup_index(path)
                    LOGGER.info("已备份升级前的索引 v%s：%s", version, backup)
                    if version == 1:
                        db.execute("ALTER TABLE media_files ADD COLUMN video_width INTEGER")
                        db.execute("ALTER TABLE media_files ADD COLUMN video_height INTEGER")
                        db.execute("ALTER TABLE media_files ADD COLUMN subtitle_region TEXT")
                    db.execute(ASS_SOURCE_SCHEMA)
                    db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
                elif version not in (1, 2, SCHEMA_VERSION):
                    raise ValueError(f"数据库版本 {version} 无法读取，请使用版本 {SCHEMA_VERSION} 的索引。")
                yield db
        finally:
            db.close()
    except (sqlite3.Error, ValueError) as error:
        raise RuntimeError(f"索引 {path}：{error}") from error


def refresh_embeddings(db, encoder, *, group_key=None):
    model_id, checksum, config = model_identity(encoder)
    stale = db.execute(
        """SELECT g.group_key, g.normalized_text FROM text_groups g
           LEFT JOIN embeddings e ON e.group_key=g.group_key
           WHERE (? IS NULL OR g.group_key=?)
                 AND (e.group_key IS NULL OR e.model_id<>? OR e.file_checksum<>?
                      OR e.encoding_config<>? OR e.dimensions<>?)
           ORDER BY g.group_key""",
        (group_key, group_key, model_id, checksum, config, DIMENSIONS),
    ).fetchall()
    if not stale:
        return 0
    LOGGER.info("计算 %s 个分组的向量", len(stale))
    vectors = encoder.encode([row["normalized_text"] for row in stale])
    db.executemany(
        "INSERT OR REPLACE INTO embeddings VALUES (?, ?, ?, ?, ?, ?)",
        [(row["group_key"], model_id, checksum, config, DIMENSIONS, vector.astype("<f4").tobytes())
         for row, vector in zip(stale, vectors, strict=True)],
    )
    return len(stale)


def indexed_media(db, work, episode, video):
    db.execute("INSERT INTO works(name) VALUES (?) ON CONFLICT DO NOTHING", (work,))
    work_id = db.execute("SELECT id FROM works WHERE name=?", (work,)).fetchone()[0]
    media = (work_id, episode, video)
    db.execute("INSERT INTO media_files(work_id, episode, path) VALUES (?, ?, ?) ON CONFLICT DO NOTHING", media)
    media_id = db.execute(
        "SELECT id FROM media_files WHERE work_id=? AND episode=? AND path=?", media,
    ).fetchone()[0]
    return media_id


def relink_indexed_media(database, occurrence, new_path):
    with open_index(database) as db:
        changed = db.execute(
            """UPDATE media_files SET path=?
               WHERE work_id=(SELECT id FROM works WHERE name=?) AND episode=? AND path=?
                 AND NOT EXISTS (SELECT 1 FROM media_files AS target
                                 WHERE target.work_id=media_files.work_id
                                   AND target.episode=media_files.episode AND target.path=?)""",
            (new_path, occurrence["work"], occurrence["episode"], occurrence["path"], new_path),
        ).rowcount
    if changed != 1:
        raise ValueError("视频记录已变化，或所选文件已关联到该集的另一条记录。请重新检索并检查文件。")


def ensure_text_group(db, normalized):
    group_key = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    db.execute(
        "INSERT INTO text_groups VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
        (group_key, normalized, NORMALIZATION_VERSION),
    )
    return group_key


def insert_occurrences(db, media_id, records, *, source_type="hard_subtitle", corrections=None):
    corrections = corrections or {}
    for start, end, raw in records:
        search_text = corrections.get((start, end, raw), raw)
        group_key = ensure_text_group(db, normalize_text(search_text))
        db.execute(
            """INSERT INTO line_occurrences(media_id, source_type, start, end, raw_text, search_text, group_key)
               VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING""",
            (media_id, source_type, start, end, raw, search_text, group_key),
        )


def correct_occurrence(database, occurrence, text, encoder):
    normalized = normalized_query(text)
    with open_index(database) as db:
        row = db.execute(
            """SELECT o.id, o.group_key
               FROM line_occurrences o JOIN media_files m ON m.id=o.media_id
               JOIN works w ON w.id=m.work_id
               WHERE w.name=:work AND m.episode=:episode AND m.path=:path
                 AND o.source_type=:source_type AND o.start=:start AND o.end=:end
                 AND o.raw_text=:raw_text AND o.search_text=:search_text""",
            occurrence,
        ).fetchone()
        if row is not None:
            if text == occurrence["search_text"]:
                return False
            old_group = row["group_key"]
            group = ensure_text_group(db, normalized)
            db.execute("UPDATE line_occurrences SET search_text=?, group_key=? WHERE id=?", (text, group, row["id"]))
            if group != old_group:
                if not db.execute("SELECT 1 FROM line_occurrences WHERE group_key=?", (old_group,)).fetchone():
                    db.execute("DELETE FROM embeddings WHERE group_key=?", (old_group,))
                    db.execute("DELETE FROM text_groups WHERE group_key=?", (old_group,))
                refresh_embeddings(db, encoder, group_key=group)
            return True
    raise ValueError("这次台词出现已变化。请重新找到该位置再修正。")


def import_annotations(path, annotations, work, episode, video, encoder):
    records = read_annotations(annotations)
    with open_index(path, create=True) as db:
        media_id = indexed_media(db, work, episode, video)
        insert_occurrences(db, media_id, records)
        rebuilt = refresh_embeddings(db, encoder)
        count = db.execute("SELECT COUNT(*) FROM line_occurrences WHERE media_id=?", (media_id,)).fetchone()[0]
        return {"occurrences": count, "vectors_computed": rebuilt}


def read_groups(db, work, episode, *, include_vectors=False):
    vector_column = ", e.vector" if include_vectors else ""
    vector_join = "JOIN embeddings e ON e.group_key=o.group_key" if include_vectors else ""
    has_ass = db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    ass_columns = ", a.track AS ass_track, a.external_path AS ass_path" if has_ass else ""
    ass_join = "LEFT JOIN ass_sources a ON a.media_id=m.id" if has_ass else ""
    rows = db.execute(
        f"""SELECT g.group_key, g.normalized_text, o.start, o.end, o.raw_text,
                   o.search_text, o.source_type, w.name AS work, m.episode, m.path{vector_column}{ass_columns}
            FROM line_occurrences o JOIN media_files m ON m.id=o.media_id
            JOIN works w ON w.id=m.work_id JOIN text_groups g ON g.group_key=o.group_key
            {vector_join} {ass_join}
            WHERE (? IS NULL OR w.name=?) AND (? IS NULL OR m.episode=?)
            ORDER BY m.id, o.start, o.id""", (work, work, episode, episode),
    )
    groups = {}
    for row in rows:
        group = groups.setdefault(row["group_key"], {"text": row["normalized_text"], "occurrences": []})
        if include_vectors:
            group["vector"] = row["vector"]
        occurrence = {
            key: row[key] for key in ("work", "episode", "path", "source_type", "start", "end", "raw_text", "search_text")
        }
        if occurrence["source_type"] == "soft_subtitle":
            occurrence.update(ass_track=row["ass_track"], ass_path=row["ass_path"])
        group["occurrences"].append(occurrence)
    return groups


def browse_indexed_episode(path, work, episode):
    with open_index(path, readonly=True) as db:
        groups = read_groups(db, work, episode)
    for group in groups.values():
        group["occurrences"].sort(key=lambda item: (item["start"], item["end"]))
    return sorted(groups.values(), key=lambda group: (
        group["occurrences"][0]["start"], group["occurrences"][0]["end"], group["text"],
    ))


def list_indexed_episodes(path):
    with open_index(path, readonly=True) as db:
        rows = db.execute(
            """SELECT DISTINCT w.name, m.episode FROM media_files m
               JOIN works w ON w.id=m.work_id
               WHERE EXISTS (SELECT 1 FROM line_occurrences o WHERE o.media_id=m.id)
               ORDER BY w.name, m.episode"""
        ).fetchall()
    works = {}
    for row in rows:
        works.setdefault(row["name"], []).append(row["episode"])
    for episodes in works.values():
        episodes.sort(key=lambda value: (0, int(value), value) if value.isdecimal() and len(value) < 64 else (1, value.casefold(), value))
    return [{"name": name, "episodes": episodes} for name, episodes in works.items()]


def normalized_query(query):
    normalized = normalize_text(query)
    if not normalized:
        raise ValueError("查询须包含可检索文字。")
    return normalized


def search_keywords(path, query, *, work=None, episode=None):
    normalized = normalized_query(query)
    with open_index(path) as db:
        groups = read_groups(db, work, episode)
        results = keyword_matches(db, groups, normalized)
    LOGGER.info("关键词查询返回 %s 个分组", len(results))
    return results


def search_index(path, query, encoder, *, work=None, episode=None):
    normalized = normalized_query(query)
    with open_index(path) as db:
        refresh_embeddings(db, encoder)
        groups = read_groups(db, work, episode, include_vectors=True)
        if not groups:
            return []
        query_vector = encoder.encode([normalized])[0]
        for group in groups.values():
            vector = np.frombuffer(group.pop("vector"), dtype="<f4")
            if vector.size != DIMENSIONS or not np.isfinite(vector).all():
                raise ValueError("已存向量损坏，请重建向量索引。")
            group["score"] = float(vector @ query_vector)
        return sorted(groups.values(), key=lambda item: (
            item["text"] != normalized, normalized not in item["text"], -item["score"], item["text"],
        ))[:10]


def search_fuzzy(path, query, *, work=None, episode=None):
    normalized = normalized_query(query)
    with open_index(path) as db:
        results = fuzzy_matches(read_groups(db, work, episode), normalized)
    LOGGER.info("容错字面查询返回 %s 个分组", len(results))
    return results


def search_fused(path, query, encoder, *, include_fuzzy=False, work=None, episode=None):
    query_key = normalized_query(query)
    scope = {"work": work, "episode": episode}
    rankings = [
        search_index(path, query, encoder, **scope),
        search_keywords(path, query, **scope),
    ]
    if include_fuzzy:
        rankings.append(search_fuzzy(path, query, **scope))
    return fuse_rankings(query_key, rankings)


def main(argv=None):
    parser = argparse.ArgumentParser(description="导入人工核查台词并执行本地检索。")
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build")
    build.add_argument("--annotations", type=Path, required=True)
    build.add_argument("--work", required=True)
    build.add_argument("--episode", required=True)
    build.add_argument("--video", type=Path, required=True)
    search = commands.add_parser("search")
    search.add_argument("query")
    search.add_argument("--work")
    search.add_argument("--episode")
    search.add_argument("--mode", choices=("semantic", "keyword", "fuzzy", "rrf", "rrf-fuzzy"),
                        default="semantic")
    args = parser.parse_args(argv)
    paths = get_paths()
    database = paths.data_dir / "subtitle-index.sqlite3"
    try:
        if args.command == "build":
            work, episode = args.work.strip(), args.episode.strip()
            if not work or not episode:
                raise ValueError("作品和集数不能为空。")
            video = paths.program_dir / args.video
            if not video.is_file():
                raise ValueError(f"找不到视频：{video}")
            paths.prepare_data_dir()
            result = import_annotations(database, paths.program_dir / args.annotations, work, episode,
                                        str(args.video), load_e5_encoder())
        else:
            if not database.is_file():
                raise ValueError(f"找不到索引 {database}，请先运行 build。")
            scope = {"work": args.work, "episode": args.episode}
            if args.mode == "keyword":
                result = {"results": search_keywords(database, args.query, **scope)}
            elif args.mode == "fuzzy":
                result = {"results": search_fuzzy(database, args.query, **scope)}
            elif args.mode in ("rrf", "rrf-fuzzy"):
                result = {"results": search_fused(database, args.query, load_e5_encoder(),
                                                 include_fuzzy=args.mode == "rrf-fuzzy", **scope)}
            else:
                result = {"results": search_index(database, args.query, load_e5_encoder(), **scope)}
    except (OSError, RuntimeError, ValueError) as error:
        LOGGER.error("%s", error)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    raise SystemExit(main())
