"""用合成素材验收独立 FFmpeg ASS 候选及硬字幕出图回归。"""
import argparse
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from PIL import Image

from app.core.paths import AppPaths
from app.core.screenshots import capture_selected_png
from app.core.soft_subtitle import export_frame, import_ass, subtitle_filter, subtitle_tracks


def ffmpeg(tool, *args):
    return subprocess.run(
        [str(tool), *map(str, args)], check=True, capture_output=True, encoding="utf-8", errors="replace",
    )


def image_proof(png):
    with Image.open(BytesIO(png)) as image:
        rgb = image.convert("RGB")
        return {
            "sha256": sha256(rgb.tobytes()).hexdigest(),
            "size": list(rgb.size),
            "bounds": rgb.getbbox(),
            "yellow_pixels": sum(r > 150 and g > 150 and b < 80 for r, g, b in rgb.getdata()),
        }


def selected_fonts(tool, video, source, metadata, track):
    with TemporaryDirectory(prefix="字体验收 ") as folder:
        filters = subtitle_filter(tool, video, source, track, Path(folder), metadata)
        result = ffmpeg(
            tool, "-hide_banner", "-loglevel", "verbose", "-nostdin", "-copyts", "-i", video,
            "-map", "0:v:0", "-vf", filters, "-ss", "2", "-frames:v", "1", "-f", "null", "-",
        )
    return [line for line in result.stderr.splitlines() if "fontselect:" in line or "font provider" in line]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("candidate", type=Path, help="bin 内含候选工具和 DLL 的目录")
    parser.add_argument("baseline", type=Path, help="bin 内含硬字幕版工具的目录")
    parser.add_argument("output", type=Path, help="已存在的空验收目录")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent / "fixtures"
    paths = AppPaths(args.candidate)
    windows = Path(os.environ["SystemRoot"])
    os.environ["PATH"] = os.pathsep.join(map(str, (windows / "System32", windows)))
    configuration = ffmpeg(paths.ffmpeg, "-buildconf").stdout
    filters = ffmpeg(paths.ffmpeg, "-filters").stdout
    assert all(f" {name} " in filters for name in ("ass", "subtitles")), filters
    assert "libass" in configuration, configuration

    fixtures = root / "ass_render"
    video = fixtures / "内嵌 字体 [样例] ;'.mkv"
    missing = fixtures / "内嵌 无字体.mkv"
    external = fixtures / "外挂 [中文],'.ass"
    tracks, metadata = subtitle_tracks(paths.ffmpeg, video)
    assert [(track["track"], track["index"]) for track in tracks] == [(1, 2)], tracks
    assert Decimal(metadata["start_time"]) == 7, metadata
    embedded, _ = import_ass(paths.ffmpeg, video, None, 1)
    assert import_ass(paths.ffmpeg, video, external, None)[0] == embedded
    assert len(embedded) == 3 and len({item["text"] for item in embedded}) == 2, embedded

    render_cases = {
        "before": (video, None, 0.375),
        "start": (video, None, 0.5),
        "embedded": (video, None, 1.0),
        "external": (video, external, 1.0),
        "end": (video, None, 1.5),
        "attached": (video, None, 2.0),
        "missing": (missing, None, 2.0),
        "external-on-attached": (video, external, 2.0),
    }
    frames = {}
    for name, (input_video, source, timestamp) in render_cases.items():
        output = args.output / f"{name}.png"
        export_frame(paths, input_video, source, 1, timestamp, output, metadata)
        frames[name] = image_proof(output.read_bytes())
    assert frames["before"]["bounds"] is None and frames["end"]["bounds"] is None, frames
    assert frames["start"] == frames["embedded"] == frames["external"], frames
    assert frames["embedded"]["bounds"][3] < 90 and frames["embedded"]["yellow_pixels"] > 0, frames
    assert frames["attached"] == frames["external-on-attached"], frames
    assert frames["attached"]["sha256"] != frames["missing"]["sha256"], frames
    fonts = {name: selected_fonts(paths.ffmpeg, input_video, source, metadata, 1)
             for name, (input_video, source, _) in render_cases.items()
             if name in ("attached", "missing", "external-on-attached")}
    family = "SubtitleToolQAShapes20261127-Regular"
    for choice, lines in fonts.items():
        assert lines and any("directwrite" in line.lower() for line in lines), lines
        selected = [line.split("->")[-1] for line in lines if "->" in line]
        assert bool(any(family in line for line in selected)) == (choice != "missing"), (choice, lines)

    occurrence = {"path": str(root / "packaged_subtitle.mp4"), "episode": "01"}
    timestamp = 1.0
    candidate_png = capture_selected_png(paths, occurrence, timestamp, None)
    baseline_png = capture_selected_png(AppPaths(args.baseline), occurrence, timestamp, None)
    candidate_image = image_proof(candidate_png)
    baseline_image = image_proof(baseline_png)
    assert candidate_image == baseline_image, (candidate_image, baseline_image)
    (args.output / "hard.png").write_bytes(candidate_png)
    (args.output / "ass-report.json").write_text(json.dumps({
        "configuration": configuration, "tracks": tracks, "origin": metadata["start_time"],
        "dialogue_count": len(embedded), "frames": frames, "fonts": fonts,
        "hard_subtitle_rgb_sha256": candidate_image["sha256"],
        "hard_subtitle_png_equal": candidate_png == baseline_png,
        "hard_subtitle_png_sha256": sha256(candidate_png).hexdigest(),
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("FFMPEG ASS ACCEPTANCE PASSED")


if __name__ == "__main__":
    main()
