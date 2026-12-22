from io import BytesIO
import json
import logging
from math import isfinite
from threading import Lock

from PIL import Image

from app.core.subtitle_regions import read_region_preview, save_subtitle_region, subtitle_media
from .screenshot_preview import preview_data_url


LOGGER = logging.getLogger(__name__)


class SubtitleRegionApi:
    def __init__(self, paths, database):
        self._paths = paths
        self._database = database
        self._lock = Lock()
        self._previews = {}

    def media(self):
        if not self._database.is_file():
            return {"error": "尚未建立台词索引。请先为视频建库，再回来设置字幕框。"}
        try:
            files = subtitle_media(self._database)
        except (OSError, RuntimeError) as error:
            LOGGER.error("无法获取字幕框视频 %s：%s", self._database, error)
            return {"error": str(error)}
        return {"files": [{key: item[key] for key in ("id", "work", "episode", "path", "time")} for item in files]}

    def frame(self, media_id, seconds):
        if type(media_id) is not int or type(seconds) not in (int, float) or not 0 <= seconds:
            return {"error": "请选择视频，并输入有效的预览时间。"}
        try:
            if not isfinite(seconds):
                raise ValueError("预览时间无效。")
            files = subtitle_media(self._database, media_id)
            if not files:
                return {"error": "找不到对应的视频记录。请重新选择。"}
            item = files[0]
            video = self._paths.program_dir / item["path"]
            before = self._video_version(video)
            payload = read_region_preview(self._paths, video, seconds)
            with Image.open(BytesIO(payload)) as frame:
                size = frame.size
                preview = preview_data_url(frame)
            if before != self._video_version(video):
                raise ValueError("原视频已变化。请重新加载画面后再框选。")
            with self._lock:
                self._previews[media_id] = (video, item["path"], before, size)
            saved = item["subtitle_region"]
            size_changed = bool(saved) and size != (item["video_width"], item["video_height"])
            return {"image": preview, "size": size, "region": json.loads(saved) if saved and not size_changed else None,
                    "size_changed": size_changed}
        except (OSError, RuntimeError, ValueError, OverflowError) as error:
            LOGGER.error("读取字幕框预览失败，媒体 %s：%s", media_id, error)
            return {"error": str(error)}

    def save(self, media_id, region):
        if type(media_id) is not int:
            return {"error": "请选择要保存字幕框的视频。"}
        with self._lock:
            shown = self._previews.get(media_id)
        if shown is None:
            return {"error": "请先加载原视频画面，再框选字幕区。"}
        video, expected_path, version, size = shown
        try:
            if self._video_version(video) != version:
                raise ValueError("原视频已变化。请重新加载画面后再框选。")
            changed = save_subtitle_region(self._database, media_id, expected_path, size, region)
        except (OSError, RuntimeError, ValueError) as error:
            LOGGER.error("保存字幕框失败，媒体 %s：%s", media_id, error)
            return {"error": str(error)}
        return {"saved": True, "changed": changed}

    @staticmethod
    def _video_version(video):
        if not video.is_file():
            raise ValueError(f"找不到原视频：{video}。请把视频放回该位置后重试。")
        info = video.stat()
        return info.st_size, info.st_mtime_ns
