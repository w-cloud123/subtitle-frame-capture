from difflib import SequenceMatcher
from hashlib import sha256
from io import BytesIO
import logging
from threading import Lock

import cv2
from PIL import Image

from app.core.screenshots import black_border_crop, capture_adjacent
from app.core.subtitle_baseline import load_ocr, recognize_lines
from app.core.subtitle_regions import occurrence_subtitle_region
from app.core.vector_index import normalize_text
from .screenshot_preview import preview_data_url


LOGGER = logging.getLogger(__name__)


def review_text(expected, recognized):
    expected, recognized = normalize_text(expected), normalize_text(recognized)
    if recognized and recognized == expected:
        return "same"
    if recognized and SequenceMatcher(None, expected, recognized, autojunk=False).ratio() >= 0.8:
        return "uncertain"
    return "changed"


class FrameStepper:
    def __init__(self, paths, database):
        self._paths = paths
        self._database = database
        self._ocr_lock = Lock()
        self._ocr = None

    def step(self, occurrence, time, direction):
        adjacent = capture_adjacent(self._paths, occurrence, time, direction)
        if adjacent is None:
            return {"boundary": "已到视频开头。" if direction < 0 else "已到视频末尾。"}
        timestamp, payload = adjacent
        with Image.open(BytesIO(payload)) as source:
            try:
                if occurrence.get("source_type") == "soft_subtitle":
                    review = "ass_visible" if occurrence["start"] <= timestamp < occurrence["end"] else "ass_outside"
                else:
                    review = self._review(occurrence, source)
            except (OSError, RuntimeError, ValueError, cv2.error) as error:
                LOGGER.error("字幕复核失败 %s，%.6f 秒：%s", occurrence["path"], timestamp, error)
                review = "error"
            bounds = black_border_crop(source)
            cropped = preview_data_url(source.crop(bounds)) if bounds != (0, 0, *source.size) else None
            size = source.size
            full = preview_data_url(source)
        return {"frame": {
            "time": timestamp, "full": full, "cropped": cropped, "size": size,
            "cropped_size": (bounds[2] - bounds[0], bounds[3] - bounds[1]),
            "frame_sha256": sha256(payload).hexdigest(),
        }, "review": review}

    def _review(self, occurrence, source):
        stored = occurrence_subtitle_region(self._database, occurrence)
        if stored is None:
            LOGGER.info("字幕复核缺少字幕框，媒体 %s", occurrence["path"])
            return "missing_region"
        size, edges = stored
        if size != source.size:
            LOGGER.warning("字幕框尺寸与当前画面不符，媒体 %s，%s 与 %s", occurrence["path"], size, source.size)
            return "changed_size"
        width, height = size
        box = tuple(round(edge * scale) for edge, scale in zip(edges, (width, height, width, height), strict=True))
        with BytesIO() as encoded:
            source.crop(box).save(encoded, format="PNG")
            with self._ocr_lock:
                if self._ocr is None:
                    self._ocr = load_ocr()
                lines = recognize_lines(self._ocr, encoded.getvalue())
        return review_text(occurrence["raw_text"], " ".join(line["text"] for line in lines))
