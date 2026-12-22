from contextlib import ExitStack, nullcontext
import hashlib
import json
import logging
from os.path import relpath
from pathlib import Path
from tempfile import TemporaryDirectory

from .index_backup import backup_index
from .subtitle_regions import require_region_index
from .vector_index import indexed_media, insert_occurrences, normalize_text, open_index, refresh_embeddings


LOGGER = logging.getLogger(__name__)


class BuildCancelled(Exception):
    pass


def media_path(paths, video):
    video = Path(video)
    if video.is_absolute() and video.anchor.casefold() != paths.program_dir.anchor.casefold():
        return str(video)
    return relpath(video, paths.program_dir)


def find_duplicates(paths, database, video):
    if not database.is_file():
        return []
    with open_index(database, readonly=True) as db:
        rows = db.execute(
            "SELECT w.name AS work, m.episode, m.path FROM media_files m JOIN works w ON w.id=m.work_id "
            "ORDER BY w.name, m.episode, m.id"
        ).fetchall()
    size = video.stat().st_size
    fingerprint = None
    matches = []
    for row in rows:
        existing = paths.program_dir / row["path"]
        try:
            existing = existing.resolve()
            if existing.stat().st_size != size:
                continue
            with existing.open("rb") as source:
                previous = hashlib.file_digest(source, "sha256").digest()
        except OSError as error:
            LOGGER.info("无法读取已入库视频，跳过指纹比对 %s：%s", existing, error)
            continue
        if fingerprint is None:
            if existing == video:
                fingerprint = previous
            else:
                with video.open("rb") as source:
                    fingerprint = hashlib.file_digest(source, "sha256").digest()
        if previous == fingerprint:
            matches.append(dict(row))
    return matches


def store_episode(database, item, occurrences, encoder, cancelled, publishing, *, confirm_ass_upgrade=True):
    ass = item.get("ass")
    records = list(dict.fromkeys(
        (line["start"], line["end"], line["text"]) for line in occurrences if normalize_text(line["text"])
    ))
    corrections = {}
    if not records:
        hint = "请检查选中的 ASS 来源。" if ass else "请调整字幕框并重新体检。"
        raise ValueError(f"整集没有可入库的台词。{hint}")
    # 首次建库在同目录暂存，取消或失败时不会留下空索引。
    staging = nullcontext(None) if database.is_file() else TemporaryDirectory(prefix="index-", dir=database.parent)
    with staging as directory, ExitStack() as stack:
        target = database if directory is None else Path(directory) / database.name
        db = stack.enter_context(open_index(
            target, create=True, upgrade_for_ass=ass is not None, confirm_ass_upgrade=confirm_ass_upgrade,
        ))
        require_region_index(db)
        cancelled()
        if item.get("id") is None:
            media_id = indexed_media(db, item["work"], item["episode"], item["path"])
            if db.execute("SELECT 1 FROM line_occurrences WHERE media_id=?", (media_id,)).fetchone():
                hint = "请检查作品、集数和视频。" if ass else "请从字幕框窗口重新建库本集。"
                raise ValueError(f"此作品、集数和视频路径已入库。{hint}")
        else:
            media_id = item["id"]
            row = db.execute("SELECT path, subtitle_region FROM media_files WHERE id=?", (media_id,)).fetchone()
            if row is None or row["path"] != item["path"] or row["subtitle_region"] != item["saved_region"]:
                raise ValueError("视频记录或字幕框已变化。请重新打开字幕框再重建。")
            corrections = {
                (row["start"], row["end"], row["raw_text"]): row["search_text"]
                for row in db.execute(
                    "SELECT start, end, raw_text, search_text FROM line_occurrences "
                    "WHERE media_id=? AND source_type='hard_subtitle' AND raw_text<>search_text",
                    (media_id,),
                )
            }
            if corrections:
                if corrections.keys() - set(records):
                    raise ValueError(
                        "重新识别后，部分已修正的台词无法匹配原时间和文字。本次重建已停止，原索引和修正已保留。"
                    )
                backup = backup_index(database)
                LOGGER.info("已备份有人工修正的索引：%s", backup)
            db.execute("DELETE FROM line_occurrences WHERE media_id=? AND source_type='hard_subtitle'", (media_id,))
            # 只清理没有任何出现记录的旧分组。
            db.execute("DELETE FROM embeddings WHERE NOT EXISTS "
                       "(SELECT 1 FROM line_occurrences WHERE group_key=embeddings.group_key)")
            db.execute("DELETE FROM text_groups WHERE NOT EXISTS "
                       "(SELECT 1 FROM line_occurrences WHERE group_key=text_groups.group_key)")
        if ass is not None:
            db.execute("INSERT INTO ass_sources(media_id, track, external_path) VALUES (?, ?, ?)",
                       (media_id, ass["track"], ass["path"]))
            insert_occurrences(db, media_id, records, source_type="soft_subtitle")
        else:
            insert_occurrences(db, media_id, records, corrections=corrections)
            edges = json.dumps(list(map(float, item["region"])), separators=(",", ":"))
            db.execute("UPDATE media_files SET video_width=?, video_height=?, subtitle_region=? WHERE id=?",
                       (*item["size"], edges, media_id))
        refresh_embeddings(db, encoder)
        with publishing():
            stack.close()
            if directory is not None:
                target.rename(database)
    return len(records)
