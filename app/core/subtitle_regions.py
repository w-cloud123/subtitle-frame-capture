import json
import logging
from math import ceil, floor
from pathlib import Path
from tempfile import TemporaryDirectory

from .media_tools import run_media_tool
from .vector_index import open_index


LOGGER = logging.getLogger(__name__)


def require_region_index(db):
    if db.execute("PRAGMA user_version").fetchone()[0] < 2:
        raise ValueError("此索引可继续检索。要保存字幕框，请保留旧索引，再用新版程序重建索引。")


def subtitle_media(database, media_id=None):
    with open_index(database, readonly=True) as db:
        require_region_index(db)
        supports_ass = db.execute("PRAGMA user_version").fetchone()[0] >= 3
        hard_only = "AND NOT EXISTS (SELECT 1 FROM ass_sources a WHERE a.media_id=m.id)" if supports_ass else ""
        rows = db.execute(
            f"""SELECT m.id, w.name AS work, m.episode, m.path,
                      m.video_width, m.video_height, m.subtitle_region,
                      COALESCE((SELECT (o.start + o.end) / 2 FROM line_occurrences o
                                WHERE o.media_id=m.id ORDER BY o.start, o.id LIMIT 1), 0) AS time
               FROM media_files m JOIN works w ON w.id=m.work_id
               WHERE (? IS NULL OR m.id=?) {hard_only} ORDER BY w.name, m.episode, m.id""",
            (media_id, media_id),
        ).fetchall()
    return [dict(row) for row in rows]


def occurrence_subtitle_region(database, occurrence):
    with open_index(database, readonly=True) as db:
        if db.execute("PRAGMA user_version").fetchone()[0] < 2:
            return None
        row = db.execute(
            """SELECT m.video_width, m.video_height, m.subtitle_region FROM media_files m
               JOIN works w ON w.id=m.work_id
               WHERE w.name=? AND m.episode=? AND m.path=?""",
            (occurrence["work"], occurrence["episode"], occurrence["path"]),
        ).fetchone()
    if row is None or row["subtitle_region"] is None:
        return None
    return (row["video_width"], row["video_height"]), json.loads(row["subtitle_region"])


def region_pixels(size, region):
    if (not isinstance(region, (list, tuple)) or len(region) != 4
            or any(type(edge) not in (int, float) or not 0 <= edge <= 1 for edge in region)
            or not (region[0] < region[2] and region[1] < region[3])):
        raise ValueError("字幕框无效。请在预览画面内重新框选。")
    width, height = size
    if (region[2] - region[0]) * width < 1 or (region[3] - region[1]) * height < 1:
        raise ValueError("字幕框太小。请在预览画面内重新框选。")
    left, top = floor(region[0] * width), floor(region[1] * height)
    right, bottom = ceil(region[2] * width), ceil(region[3] * height)
    return left, top, right - left, bottom - top


def save_subtitle_region(database, media_id, expected_path, size, region):
    region_pixels(size, region)
    width, height = size
    edges = json.dumps(list(map(float, region)), separators=(",", ":"))
    with open_index(database) as db:
        require_region_index(db)
        previous = db.execute(
            "SELECT video_width, video_height, subtitle_region FROM media_files WHERE id=? AND path=?",
            (media_id, expected_path),
        ).fetchone()
        if previous is None:
            raise ValueError("视频记录已变化。请关闭字幕框窗口后重新选择。")
        db.execute(
            "UPDATE media_files SET video_width=?, video_height=?, subtitle_region=? WHERE id=?",
            (width, height, edges, media_id),
        )
    LOGGER.info("已保存字幕框，索引 %s，媒体 %s，画面 %sx%s", database, media_id, width, height)
    return tuple(previous) != (width, height, edges)


def read_region_preview(paths, video, seconds):
    paths.prepare_data_dir()
    paths.cache_dir.mkdir(exist_ok=True)
    LOGGER.info("读取字幕框预览 %s，%.3f 秒", video, seconds)
    with TemporaryDirectory(prefix="subtitle-region-", dir=paths.cache_dir) as directory:
        frame = Path(directory) / "preview.png"
        run_media_tool([
            str(paths.ffmpeg), "-v", "error", "-nostdin", "-ss", f"{seconds:.6f}",
            "-i", str(video), "-map", "0:v:0", "-frames:v", "1", str(frame),
        ])
        if not frame.is_file():
            raise ValueError(f"{seconds:.3f} 秒没有可预览的画面。请试一个更早的时间。")
        return frame.read_bytes()
