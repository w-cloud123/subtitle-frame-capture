import argparse
from collections import Counter
from functools import partial
import json
import logging
from math import isfinite
from os import cpu_count, getenv
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from time import perf_counter
from weakref import WeakMethod

import cv2
import numpy as np
from onnxruntime import InferenceSession
from rapidocr_onnxruntime import RapidOCR
from rapidocr_onnxruntime.ch_ppocr_det.utils import DetPreProcess

from .media_tools import run_media_tool
from .paths import get_paths
from .subtitle_boundaries import refine_subtitle_boundaries
from .subtitle_change import SubtitleChangeDetector
from .subtitle_merge import merge_subtitle_samples


LOGGER = logging.getLogger(__name__)
BOUNDARY_FPS = 8
OCR_THREADS = 8
BILINGUAL_RETRY_MARGIN = 8
MAX_SELECTIVE_RETRY_FRAMES = 128


def sample_frames(ffmpeg, video, target, region, fps, start, duration, *,
                  cancelled=None, bottom_margin=0, selected_pts=None):
    x, y, width, height = region
    metadata = run_media_tool([
        str(ffmpeg.with_name("ffprobe.exe")), "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height", "-of", "json", str(video),
    ])
    streams = json.loads(metadata).get("streams", [])
    if not streams:
        raise ValueError(f"文件没有视频流：{video}")
    source = streams[0]
    if x + width > source["width"] or y + height > source["height"]:
        raise ValueError(f"字幕框 {region} 超出 {source['width']}×{source['height']} 的视频画面：{video}")

    if bottom_margin:
        available = min(bottom_margin, source["height"] - y - height)
        if available <= 0:
            return []
        height += available

    command = [str(ffmpeg), "-hide_banner", "-loglevel", "error", "-nostdin", "-copyts", "-start_at_zero"]
    if start:
        command += ["-ss", str(start)]
    if duration is not None:
        command += ["-t", str(duration)]
    if selected_pts is None:
        # 每个采样时间格取第一帧，文件名保留原帧时间戳（微秒）。
        selection = f"isnan(prev_selected_t)+gt(floor(t*{fps}),floor(prev_selected_t*{fps}))"
    else:
        selection = "+".join(f"eq(round(t*1000000),{pts})" for pts in selected_pts)
    command += [
        "-i", str(video), "-map", "0:v:0", "-vf", f"select='{selection}',crop={width}:{height}:{x}:{y}:exact=1",
        "-fps_mode", "passthrough", "-enc_time_base", "1:1000000", "-frame_pts", "1",
    ]
    if selected_pts is not None:
        command += ["-frames:v", str(len(selected_pts))]
    command.append(str(target / "%d.png"))
    run_media_tool(command, cancelled)
    frames = sorted(target.glob("*.png"), key=lambda frame: int(frame.stem))
    if not frames:
        raise ValueError(f"未采到视频帧：{video}，起点 {start} 秒，时长 {duration}。请检查时间范围。")
    return frames


def reading_rows(detections):
    lines = []
    for box, text, confidence in detections:
        left = min(point[0] for point in box)
        top = min(point[1] for point in box)
        bottom = max(point[1] for point in box)
        lines.append(((top + bottom) / 2, left, bottom - top, text, float(confidence)))
    rows = []
    for line in sorted(lines):
        if rows and abs(line[0] - rows[-1][0][0]) <= min(line[2], rows[-1][0][2]) / 2:
            rows[-1].append(line)
        else:
            rows.append([line])
    return [sorted(row, key=lambda line: line[1]) for row in rows]


def rows_to_lines(rows):
    return [{"text": line[3], "confidence": line[4]} for row in rows for line in row]


def reading_order(detections):
    return rows_to_lines(reading_rows(detections))


def recognize_lines(ocr, image):
    results, _ = ocr(image)
    return reading_order(results or [])


def queue_bilingual_bottom(ocr, image, height, pts, pending):
    results, _ = ocr(image)
    rows = reading_rows(results or [])
    original = rows_to_lines(rows)
    if len(rows) == 2 and max(line[0] + line[2] / 2 for line in rows[1]) >= height - 1:
        upper = tuple(line[3] for line in rows[0])
        letters = [char for text in upper for char in text if char.isalpha()]
        if len(letters) >= 2 and all(char.isascii() for char in letters):
            pending[pts] = original, upper
    return original


def bilingual_retry_frames(ffmpeg, video, directory, region, fps, start, duration, timestamps, cancelled):
    # 限制过滤表达式长度。密集补帧和异常时间戳沿用全量抽帧。
    if 0 < len(timestamps) <= MAX_SELECTIVE_RETRY_FRAMES and timestamps[0] >= 0:
        selected = directory / "selected"
        try:
            selected.mkdir()
            frames = sample_frames(ffmpeg, video, selected, region, fps, start, duration,
                                   cancelled=cancelled, bottom_margin=BILINGUAL_RETRY_MARGIN,
                                   selected_pts=timestamps)
            if not frames or tuple(int(frame.stem) for frame in frames) == timestamps:
                return "selected", frames
            LOGGER.warning("双语补帧时间戳未全部匹配，改用全量抽帧")
        except (OSError, RuntimeError, ValueError) as error:
            if cancelled is not None:
                cancelled()
            LOGGER.warning("双语按需补抽帧失败，改用全量抽帧 %s", error)
    full = directory / "full"
    try:
        full.mkdir()
        frames = sample_frames(ffmpeg, video, full, region, fps, start, duration,
                               cancelled=cancelled, bottom_margin=BILINGUAL_RETRY_MARGIN)
    except (OSError, RuntimeError, ValueError) as error:
        if cancelled is not None:
            cancelled()
        LOGGER.warning("双语补抽帧失败，继续使用原字幕框 %s", error)
        return "unavailable", []
    return "full", frames


def apply_bilingual_bottom(ocr, load_frames, pending, progress, cancelled):
    if progress is not None:
        progress("正在补识别双语字幕", 0, len(pending))
    started = perf_counter()
    mode, frames = load_frames(tuple(sorted(pending)))
    extract_seconds = perf_counter() - started
    by_pts = {int(frame.stem): frame for frame in frames}
    attempts = accepted = 0
    for index, (pts, (original, upper)) in enumerate(pending.items(), 1):
        if cancelled is not None:
            cancelled()
        frame = by_pts.get(pts)
        if frame is not None:
            try:
                image = frame.read_bytes()
            except OSError as error:
                LOGGER.warning("双语触底补帧无法读取，继续使用原字幕框 %s", error)
            else:
                attempts += 1
                results, _ = ocr(image)
                rows = reading_rows(results or [])
                if (len(rows) == 2 and tuple(line[3] for line in rows[0]) == upper
                        and any(re.search(r"[\u3400-\u9fff]", line[3]) for line in rows[1])):
                    accepted += 1
                    proposed = rows_to_lines(rows)
                    if [line["text"] for line in proposed] != [line["text"] for line in original]:
                        # 一次识别及其后续轮廓复用共享此列表，其他识别帧保持独立。
                        original[:] = proposed
        if progress is not None:
            progress("正在补识别双语字幕", index, len(pending))
    LOGGER.info("双语触底补识别模式 %s，额外抽帧 %s 帧 %.2f 秒，尝试 %s 帧，采纳 %s 帧",
                mode, len(frames), extract_seconds, attempts, accepted)


def detector_preprocess_with_lookup(get_preprocess):
    tables = {}

    def make_preprocess(max_side):
        preprocess = get_preprocess(max_side)
        if (type(preprocess) is not DetPreProcess or preprocess.limit_type != "min"
                or preprocess.limit_side_len != 736):
            return preprocess
        key = (preprocess.scale, tuple(preprocess.mean), tuple(preprocess.std))
        if key not in tables:
            # 直接使用原算子生成查表，保留相同的浮点舍入。
            levels = np.repeat(np.arange(256, dtype=np.uint8)[:, None, None], 3, axis=2)
            normalized = preprocess.normalize(levels).astype(np.float32).reshape(256, 3)
            tables[key] = normalized[:, 0].copy() if np.all(normalized == normalized[:, :1]) else None
        table = tables[key]
        if table is None:
            return preprocess

        def apply(image):
            if (not isinstance(image, np.ndarray) or image.dtype != np.uint8
                    or image.ndim != 3 or image.shape[2] != 3):
                return preprocess(image)
            resized = preprocess.resize(image)
            if resized is None:
                return None
            mapped = cv2.LUT(resized, table)
            return np.ascontiguousarray(mapped.transpose(2, 0, 1)[None])

        return apply

    return make_preprocess


def install_detector_lookup(detector):
    try:
        original = WeakMethod(detector.get_preprocess)
    except (AttributeError, TypeError):
        return False

    def original_preprocess(max_side):
        method = original()
        if method is None:
            raise RuntimeError("文字检测会话已释放")
        return method(max_side)

    # 不持有绑定方法的强引用，确保检测内存池可在写入向量前回收。
    detector.get_preprocess = detector_preprocess_with_lookup(original_preprocess)
    return True


def load_ocr():
    threads = min(OCR_THREADS, cpu_count() or 1)
    LOGGER.info("RapidOCR CPU 推理线程数：%s", threads)
    try:
        ocr = RapidOCR(intra_op_num_threads=threads)
        detector = ocr.text_det.infer
        session = detector.session
        options = session.get_session_options()
        options.enable_cpu_mem_arena = True
        # RapidOCR 1.4.4 创建会话时固定关闭内存池。
        detector.session = InferenceSession(
            session._model_path,
            sess_options=options,
            providers=[("CPUExecutionProvider", {"arena_extend_strategy": "kSameAsRequested"})],
        )
    except Exception as error:
        raise RuntimeError(f"无法加载 RapidOCR 内置模型（检测 CPU 内存池开启）：{error}") from error
    LOGGER.info("RapidOCR 文字检测 CPU 内存池已开启")
    if getenv("SUBTITLETOOL_OCR_DETECTOR_LUT") == "1" and install_detector_lookup(ocr.text_det):
        LOGGER.info("已启用文字检测预处理查表试验")
    return ocr


def refine_occurrences(ffmpeg, video, directory, region, ocr, occurrences, samples):
    started = perf_counter()
    calls = 0
    windows = {}
    recognized = {}

    def read_text(frame, timestamp):
        nonlocal calls
        if timestamp not in recognized:
            try:
                lines = recognize_lines(ocr, frame.read_bytes())
            except (OSError, RuntimeError, ValueError, cv2.error) as error:
                raise RuntimeError(f"边界 OCR 失败：{video}，{timestamp:.6f} 秒，字幕框 {region}：{error}") from error
            calls += 1
            recognized[timestamp] = "\n".join(line["text"] for line in lines)
        return recognized[timestamp]

    def read_window(left, right):
        key = left, right
        if key not in windows:
            target = directory / f"boundary-{len(windows)}"
            target.mkdir()
            frames = sample_frames(ffmpeg, video, target, region, BOUNDARY_FPS, left, round(right - left, 6))
            candidates = []
            for frame in frames:
                timestamp = int(frame.stem) / 1_000_000
                if left < timestamp < right:
                    candidates.append((timestamp, partial(read_text, frame, timestamp)))
            windows[key] = candidates
        return windows[key]

    refined = refine_subtitle_boundaries(occurrences, samples, read_window)
    return refined, calls, perf_counter() - started


def refine_selected_occurrence(video, region, results_file, number):
    try:
        samples = json.loads(results_file.read_text(encoding="utf-8-sig"))["samples"]
        if not isinstance(samples, list):
            raise ValueError("samples 须为数组")
        previous_time = -1
        for sample in samples:
            time = sample["time"]
            lines = sample["lines"]
            if type(time) not in (int, float) or not isfinite(time) or time < 0 or time <= previous_time:
                raise ValueError("采样时间须为严格递增的非负数")
            if not isinstance(lines, list) or any(not isinstance(line["text"], str) for line in lines):
                raise ValueError("采样文字行格式无效")
            previous_time = time
    except (OSError, ValueError, TypeError, KeyError, OverflowError) as error:
        raise ValueError(f"无法读取抽帧结果 {results_file}：{error}") from error

    # 旧结果的记录可能已经补帧，从初始采样重新定位首末点。
    occurrences = merge_subtitle_samples(samples)
    if not 1 <= number <= len(occurrences):
        raise ValueError(f"台词序号 {number} 超出范围，{results_file} 共有 {len(occurrences)} 条记录。")

    paths = get_paths()
    paths.prepare_data_dir()
    paths.cache_dir.mkdir(exist_ok=True)
    started = perf_counter()
    LOGGER.info("开始细化第 %s 条台词的边界", number)
    with TemporaryDirectory(prefix="subtitle-boundary-", dir=paths.cache_dir) as directory:
        refined, calls, elapsed = refine_occurrences(
            paths.ffmpeg, video, Path(directory), region, load_ocr(),
            [occurrences[number - 1]], samples,
        )
    LOGGER.info("边界补帧调用 OCR %s 次，含模型加载共耗时 %.2f 秒", calls, perf_counter() - started)
    return {
        "occurrences": refined,
        "boundary_ocr_calls": calls,
        "boundary_elapsed_seconds": round(elapsed, 3),
    }


def recognize(video, region, fps, start, duration, *, detect_changes=True, paths=None, progress=None, cancelled=None):
    if paths is None:
        paths = get_paths()
    started = perf_counter()
    LOGGER.info("开始抽帧，采样 %s 帧/秒，字幕框 %s，起点 %s 秒，时长 %s", fps, region, start, duration)
    paths.prepare_data_dir()
    paths.cache_dir.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="subtitle-baseline-", dir=paths.cache_dir) as directory:
        if progress is not None:
            progress("正在抽帧", 0, 0)
        frames = sample_frames(paths.ffmpeg, video, Path(directory), region, fps, start, duration, cancelled=cancelled)
        if cancelled is not None:
            cancelled()
        if progress is not None:
            progress("正在加载 OCR 模型", 0, 0)
        LOGGER.info("已抽取 %s 帧，耗时 %.2f 秒，开始加载 OCR", len(frames), perf_counter() - started)
        ocr = load_ocr()
        samples = []
        actions = Counter()
        detector = SubtitleChangeDetector() if detect_changes else None
        retry_enabled = detect_changes and getenv("SUBTITLETOOL_OCR_BILINGUAL_BOTTOM_RETRY") == "1"
        pending_retry = {}
        if progress is not None:
            progress("正在识别字幕", 0, len(frames))
        for index, frame in enumerate(frames, 1):
            if cancelled is not None:
                cancelled()
            pts = int(frame.stem)
            timestamp = pts / 1_000_000
            try:
                image = frame.read_bytes()
                if retry_enabled:
                    recognize_frame = partial(queue_bilingual_bottom, ocr, image, region[3], pts, pending_retry)
                else:
                    recognize_frame = partial(recognize_lines, ocr, image)

                if detector is None:
                    lines, action = recognize_frame(), "baseline"
                else:
                    gray = cv2.imdecode(np.frombuffer(image, np.uint8), cv2.IMREAD_GRAYSCALE)
                    if gray is None:
                        raise ValueError(f"无法解码抽帧文件：{frame}")
                    lines, action = detector.process(timestamp, gray, recognize_frame)
                    if action == "uncertain":
                        LOGGER.debug("%.6f 秒轮廓不可靠，执行 OCR", timestamp)
            except (OSError, RuntimeError, ValueError, cv2.error) as error:
                raise RuntimeError(f"OCR 失败：{video}，{timestamp:.6f} 秒，字幕框 {region}：{error}") from error
            actions[action] += 1
            samples.append({"time": timestamp, "lines": lines})
            if progress is not None:
                progress("正在识别字幕", index, len(frames))
            if index % 200 == 0:
                LOGGER.info("已处理 %s/%s 帧", index, len(frames))
        if pending_retry:
            if cancelled is not None:
                cancelled()
            load_retry_frames = lambda timestamps: bilingual_retry_frames(
                paths.ffmpeg, video, Path(directory), region, fps, start, duration, timestamps, cancelled,
            )
            try:
                apply_bilingual_bottom(ocr, load_retry_frames, pending_retry, progress, cancelled)
            except (OSError, RuntimeError, ValueError, cv2.error) as error:
                raise RuntimeError(f"双语触底补识别失败：{video}，字幕框 {region}：{error}") from error
        occurrences = merge_subtitle_samples(samples)
    elapsed = perf_counter() - started
    LOGGER.info("处理 %s 帧，有文字 %s 帧，耗时 %.2f 秒", len(samples), sum(bool(item["lines"]) for item in samples), elapsed)
    calls = len(samples) - actions["blank"] - actions["reuse"]
    LOGGER.info("OCR 调用 %s 次，空白跳过 %s 次，轮廓相同复用 %s 次，轮廓不可靠直接识别 %s 次，定时或首帧识别 %s 次",
                calls, actions["blank"], actions["reuse"], actions["uncertain"], actions["periodic"])
    LOGGER.info("合并得到 %s 条台词出现记录", len(occurrences))
    return {
        "samples": samples,
        "occurrences": occurrences,
        "elapsed_seconds": round(elapsed, 3),
        "ocr_calls": calls,
        "ocr_actions": dict(actions),
        "boundary_ocr_calls": 0,
        "boundary_elapsed_seconds": 0,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="按固定频率抽帧，并识别指定字幕区域。")
    parser.add_argument("video", type=Path)
    parser.add_argument("--region", nargs=4, metavar=("X", "Y", "WIDTH", "HEIGHT"), type=int, required=True)
    parser.add_argument("--fps", type=int, choices=(2, 3, 4), default=2)
    parser.add_argument("--start", type=float, default=0)
    parser.add_argument("--duration", type=float)
    parser.add_argument("--no-change-detection", action="store_true", help="逐帧运行 OCR，供基线对照。")
    parser.add_argument("--refine", nargs=2, metavar=("RESULTS_JSON", "NUMBER"),
                        help="用同一视频和字幕框，仅细化已有结果中从 1 开始编号的指定台词。")
    args = parser.parse_args(argv)
    x, y, width, height = args.region
    if min(x, y) < 0 or min(width, height) <= 0:
        parser.error("字幕框坐标须非负，宽高须大于零。")
    if not isfinite(args.start) or args.start < 0:
        parser.error("起始时间须为非负秒数。")
    if args.duration is not None and (not isfinite(args.duration) or args.duration <= 0):
        parser.error("时长须为正秒数。")

    video = get_paths().program_dir / args.video
    if not video.is_file():
        parser.error(f"找不到视频文件：{video}")
    try:
        if args.refine is None:
            result = recognize(video, args.region, args.fps, args.start, args.duration,
                               detect_changes=not args.no_change_detection)
        else:
            if args.fps != 2 or args.start or args.duration is not None or args.no_change_detection:
                parser.error("--refine 使用已有采样，不能同时指定抽帧或初始 OCR 选项。")
            results_path, number = args.refine
            result = refine_selected_occurrence(video, args.region, get_paths().program_dir / results_path, int(number))
    except (OSError, RuntimeError, ValueError) as error:
        LOGGER.error("%s", error)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    raise SystemExit(main())
