import argparse
from contextlib import contextmanager
from functools import partial
from hashlib import sha256
from io import BytesIO
import json
import logging
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image

from .media_tools import run_media_tool
from .paths import get_paths
from .soft_subtitle import subtitle_filter, subtitle_tracks


LOGGER = logging.getLogger(__name__)
CROP_RATIOS = {'1:1': (1, 1), '4:3': (4, 3), '9:16': (9, 16)}


def read_occurrence(result_file, rank, occurrence_number):
    try:
        results = json.loads(result_file.read_text(encoding="utf-8-sig"))["results"]
        if not 1 <= rank <= len(results):
            raise ValueError(f"结果序号 {rank} 超出范围，共 {len(results)} 个结果。")
        occurrences = results[rank - 1]["occurrences"]
        if not 1 <= occurrence_number <= len(occurrences):
            raise ValueError(f"出现序号 {occurrence_number} 超出范围，共 {len(occurrences)} 次出现。")
        item = occurrences[occurrence_number - 1]
        if item["source_type"] != "hard_subtitle":
            raise ValueError("此入口处理硬字幕检索结果。ASS 截图请使用 soft_subtitle 命令。")
        start, end = item["start"], item["end"]
        if (type(start) not in (int, float) or type(end) not in (int, float)
                or not (isfinite(start) and isfinite(end) and 0 <= start <= end)):
            raise ValueError("字幕起止时间无效。")
        if not all(isinstance(item[field], str) and item[field].strip()
                   for field in ("path", "work", "episode")):
            raise ValueError("结果缺少视频路径、作品或集数。")
        return item
    except (OSError, KeyError, TypeError, ValueError, OverflowError) as error:
        raise ValueError(f"无法读取检索结果 {result_file}：{error}") from error


def _write_timed_frames(ffmpeg, video, folder, input_options, selection, output_options=(), *, burn=None):
    timestamps = ["-copyts"] if burn else ["-copyts", "-start_at_zero"]
    selection = f"{burn},{selection}" if burn else selection
    run_media_tool([
        str(ffmpeg), "-hide_banner", "-loglevel", "error", "-nostdin", *timestamps,
        *input_options, "-i", str(video), "-map", "0:v:0", "-vf", selection,
        "-fps_mode", "passthrough", "-enc_time_base", "1:1000000", "-frame_pts", "1",
        *output_options, str(folder / "%d.png"),
    ])
    return sorted(folder.glob("*.png"), key=lambda frame: int(frame.stem))


def _frame_reader(paths, occurrence, video, folder):
    if occurrence.get("source_type") != "soft_subtitle":
        return partial(_write_timed_frames, paths.ffmpeg, video, folder)
    track, path = occurrence["ass_track"], occurrence["ass_path"]
    if track is None and path is None:
        raise ValueError("缺少此视频的 ASS 来源。请核对索引或重新导入字幕。")
    external = paths.program_dir / path if path is not None else None
    _, metadata = subtitle_tracks(paths.ffmpeg, video)
    burn = subtitle_filter(paths.ffmpeg, video, external, track, folder, metadata)
    return partial(_write_timed_frames, paths.ffmpeg, video, folder, burn=burn)


def sample_candidates(read_frames, video, start, end, *, exclude_end=False):
    first_us, last_us = round(start * 1_000_000), round(end * 1_000_000) - int(exclude_end)
    span = last_us - first_us
    targets = [first_us + span * step // 4 for step in (1, 2, 3)]
    # 首个可用帧作为保底。另取三个区间目标之后的首帧。
    pts = "round(t*1000000)"
    previous = "round(prev_selected_t*1000000)"
    gates = "+".join(f"gte({pts},{target})*lt({previous},{target})" for target in targets)
    selection = f"select='between({pts},{first_us},{last_us})*(isnan(prev_selected_t)+{gates})'"
    seek = max(0, start - 0.5)
    frames = read_frames(["-ss", f"{seek:.6f}", "-t", f"{end - seek + 0.25:.6f}"], selection)
    if not frames:
        raise ValueError(f"字幕区间 {start:.6f}–{end:.6f} 秒内没有可导出的原帧：{video}")
    midpoint = first_us + span / 2
    return sorted(frames, key=lambda frame: (abs(int(frame.stem) - midpoint), int(frame.stem)))[:3]


def black_border_crop(image):
    # 只裁完整的近黑行列，保留带可见字幕像素的边缘。
    pixels = np.asarray(image.convert("RGB"))
    black = np.all(pixels <= 8, axis=2)
    rows, columns = np.flatnonzero(~black.all(axis=1)), np.flatnonzero(~black.all(axis=0))
    width, height = image.size
    if not len(rows) or not len(columns):
        return (0, 0, width, height)
    top, bottom = int(rows[0]), int(rows[-1]) + 1
    left, right = int(columns[0]), int(columns[-1]) + 1
    if top > height // 4 or height - bottom > height // 4:
        top, bottom = 0, height
    if left > width // 4 or width - right > width // 4:
        left, right = 0, width
    return left, top, right, bottom


class MissingVideoError(ValueError):
    def __init__(self, video):
        self.video = video
        super().__init__(f"找不到原视频：{video}。请检查检索结果里的视频路径。")


def _prepare_capture(paths, occurrence):
    video = paths.program_dir / occurrence["path"]
    if not video.is_file():
        raise MissingVideoError(video)
    paths.prepare_data_dir()
    paths.cache_dir.mkdir(exist_ok=True)
    return video


def capture_selected_png(paths, occurrence, seconds, crop):
    video = _prepare_capture(paths, occurrence)
    timestamp = round(seconds * 1_000_000)
    seek = max(0, seconds - 0.25)
    LOGGER.info("导出原帧 %s，%.6f 秒，裁边 %s", video, seconds, crop)
    with TemporaryDirectory(prefix="subtitle-export-", dir=paths.cache_dir) as directory:
        read_frames = _frame_reader(paths, occurrence, video, Path(directory))
        frames = read_frames(
            ["-ss", f"{seek:.6f}", "-t", f"{seconds - seek + 0.5:.6f}"],
            f"select='eq(round(t*1000000),{timestamp})'", ["-frames:v", "1"],
        )
        if not frames or int(frames[0].stem) != timestamp:
            raise ValueError(f"原视频中找不到所选的 {seconds:.6f} 秒画面。请重新预览并选择一帧。")
        payload = frames[0].read_bytes()
        return crop_export_png(payload) if crop else payload


def crop_export_png(payload):
    with Image.open(BytesIO(payload)) as image:
        bounds = black_border_crop(image)
        if bounds != (0, 0, *image.size):
            with BytesIO() as output:
                image.crop(bounds).save(output, format="PNG")
                return output.getvalue()
    return payload


def manual_crop_png(payload, settings):
    if not isinstance(settings, dict):
        raise ValueError("裁剪设置无效。请重新打开裁剪窗口。")
    ratio, box = settings.get("ratio"), settings.get("box")
    if (not isinstance(ratio, str) or ratio not in CROP_RATIOS or not isinstance(box, list)
            or len(box) != 4 or any(type(edge) is not int for edge in box)):
        raise ValueError("裁剪范围无效。请重新选择比例和裁剪位置。")
    if settings.get("frame_sha256") != sha256(payload).hexdigest():
        raise ValueError("原画面已变化。请关闭裁剪窗口，再重新预览和确认字幕。")

    left, top, right, bottom = box
    ratio_width, ratio_height = CROP_RATIOS[ratio]
    with Image.open(BytesIO(payload)) as source:
        if (not (0 <= left < right <= source.width and 0 <= top < bottom <= source.height)
                or (right - left) * ratio_height != (bottom - top) * ratio_width):
            raise ValueError("裁剪框超出画面或比例不符。请重新调整裁剪位置。")
        with source.crop(tuple(box)) as cropped, BytesIO() as output:
            cropped.save(output, format="PNG")
            return output.getvalue()


def capture_adjacent(paths, occurrence, seconds, direction):
    video = _prepare_capture(paths, occurrence)
    timestamp = round(seconds * 1_000_000)
    LOGGER.info("移帧读取 %s，当前位置 %.6f 秒，方向 %s", video, seconds, direction)
    with TemporaryDirectory(prefix="subtitle-step-", dir=paths.cache_dir) as directory:
        read_frames = _frame_reader(paths, occurrence, video, Path(directory))
        if direction > 0:
            frames = read_frames(
                ["-ss", f"{max(0, seconds - 0.25):.6f}"],
                f"select='gt(round(t*1000000),{timestamp})'", ["-frames:v", "1"],
            )
        else:
            # 对稀疏帧逐步扩大回看窗口，直到命中上一帧或到达视频起点。
            span = 0.25
            while True:
                seek = max(0, seconds - span)
                frames = read_frames(
                    ["-ss", f"{seek:.6f}", "-t", f"{seconds - seek + 0.25:.6f}"],
                    f"select='lt(round(t*1000000),{timestamp})'",
                )
                if frames or seek == 0:
                    break
                span *= 2
        if not frames:
            return None
        frame = frames[-1]
        return int(frame.stem) / 1_000_000, frame.read_bytes()


@contextmanager
def capture_occurrence(paths, occurrence):
    video = _prepare_capture(paths, occurrence)
    LOGGER.info("读取原视频 %s，第 %s 集，%.6f 至 %.6f 秒",
                video, occurrence["episode"], occurrence["start"], occurrence["end"])
    with TemporaryDirectory(prefix="subtitle-screenshots-", dir=paths.cache_dir) as directory:
        read_frames = _frame_reader(paths, occurrence, video, Path(directory))
        frames = sample_candidates(
            read_frames, video, occurrence["start"], occurrence["end"],
            exclude_end=occurrence.get("source_type") == "soft_subtitle",
        )
        yield [(int(frame.stem) / 1_000_000, frame) for frame in frames]


def export_screenshots(paths, occurrence, output, *, crop=True):
    candidates = []
    with capture_occurrence(paths, occurrence) as frames:
        with TemporaryDirectory(prefix="screenshot-output-", dir=output.parent) as staging:
            staged = Path(staging) / "images"
            staged.mkdir()
            for index, (timestamp, frame) in enumerate(frames, 1):
                name = f"candidate-{index}.png"
                with Image.open(frame) as image:
                    box = black_border_crop(image) if crop else (0, 0, *image.size)
                    image.crop(box).save(staged / name)
                candidates.append({
                    "time": timestamp,
                    "path": str(output / name),
                    "crop": list(box),
                })
            staged.rename(output)
    return {"work": occurrence["work"], "episode": occurrence["episode"], "candidates": candidates}


def main(argv=None):
    parser = argparse.ArgumentParser(description="从已保存的硬字幕检索结果导出原视频候选截图。")
    parser.add_argument("results", type=Path, help="已保存的检索 JSON。")
    parser.add_argument("--rank", type=int, required=True, help="结果序号，从 1 开始。")
    parser.add_argument("--occurrence", type=int, default=1, help="出现序号，从 1 开始。")
    parser.add_argument("--output", type=Path, required=True, help="保存截图的新目录。")
    parser.add_argument("--no-crop", action="store_true", help="保留整张原画面。")
    args = parser.parse_args(argv)
    paths = get_paths()
    try:
        output = paths.program_dir / args.output
        if output.exists() or not output.parent.is_dir():
            raise ValueError(f"请指定已有父目录下的新输出目录：{output}")
        occurrence = read_occurrence(paths.program_dir / args.results, args.rank, args.occurrence)
        result = export_screenshots(paths, occurrence, output, crop=not args.no_crop)
    except (OSError, RuntimeError, ValueError) as error:
        LOGGER.error("%s", error)
        return 1
    LOGGER.info("已导出 %s 张候选图片至 %s", len(result["candidates"]), output)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    raise SystemExit(main())
