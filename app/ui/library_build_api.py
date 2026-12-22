from contextlib import contextmanager
from io import BytesIO
import json
import logging
from math import isfinite
from pathlib import Path
from threading import Event, Lock

import webview
from PIL import Image

from app.core.e5_encoder import load_e5_encoder
from app.core.library_build import BuildCancelled, find_duplicates, media_path, store_episode
from app.core.vector_index import open_index
from app.core.soft_subtitle import import_ass, subtitle_tracks
from app.core.subtitle_baseline import load_ocr, recognize, recognize_lines
from app.core.subtitle_regions import read_region_preview, region_pixels, subtitle_media
from .screenshot_preview import preview_data_url


LOGGER = logging.getLogger(__name__)


class LibraryBuildApi:
    def __init__(self, paths, database, *, get_encoder=None):
        self._paths = paths
        self._database = database
        self._lock = Lock()
        self._active = False
        self._cancel = Event()
        self._progress = {}
        self._encoder = None
        self._get_encoder = get_encoder or self._load_encoder

    def _load_encoder(self):
        if self._encoder is None:
            self._encoder = load_e5_encoder()
        return self._encoder

    def choose(self):
        return list(webview.windows[0].create_file_dialog(
            webview.FileDialog.OPEN, allow_multiple=True,
        ) or ())

    def choose_ass(self):
        paths = webview.windows[0].create_file_dialog(webview.FileDialog.OPEN, file_types=("ASS (*.ass)",))
        return paths[0] if paths else None

    def rebuild_info(self, media_id):
        try:
            item = self._indexed_item(media_id)
            with open_index(self._database, readonly=True) as db:
                corrections = db.execute(
                    "SELECT COUNT(*) FROM line_occurrences WHERE media_id=? "
                    "AND source_type='hard_subtitle' AND raw_text<>search_text", (media_id,),
                ).fetchone()[0]
            return {"corrections": corrections, "item": {key: item[key] for key in ("work", "episode", "path", "time")},
                    "region": json.loads(item["subtitle_region"]) if item["subtitle_region"] else None}
        except (OSError, RuntimeError, ValueError) as error:
            return self._failure(error, media_id)

    def _indexed_item(self, media_id):
        if type(media_id) is not int:
            raise ValueError("请重新选择要建库的视频。")
        items = subtitle_media(self._database, media_id)
        if not items:
            raise ValueError("视频记录已变化。请重新选择要建库的视频。")
        return items[0]

    def preview(self, path, seconds, check_duplicates):
        try:
            video = self._video(path)
            seconds = self._seconds(seconds)
            version = self._version(video)
            duplicates = find_duplicates(self._paths, self._database, video) if check_duplicates else []
            tracks, metadata = subtitle_tracks(self._paths.ffmpeg, video)
            try:
                duration = float(metadata["duration"])
            except (KeyError, TypeError, ValueError) as error:
                raise ValueError("无法读取视频时长。请检查视频是否完整。") from error
            if not isfinite(duration) or duration <= 0 or seconds >= duration:
                raise ValueError("预览时间超出视频范围。请试一个更早的时间。")
            with Image.open(BytesIO(read_region_preview(self._paths, video, seconds))) as frame:
                size = list(frame.size)
                image = preview_data_url(frame)
            self._verify_version(video, version)
            index_version = None
            if self._database.is_file():
                with open_index(self._database, readonly=True) as db:
                    index_version = db.execute("PRAGMA user_version").fetchone()[0]
            return {"image": image, "size": size, "duration": duration, "duplicates": duplicates,
                    "version": version, "tracks": tracks, "index_version": index_version}
        except (OSError, RuntimeError, ValueError) as error:
            return self._failure(error, path)

    def check(self, path, version, size, region, duration, seconds):
        try:
            video = self._video(path)
            self._verify_version(video, version)
            size = self._size(size)
            x, y, width, height = region_pixels(size, region)
            duration, seconds = self._seconds(duration), self._seconds(seconds)
            if duration <= 0 or seconds >= duration:
                raise ValueError("体检时间超出视频范围。请调整预览时间。")
            times = sorted({seconds, duration * 0.25, duration * 0.5, duration * 0.75})
            ocr = load_ocr()
            samples = []
            for moment in times:
                with Image.open(BytesIO(read_region_preview(self._paths, video, moment))) as frame:
                    if frame.size != size:
                        raise ValueError("画面尺寸已变化。请重新加载画面并框选。")
                    image = frame.crop((x, y, x + width, y + height))
                with BytesIO() as output:
                    image.save(output, format="PNG")
                    lines = recognize_lines(ocr, output.getvalue())
                samples.append({"time": moment, "image": preview_data_url(image), "lines": lines})
            self._verify_version(video, version)
            return {"samples": samples}
        except (OSError, RuntimeError, ValueError) as error:
            return self._failure(error, path)

    def run(self, path, version, size, region, work, episode, media_id, source=None, confirm_ass_upgrade=False):
        with self._lock:
            if self._active:
                return {"error": "已有视频正在建库。请等待当前任务完成。"}
            self._active = True
            self._cancel.clear()
            self._progress = {"stage": "正在检查视频", "done": 0, "total": 0, "can_cancel": True}
        try:
            video = self._video(path)
            self._verify_version(video, version)
            size = self._size(size)
            key = media_path(self._paths, video) if media_id is None else None
            item = {"work": self._label(work), "episode": self._label(episode), "path": key,
                    "size": size, "region": region}
            if source is not None:
                if media_id is not None:
                    raise ValueError("请选择新视频导入 ASS。")
                track, external = self._ass_source(source)
                item["ass"] = {"track": track, "path": media_path(self._paths, external) if external else None}
            if media_id is not None:
                saved = self._indexed_item(media_id)
                if self._video(saved["path"]) != video:
                    raise ValueError("视频记录已变化。请重新选择要建库的视频。")
                item.update(id=media_id, path=saved["path"], saved_region=saved["subtitle_region"])
            LOGGER.info("开始界面建库 %s，第 %s 集，%s", item["work"], item["episode"], video)
            def cancelled():
                if self._cancel.is_set():
                    raise BuildCancelled()

            @contextmanager
            def publishing():
                with self._lock:
                    cancelled()
                    yield
                    self._progress["can_cancel"] = False

            cancelled()
            if source is None:
                pixels = region_pixels(size, region)
                rows = recognize(video, pixels, 2, 0, None, paths=self._paths,
                                 progress=self._report, cancelled=cancelled)["occurrences"]
            else:
                self._report("正在读取 ASS 字幕", 0, 0)
                ass_version = self._version(external) if external else None
                rows, _ = import_ass(self._paths.ffmpeg, video, external, track, cancelled=cancelled)
                if external and self._version(external) != ass_version:
                    raise ValueError("外挂 ASS 在读取时发生变化。请重新选择字幕后再试。")
            self._verify_version(video, version)
            cancelled()
            self._report("正在生成并保存索引", 0, 0)
            encoder = self._get_encoder()
            count = store_episode(
                self._database, item, rows, encoder, cancelled, publishing,
                confirm_ass_upgrade=confirm_ass_upgrade is True,
            )
            LOGGER.info("界面建库完成 %s，第 %s 集，%s 条", item["work"], item["episode"], count)
            return {"count": count}
        except BuildCancelled:
            LOGGER.info("已取消建库 %s", path)
            return {"cancelled": True}
        except (OSError, RuntimeError, ValueError) as error:
            return self._failure(error, path)
        finally:
            with self._lock:
                self._active = False

    def _ass_source(self, source):
        if isinstance(source, dict):
            if source.keys() == {"track"} and type(source["track"]) is int and source["track"] >= 0:
                return source["track"], None
            if source.keys() == {"path"} and isinstance(source["path"], str) and source["path"]:
                path = (self._paths.program_dir / source["path"]).resolve()
                if path.suffix.lower() == ".ass" and path.is_file():
                    return None, path
        raise ValueError("请先选择有效的内嵌 ASS 轨道或外挂 ASS 文件。")

    def cancel(self):
        with self._lock:
            if self._active and self._progress["can_cancel"]:
                self._cancel.set()
                return True
            return False

    def status(self):
        with self._lock:
            return dict(self._progress) if self._active else {}

    def _report(self, stage, done, total):
        with self._lock:
            if not self._cancel.is_set():
                self._progress.update(stage=stage, done=done, total=total)

    def _video(self, path):
        if not isinstance(path, str) or not path:
            raise ValueError("请先选择要建库的视频。")
        video = (self._paths.program_dir / path).resolve()
        if not video.is_file():
            raise ValueError(f"找不到原视频：{video}。请重新选择文件。")
        return video

    @staticmethod
    def _label(value):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("请填写作品名称和集数。")
        return value.strip()

    @staticmethod
    def _size(size):
        if not isinstance(size, list) or len(size) != 2 or any(type(n) is not int or n <= 0 for n in size):
            raise ValueError("画面尺寸无效。请重新加载视频。")
        return tuple(size)

    @staticmethod
    def _seconds(value):
        if type(value) not in (int, float) or not 0 <= value < 2**31:
            raise ValueError("请填写有效的预览时间。")
        return value

    @staticmethod
    def _version(video):
        info = video.stat()
        return [str(info.st_size), str(info.st_mtime_ns)]

    def _verify_version(self, video, version):
        if self._version(video) != version:
            raise ValueError("视频在预览后发生了变化。请重新选择文件。")

    @staticmethod
    def _failure(error, path):
        LOGGER.error("界面建库失败 %s：%s", path, error)
        return {"error": str(error)}
