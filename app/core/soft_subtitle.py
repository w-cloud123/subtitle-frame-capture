import argparse
from decimal import Decimal, InvalidOperation
import json
import logging
from math import isfinite
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from .media_tools import run_media_tool
from .paths import get_paths


LOGGER = logging.getLogger(__name__)
ASS_TOKEN = re.compile(r"\{[^}]*\}|\\[Nnh]|[^\\{]+|.")


def dialogue_text(value):
    pieces = []
    drawing = False
    for token in ASS_TOKEN.findall(value):
        if token.startswith("{") and token.endswith("}"):
            for mode in re.findall(r"\\p(\d+)", token):
                drawing = int(mode) != 0
        elif not drawing:
            pieces.append({r"\N": "\n", r"\n": "\n", r"\h": " "}.get(token, token))
    return "".join(pieces).strip()


def ass_time(value):
    match = re.fullmatch(r"(\d+):([0-5]\d):([0-5]\d)\.(\d{2})", value.strip())
    if match is None:
        raise ValueError(f"无效的 ASS 时间 {value!r}")
    h, m, s, cs = map(int, match.groups())
    return Decimal(((h * 60 + m) * 60 + s) * 100 + cs) / 100


def parse_ass(script, source):
    occurrences = []
    in_events = False
    fields = []
    for number, line in enumerate(script.lstrip("\ufeff").splitlines(), 1):
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            in_events = line.casefold() == "[events]"
        if not in_events:
            continue
        key, _, value = line.partition(":")
        if key.casefold() == "format":
            fields = [field.strip().casefold() for field in value.split(",")]
        if key.casefold() != "dialogue":
            continue
        try:
            if not fields or fields[-1] != "text":
                raise ValueError("Events 格式须以 Text 结尾")
            parts = value.split(",", len(fields) - 1)
            if len(parts) != len(fields):
                raise ValueError("Dialogue 字段数与 Format 不符")
            event = dict(zip(fields, parts))
            start, end = ass_time(event["start"]), ass_time(event["end"])
            if end <= start:
                raise ValueError("结束时间须晚于开始时间")
            text = dialogue_text(event["text"])
            if text:
                occurrences.append({"source_type": "soft_subtitle", "text": text, "start": float(start), "end": float(end)})
        except (KeyError, ValueError) as error:
            raise ValueError(f"ASS 解析失败（{source} 第 {number} 行）：{error}") from error
    if not occurrences:
        raise ValueError(f"ASS 中没有可导入的文字台词：{source}")
    return sorted(occurrences, key=lambda item: item["start"])


def subtitle_tracks(ffmpeg, video):
    data = json.loads(run_media_tool([
        str(ffmpeg.with_name("ffprobe.exe")), "-v", "error", "-select_streams", "s",
        "-show_entries", "stream=index,codec_name:stream_tags=language,title:format=start_time,duration",
        "-of", "json", str(video),
    ]))
    tracks = [
        {"track": ordinal, "index": stream["index"], **stream.get("tags", {})}
        for ordinal, stream in enumerate(data["streams"]) if stream["codec_name"] == "ass"
    ]
    return tracks, data["format"]


def import_ass(ffmpeg, video, external, track, *, cancelled=None):
    tracks, metadata = subtitle_tracks(ffmpeg, video)
    if external is not None:
        if external.suffix.lower() != ".ass" or not external.is_file():
            raise ValueError(f"请指定存在的外挂 .ass 文件：{external}")
        script = external.read_text(encoding="utf-8-sig")
        return parse_ass(script, external), metadata

    selected = next((item for item in tracks if item["track"] == track), None)
    if selected is None:
        raise ValueError(f"视频没有编号 {track} 的内嵌 ASS 轨：{video}。可用轨道 {tracks}，也可指定 --ass。")
    # ASS 文本导出用于检索，截图继续从原容器渲染以读取附件字体。
    script = run_media_tool([
        str(ffmpeg), "-hide_banner", "-loglevel", "error", "-nostdin", "-i", str(video),
        "-map", f"0:{selected['index']}", "-c:s", "copy", "-f", "ass", "pipe:1",
    ], cancelled=cancelled)
    return parse_ass(script, f"{video} 字幕轨 {track}"), metadata


def filter_filename(path):
    # 滤镜选项层和滤镜图层分别转义。
    value = re.sub(r"([\\':])", r"\\\1", path.as_posix())
    return re.sub(r"([\\'\[\]=;,])", r"\\\1", value)


def attachment_fonts(ffmpeg, video, folder):
    streams = json.loads(run_media_tool([
        str(ffmpeg.with_name("ffprobe.exe")), "-v", "error", "-select_streams", "t",
        "-show_entries", "stream=index,codec_name:stream_tags=filename",
        "-of", "json", str(video),
    ]))["streams"]
    fonts = []
    for stream in streams:
        suffix = Path(stream.get("tags", {}).get("filename", "")).suffix.lower()
        codec = stream.get("codec_name")
        if suffix in (".ttf", ".otf", ".ttc", ".otc"):
            fonts.append((stream["index"], suffix))
        elif codec in ("ttf", "otf"):
            fonts.append((stream["index"], f".{codec}"))
    if not fonts:
        return None
    font_dir = folder / "fonts"
    font_dir.mkdir()
    options = []
    # 文件名由编号生成，容器附件名只用于辨认扩展名。
    for index, suffix in fonts:
        options.extend((f"-dump_attachment:{index}", str(font_dir / f"{index}{suffix}")))
    run_media_tool([
        str(ffmpeg), "-hide_banner", "-loglevel", "error", "-nostdin", "-n",
        *options, "-i", str(video), "-map", "0:v:0", "-c:v", "copy", "-frames:v", "0", "-f", "null", "-",
    ])
    return font_dir


def subtitle_filter(ffmpeg, video, external, track, folder, metadata):
    normalized = f"setpts=PTS-({Decimal(metadata.get('start_time', '0'))})/TB"
    if external is None:
        return f"subtitles=filename={filter_filename(video)}:si={track},{normalized}"
    if not external.is_file():
        raise ValueError(f"找不到外挂 ASS：{external}。请恢复该文件后重试。")
    fonts = attachment_fonts(ffmpeg, video, folder)
    options = f":fontsdir={filter_filename(fonts)}" if fonts is not None else ""
    return f"{normalized},ass=filename={filter_filename(external)}{options}"


def export_frame(paths, video, external, track, timestamp, output, metadata):
    if output.suffix.lower() != ".png" or output.exists() or not output.parent.is_dir():
        raise ValueError(f"请选择已有目录中的新 PNG 文件：{output}")
    paths.prepare_data_dir()
    paths.cache_dir.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="ass-frame-", dir=paths.cache_dir) as directory:
        rendered = Path(directory) / "frame.png"
        filters = subtitle_filter(paths.ffmpeg, video, external, track, Path(directory), metadata)
        run_media_tool([
            str(paths.ffmpeg), "-hide_banner", "-loglevel", "error", "-nostdin", "-copyts",
            "-i", str(video), "-map", "0:v:0", "-vf", filters, "-ss", str(timestamp),
            "-frames:v", "1", "-update", "1", str(rendered),
        ])
        if not rendered.is_file():
            raise ValueError(f"在 {timestamp} 秒没有可导出的画面：{video}")
        with output.open("xb") as target:
            target.write(rendered.read_bytes())


def main():
    parser = argparse.ArgumentParser(description="导入 ASS 台词并按原样式导出截图。")
    parser.add_argument("video", type=Path)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--list-tracks", action="store_true")
    source.add_argument("--track", type=int, help="从 0 开始的字幕轨序号，包含非 ASS 轨在内。")
    source.add_argument("--ass", type=Path, help="UTF-8 编码的外挂 ASS 文件。")
    parser.add_argument("--time", type=float, help="截图时间，单位为秒。")
    parser.add_argument("--output", type=Path, help="截图保存位置，PNG 格式。")
    args = parser.parse_args()
    if (args.time is None) != (args.output is None) or (args.list_tracks and args.output is not None):
        parser.error("截图须同时指定 --time 和 --output，并选定 ASS 来源。")
    if args.time is not None and (not isfinite(args.time) or args.time < 0):
        parser.error("截图时间须为非负秒数。")

    paths = get_paths()
    video = paths.program_dir / args.video
    if not video.is_file():
        parser.error(f"找不到视频文件：{video}")
    external = paths.program_dir / args.ass if args.ass is not None else None
    try:
        if args.list_tracks:
            tracks, _ = subtitle_tracks(paths.ffmpeg, video)
            result = {"tracks": tracks}
        else:
            occurrences, metadata = import_ass(paths.ffmpeg, video, external, args.track)
            result = {"occurrences": occurrences}
            if args.output is not None:
                output = paths.program_dir / args.output
                export_frame(paths, video, external, args.track, args.time, output, metadata)
                LOGGER.info("已导出 %s 秒的截图至 %s", args.time, output)
    except (OSError, RuntimeError, ValueError, InvalidOperation) as error:
        LOGGER.error("处理 %s 失败：%s", video, error)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    raise SystemExit(main())
