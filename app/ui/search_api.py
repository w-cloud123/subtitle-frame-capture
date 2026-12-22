from collections import OrderedDict
from hashlib import sha256
from io import BytesIO
import logging
from math import isfinite
from pathlib import Path
import sys
from threading import Lock, RLock
from uuid import uuid4

import webview
from PIL import Image

from app.core.e5_encoder import E5Encoder, load_e5_encoder
from app.core.library_build import media_path
from app.core.model_recovery import MANIFEST_NAME, ModelRecoveryError, missing_model_files, restore_missing_models
from app.core.screenshots import MissingVideoError, capture_occurrence, capture_selected_png, crop_export_png, manual_crop_png
from app.core.vector_index import (
    browse_indexed_episode, correct_occurrence, list_indexed_episodes, normalize_text, normalized_query,
    relink_indexed_media, search_index,
)
from .frame_export import choose_png, copy_png, save_png
from .frame_step import FrameStepper
from .library_build_api import LibraryBuildApi
from .screenshot_preview import ScreenshotPreview, preview_data_url
from .search_history import read_history, record_search
from .subtitle_region_api import SubtitleRegionApi


LOGGER = logging.getLogger(__name__)


class SearchApi:
    def __init__(self, paths):
        self._paths = paths
        self._database = paths.data_dir / "subtitle-index.sqlite3"
        self._history = paths.data_dir / "search-history.json"
        self._encoder = None
        self._search_lock = RLock()
        self._model_download_lock = Lock()
        self._encoder_lock = Lock()
        self._preview = ScreenshotPreview(paths)
        self._stepper = FrameStepper(paths, self._database)
        self._subtitle_regions = SubtitleRegionApi(paths, self._database)
        self._build = LibraryBuildApi(paths, self._database, get_encoder=self._get_encoder)
        self._frame_digests = OrderedDict()
        self._result_id = 0
        self._search_id = 0
        self._browse_id = None
        self._results = []
        self._browse_results = []
        self._pending_relink = None

    def _get_encoder(self):
        with self._encoder_lock:
            expired = isinstance(self._encoder, E5Encoder) and not self._encoder.is_current()
            if self._encoder is None or expired:
                self._encoder = load_e5_encoder()
            return self._encoder

    def model_status(self):
        manifest = (self._paths.program_dir / MANIFEST_NAME).is_file()
        portable = manifest or getattr(sys, "frozen", False)
        missing = missing_model_files(self._paths.program_dir) if portable else ()
        return {"missing": len(missing), "download_available": manifest}

    def download_models(self):
        if not self._model_download_lock.acquire(blocking=False):
            return {"error": "模型正在下载，请稍候。"}
        try:
            return {"restored": restore_missing_models(self._paths.program_dir)}
        except ModelRecoveryError as error:
            LOGGER.error("模型恢复失败：%s", error)
            return {"error": str(error)}
        finally:
            self._model_download_lock.release()

    def _missing_index(self):
        if self._database.is_file():
            return None
        LOGGER.warning("找不到台词索引 %s", self._database)
        return {"error": "尚未建立台词索引。请点击「导入视频」开始建库。"}

    def library(self):
        missing = self._missing_index()
        if missing:
            return {**missing, "empty": True}
        try:
            works = list_indexed_episodes(self._database)
        except (OSError, RuntimeError) as error:
            LOGGER.error("无法读取索引范围 %s：%s", self._database, error)
            return {"error": "无法读取台词索引。请检查数据目录和索引版本。"}
        return {"works": works}

    def browse_episode(self, work, episode):
        if any(not isinstance(value, str) or not value.strip() for value in (work, episode)):
            return {"error": "请先选择作品和集数。"}
        missing = self._missing_index()
        if missing:
            return missing
        with self._search_lock:
            try:
                results = browse_indexed_episode(self._database, work, episode)
            except (OSError, RuntimeError) as error:
                LOGGER.error("无法读取索引中的单集台词 %s（%s，第 %s 集）：%s", self._database, work, episode, error)
                return {"error": "无法读取该集台词。请检查数据目录和索引版本后再试。"}
            self._result_id += 1
            self._browse_id = self._result_id
            self._browse_results = results
            return {"results": results, "browse_id": self._browse_id}

    def subtitle_media(self):
        return self._subtitle_regions.media()

    def subtitle_frame(self, media_id, seconds):
        return self._subtitle_regions.frame(media_id, seconds)

    def save_subtitle_box(self, media_id, region):
        return self._subtitle_regions.save(media_id, region)

    def choose_build_videos(self):
        return self._build.choose()

    def choose_build_ass(self):
        return self._build.choose_ass()

    def build_info(self, media_id):
        return self._build.rebuild_info(media_id)

    def build_preview(self, path, seconds, check_duplicates):
        return self._build.preview(path, seconds, check_duplicates)

    def build_check(self, path, version, size, region, duration, seconds):
        return self._build.check(path, version, size, region, duration, seconds)

    def _invalidate_results(self):
        self._frame_digests.clear()
        self._search_id = None
        self._browse_id = None
        self._results = []
        self._browse_results = []
        self._pending_relink = None

    def build_episode(self, path, version, size, region, work, episode, media_id, source=None, confirm_ass_upgrade=False):
        result = self._build.run(
            path, version, size, region, work, episode, media_id, source, confirm_ass_upgrade,
        )
        if "count" in result:
            with self._search_lock:
                self._invalidate_results()
        return result

    def build_status(self):
        return self._build.status()

    def cancel_build(self):
        return self._build.cancel()

    def search_history(self):
        with self._search_lock:
            try:
                return {"entries": read_history(self._history)}
            except (OSError, ValueError) as error:
                LOGGER.error("无法读取搜索历史 %s：%s", self._history, error)
                return {"error": "无法读取搜索历史。可以清空历史后重试。"}

    def clear_search_history(self):
        with self._search_lock:
            try:
                self._history.unlink(missing_ok=True)
            except OSError as error:
                LOGGER.error("无法清空搜索历史 %s：%s", self._history, error)
                return {"error": "无法清空搜索历史。请检查便携数据目录权限后重试。"}
        return {"entries": []}

    def search(self, query, work, episode):
        if not isinstance(query, str) or any(
            value is not None and not isinstance(value, str) for value in (work, episode)
        ):
            return {"error": "查询或筛选值无效。请重新选择后再搜索。"}
        try:
            normalized_query(query)
        except ValueError:
            return {"error": "请输入记得的台词或你想表达的意思。"}
        missing = self._missing_index()
        if missing:
            return missing

        with self._search_lock:
            try:
                encoder = self._get_encoder()
            except (OSError, RuntimeError) as error:
                LOGGER.error("语义模型加载失败：%s", error)
                return {"error": "语义模型加载失败。请检查程序目录下的模型文件，再重试。"}
            try:
                results = search_index(self._database, query, encoder, work=work, episode=episode)
            except (OSError, RuntimeError, ValueError) as error:
                LOGGER.error("索引检索失败 %s：%s", self._database, error)
                return {"error": "检索未能完成。请检查索引版本、磁盘权限和模型文件，再重试。"}
            self._result_id += 1
            self._search_id = self._result_id
            self._results = results
            self._pending_relink = None
            response = {"results": results, "search_id": self._search_id}
            try:
                record_search(self._history, query.strip(), work, episode)
            except (OSError, ValueError) as error:
                LOGGER.error("无法保存搜索历史 %s：%s", self._history, error)
                response["history_error"] = "这次搜索未保存到历史。请检查便携数据目录或清空历史后重试。"
            return response

    def _occurrence(self, search_id, rank, number):
        if any(type(value) is not int for value in (search_id, rank, number)):
            raise ValueError("截图位置无效。请重新选择要预览的台词。")
        with self._search_lock:
            if search_id == self._browse_id:
                results = self._browse_results
            elif search_id == self._search_id:
                results = self._results
            else:
                raise ValueError("检索结果已变化。请从当前列表重新选择台词。")
            if not 1 <= rank <= len(results):
                raise ValueError("截图位置无效。请重新选择要预览的台词。")
            occurrences = results[rank - 1]["occurrences"]
            if not 1 <= number <= len(occurrences):
                raise ValueError("出现位置无效。请重新选择要预览的位置。")
            return occurrences[number - 1]

    def correct_subtitle(self, search_id, rank, number, text):
        if not isinstance(text, str) or not normalize_text(text):
            return {"error": "请输入修正后的台词文字。"}
        text = text.strip()
        with self._search_lock:
            try:
                occurrence = self._occurrence(search_id, rank, number)
                updated = correct_occurrence(self._database, occurrence, text, self._get_encoder())
            except ValueError as error:
                return {"error": str(error)}
            except (OSError, RuntimeError) as error:
                LOGGER.error("台词纠错失败 %s：%s", self._database, error)
                return {"error": "未能保存修正。请检查模型文件和索引写入权限后重试。"}
            if updated:
                self._invalidate_results()
            return {"updated": updated}

    @staticmethod
    def _offer_relink(error):
        LOGGER.error("找不到原视频 %s", error.video)
        return {"error": f"找不到原视频：{error.video}。请选择它的新位置。", "can_relink": True}

    @staticmethod
    def _video_version(video):
        file = video.stat()
        return file.st_dev, file.st_ino, file.st_size, file.st_mtime_ns

    def choose_relink_video(self, search_id, rank, number):
        try:
            with self._search_lock:
                occurrence = self._occurrence(search_id, rank, number)
                self._pending_relink = None
            original = self._paths.program_dir / occurrence["path"]
            if original.is_file():
                raise ValueError("原视频已可读取，请重新打开候选画面。")
            selected = webview.windows[0].create_file_dialog(webview.FileDialog.OPEN, allow_multiple=False)
            if not selected:
                return {"cancelled": True}
            video = Path(selected[0]).resolve()
            new_path = media_path(self._paths, video)
            version = self._video_version(video)
            with capture_occurrence(self._paths, dict(occurrence, path=new_path)) as frames:
                timestamp, frame = frames[0]
                with Image.open(frame) as source:
                    image = preview_data_url(source)
            if self._video_version(video) != version:
                raise ValueError("所选视频在预览时发生了变化。请重新选择文件。")
            with self._search_lock:
                if self._occurrence(search_id, rank, number) is not occurrence:
                    raise ValueError("视频记录已变化。请重新打开候选画面。")
                token = uuid4().hex
                self._pending_relink = token, occurrence, video, version, new_path
            return {"token": token, "image": image, "path": str(video), "time": timestamp}
        except ValueError as error:
            LOGGER.warning("重新定位预览失败：%s", error)
            return {"error": str(error)}
        except (OSError, RuntimeError) as error:
            LOGGER.error("读取重新定位的候选视频失败：%s", error)
            return {"error": "无法在原台词时间点读取画面。请选择可读取的原视频，并检查 FFmpeg。"}

    def confirm_relink_video(self, search_id, rank, number, token):
        try:
            with self._search_lock:
                occurrence = self._occurrence(search_id, rank, number)
                pending = self._pending_relink
                if pending is None or token != pending[0] or occurrence is not pending[1]:
                    raise ValueError("重新定位预览已失效。请重新选择视频。")
                _, _, video, version, new_path = pending
                self._pending_relink = None
                original = self._paths.program_dir / occurrence["path"]
                if original.is_file():
                    raise ValueError("原视频已可读取，请重新打开候选画面。")
                if self._video_version(video) != version:
                    raise ValueError("所选视频在预览后发生了变化。请重新选择文件。")
                relink_indexed_media(self._database, occurrence, new_path)
                fields = ("work", "episode", "path")
                old_media = tuple(occurrence[field] for field in fields)
                for result in self._results + self._browse_results:
                    items = result["occurrences"]
                    for index, item in enumerate(items):
                        if tuple(item[field] for field in fields) == old_media:
                            items[index] = dict(item, path=new_path)
            LOGGER.info("原视频已重新定位 %s → %s", original, video)
            return {"updated": True}
        except ValueError as error:
            LOGGER.warning("重新定位原视频失败：%s", error)
            return {"error": str(error)}
        except FileNotFoundError as error:
            LOGGER.warning("重新定位候选文件已移走：%s", error)
            return {"error": "所选视频已移走。请重新选择文件。"}
        except (OSError, RuntimeError) as error:
            LOGGER.error("更新原视频路径失败：%s", error)
            return {"error": "无法更新原视频路径。请检查视频和索引的访问权限后重试。"}

    def _remember_frames(self, selection, frames):
        with self._search_lock:
            for frame in frames:
                if "frame_sha256" in frame:
                    key = (*selection, round(frame["time"] * 1_000_000))
                    self._frame_digests[key] = frame["frame_sha256"]
                    self._frame_digests.move_to_end(key)
            while len(self._frame_digests) > 64:
                self._frame_digests.popitem(last=False)

    def _selected_png(self, selection, occurrence, time, crop, frame_sha256):
        key = (*selection, round(time * 1_000_000))
        with self._search_lock:
            if self._occurrence(*selection) is not occurrence:
                raise ValueError("台词位置已变化，请重新预览。")
            expected = frame_sha256 or self._frame_digests.get(key)
        if expected is None:
            return capture_selected_png(self._paths, occurrence, time, crop)
        original = capture_selected_png(self._paths, occurrence, time, False)
        if sha256(original).hexdigest() != expected:
            raise ValueError("原画面已变化。请重新预览，再复制或保存。")
        return crop_export_png(original) if crop else original

    def preview(self, search_id, rank, number, crop):
        if type(crop) is not bool:
            return {"error": "裁边选项无效。请重新选择后再预览。"}
        try:
            occurrence = self._occurrence(search_id, rank, number)
        except ValueError as error:
            return {"error": str(error)}
        try:
            candidates = self._preview.candidates(occurrence, crop)
        except MissingVideoError as error:
            return self._offer_relink(error)
        except ValueError as error:
            LOGGER.error("无法预览 %s：%s", occurrence["path"], error)
            return {"error": str(error)}
        except (OSError, RuntimeError) as error:
            LOGGER.error("无法预览 %s：%s", occurrence["path"], error)
            return {"error": "无法生成候选画面。请检查视频可读性、数据目录写入权限和 FFmpeg。"}
        self._remember_frames((search_id, rank, number), candidates)
        return {"candidates": candidates}

    def step_frame(self, search_id, rank, number, time, direction):
        if type(time) not in (int, float) or type(direction) is not int or direction not in (-1, 1):
            return {"error": "移帧位置或方向无效。请重新选择候选画面。"}
        try:
            if time < 0 or not isfinite(time * 1_000_000):
                raise ValueError("移帧时间无效。请重新选择候选画面。")
            occurrence = self._occurrence(search_id, rank, number)
        except (ValueError, OverflowError) as error:
            return {"error": str(error)}
        try:
            result = self._stepper.step(occurrence, time, direction)
            if "frame" in result:
                self._remember_frames((search_id, rank, number), [result["frame"]])
            return result
        except MissingVideoError as error:
            return self._offer_relink(error)
        except ValueError as error:
            LOGGER.error("移帧失败 %s，%s 秒：%s", occurrence["path"], time, error)
            return {"error": str(error)}
        except (OSError, RuntimeError) as error:
            LOGGER.error("移帧失败 %s，%s 秒：%s", occurrence["path"], time, error)
            return {"error": "无法读取相邻帧。请检查原视频、数据目录权限和 FFmpeg。"}

    def crop_source(self, search_id, rank, number, time, frame_sha256=None):
        if type(time) not in (int, float) or not 0 <= time < 2**53 / 1_000_000:
            return {"error": "帧时间无效。请重新选择候选画面。"}
        try:
            occurrence = self._occurrence(search_id, rank, number)
            payload = self._selected_png(
                (search_id, rank, number), occurrence, time, False, frame_sha256,
            )
            with Image.open(BytesIO(payload)) as source:
                size = source.size
                image = preview_data_url(source)
            return {"size": size, "image": image, "frame_sha256": sha256(payload).hexdigest()}
        except MissingVideoError as error:
            return self._offer_relink(error)
        except ValueError as error:
            return {"error": str(error)}
        except (OSError, RuntimeError) as error:
            LOGGER.error("无法读取裁剪原帧 %s，%s 秒：%s", occurrence["path"], time, error)
            return {"error": "无法读取裁剪画面。请检查原视频和 FFmpeg，再试一次。"}

    def export_frame(self, search_id, rank, number, time, crop, action, manual_crop=None, frame_sha256=None):
        if (action not in ("copy", "save") or type(crop) is not bool
                or type(time) not in (int, float) or not 0 <= time < 2**53 / 1_000_000):
            return {"error": "出图参数无效。请重新选择候选画面。"}
        try:
            occurrence = self._occurrence(search_id, rank, number)
            selection = (search_id, rank, number)
            if manual_crop is not None:
                original = self._selected_png(selection, occurrence, time, False, frame_sha256)
                payload = manual_crop_png(original, manual_crop)
            destination = choose_png(time) if action == "save" else None
            if action == "save" and destination is None:
                return {"cancelled": True}
            if manual_crop is None:
                payload = self._selected_png(selection, occurrence, time, crop, frame_sha256)
            elif destination is not None:
                # A native save dialog can remain open while the source is replaced.
                self._selected_png(selection, occurrence, time, False, sha256(original).hexdigest())
        except MissingVideoError as error:
            return self._offer_relink(error)
        except ValueError as error:
            LOGGER.warning("出图失败，%s 秒：%s", time, error)
            return {"error": str(error)}
        except (OSError, RuntimeError) as error:
            LOGGER.error("读取所选画面失败，%s 秒：%s", time, error)
            return {"error": "无法取得原图。请检查原视频、FFmpeg 和数据目录的可用空间与写入权限。"}
        if action == "save":
            try:
                save_png(destination, payload)
            except OSError as error:
                LOGGER.error("保存原图失败 %s：%s", destination, error)
                return {"error": "无法保存原图。请检查目标磁盘空间、文件占用及写入权限，或选择其他位置。"}
            return {"message": f"原图已保存到 {destination}"}
        try:
            copy_png(payload)
        except OSError as error:
            LOGGER.error("复制原图失败：%s", error)
            return {"error": "无法写入剪贴板。请关闭占用剪贴板的程序后重试，也可以保存原图。"}
        return {"message": "已复制图片，可以粘贴。"}
