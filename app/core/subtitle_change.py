import cv2
import numpy as np


RECHECK_SECONDS = 3.0
BLOCK_WIDTH = 16
_NEIGHBORHOOD = np.ones((7, 7), dtype=np.uint8)


def subtitle_outline(gray):
    bright = gray >= 195
    # 只把低亮度、低局部对比度的画面判成空白。
    if gray.max() < 175:
        contrast = cv2.morphologyEx(gray, cv2.MORPH_GRADIENT, _NEIGHBORHOOD)
        if contrast.max() < 110:
            return "blank", None

    if bright.mean() > 0.15:
        return "uncertain", None
    # 查找有深色描边的亮字。轮廓稀疏或杂乱时交给 OCR。
    dark_edge = cv2.erode(gray, _NEIGHBORHOOD) < 110
    outline = (bright & dark_edge).astype(np.uint8)
    if not 0.003 <= outline.mean() <= 0.15:
        return "uncertain", None
    count, _, stats, _ = cv2.connectedComponentsWithStats(outline)
    if count <= 1 or np.count_nonzero(stats[1:, cv2.CC_STAT_AREA] < 8) > count / 2:
        return "uncertain", None

    # 面积采样后保留至少覆盖一半的笔画像素。
    height, width = gray.shape
    reduced = cv2.resize(outline * 255, (max(1, width // 2), max(1, height // 2)), interpolation=cv2.INTER_AREA)
    return "text", reduced >= 128


def blocks_match(previous, current):
    for left in range(0, current.shape[1], BLOCK_WIDTH):
        old = previous[:, left:left + BLOCK_WIDTH]
        new = current[:, left:left + BLOCK_WIDTH]
        shared_area = np.count_nonzero(old | new)
        changed = np.count_nonzero(old ^ new)
        if changed > max(1, shared_area * 0.08):
            return False
    return True


class SubtitleChangeDetector:
    def __init__(self):
        self.outline = None
        self.lines = []
        self.last_ocr = None

    def process(self, timestamp, gray, recognize_frame):
        state, current = subtitle_outline(gray)
        due = self.last_ocr is None or timestamp - self.last_ocr >= RECHECK_SECONDS
        if not due and state == "blank" and not self.lines:
            self.outline = None
            return [], "blank"
        if not due and state == "text" and self.outline is not None:
            if blocks_match(self.outline, current):
                return self.lines, "reuse"

        self.lines = recognize_frame()
        self.outline = current if self.lines else None
        self.last_ocr = timestamp
        if state == "uncertain":
            return self.lines, "uncertain"
        if due:
            return self.lines, "periodic"
        return self.lines, "changed"
