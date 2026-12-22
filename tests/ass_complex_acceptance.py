"""用授权片段验收复杂 ASS 样式。外部视频和字体由调用方提供。"""
import argparse
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from unittest.mock import patch
import zlib

import numpy as np
from PIL import Image

from app.core.e5_encoder import E5Encoder, MODEL_NAME
from app.core.paths import AppPaths
from app.core.screenshots import capture_selected_png
from app.core.soft_subtitle import subtitle_filter, subtitle_tracks
from app.ui.search_api import SearchApi
from tests.ffmpeg_ass_acceptance import ffmpeg


FIXTURE = Path(__file__).resolve().parent / "fixtures" / "complex_chinese_dialogue.ass"
EXPECTED = [
    ("准备好了\n我们现在出发", 0.8, 3.6),
    ("另一行出现在画面上方", 1.6, 3.3),
    ("镜头慢慢亮起", 3.6, 6.84),
    ("准备好了\n我们现在出发", 6.84, 8.4),
]


def read_reference(player, video, output):
    env = dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
    result = subprocess.run([
        str(player), "-hide_banner", "-nostats", "-an", "-autoexit", "-noframedrop",
        "-t", "9", "-sync", "video", "-loglevel", "info",
        "-vf", f"subtitles=filename={video.name}:si=0,format=rgb24,showinfo", video.name,
    ], cwd=video.parent, env=env, capture_output=True, encoding="utf-8", errors="replace",
        timeout=45, check=True)
    (output / "ffplay.log").write_text(result.stderr, encoding="utf-8")
    return {Decimal(time): crc for time, crc in re.findall(
        r"pts_time:(\S+)[^\n]*?fmt:rgb24[^\n]*?checksum:([0-9A-F]{8})", result.stderr,
    )}


def font_selection(tool, video, path, output):
    _, metadata = subtitle_tracks(tool, video)
    with TemporaryDirectory(dir=output) as folder:
        burn = subtitle_filter(tool, video, path, 0, Path(folder), metadata)
        result = ffmpeg(tool, "-v", "info", "-nostdin", "-copyts", "-i", video, "-map", "0:v:0",
                        "-vf", burn, "-ss", "2", "-frames:v", "1", "-f", "null", "-")
    return [line.split("fontselect:", 1)[-1].strip()
            for line in result.stderr.splitlines() if "fontselect:" in line]


def rgb(png):
    with Image.open(BytesIO(png)) as image:
        return np.array(image.convert("RGB"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("movie", type=Path)
    parser.add_argument("font", type=Path)
    parser.add_argument("ffplay", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir()
    program = AppPaths(args.candidate)
    paths = AppPaths(output)
    tool = program.ffmpeg
    attached = output / "attached.mkv"
    missing = output / "missing-font.mkv"
    common = ["-v", "error", "-nostdin", "-i", args.movie.resolve(), "-i", FIXTURE,
              "-map", "0:v:0", "-map", "1:s:0", "-c", "copy", "-t", "9.4"]
    ffmpeg(tool, *common, "-attach", args.font.resolve(), "-metadata:s:t:0", "mimetype=font/otf", attached)
    ffmpeg(tool, "-v", "error", "-nostdin", "-i", attached, "-map", "0:v:0", "-map", "0:s:0",
           "-c", "copy", missing)
    reference = read_reference(args.ffplay.resolve(), attached, output)
    assert len(reference) > 180, f"仅有 {len(reference)} 帧播放器参考，见 ffplay.log"
    cases = {
        "embedded": (attached, None),
        "external": (attached, FIXTURE),
        "missing-embedded": (missing, None),
        "missing-external": (missing, FIXTURE),
    }
    fonts = {name: font_selection(tool, movie, path, output) for name, (movie, path) in cases.items()}
    for name, messages in fonts.items():
        chosen = [line.split("->", 1)[1] for line in messages if "->" in line]
        assert chosen and any("SourceHanSerifCN-Regular" in value for value in chosen) == (
            not name.startswith("missing")
        ), (name, messages)

    encoder = E5Encoder(program.models_dir / MODEL_NAME)
    api = SearchApi(paths)
    api._build._encoder = encoder
    proofs = {}
    with patch.object(AppPaths, "ffmpeg", tool):
        for name, (movie, path) in cases.items():
            preview = api.build_preview(str(movie), 0, True)
            assert [(t["track"], t["index"]) for t in preview.get("tracks", [])] == [(0, 1)], preview.get("error")
            choice = {"path": str(path)} if path else {"track": 0}
            built = api.build_episode(str(movie), preview["version"], preview["size"], None,
                                      "复杂样式验收", name, None, choice)
            assert built == {"count": 4}, (name, built)

        api = SearchApi(paths)
        api._encoder = encoder
        selected = {}
        for name in cases:
            rows = api.browse_episode("复杂样式验收", name)["results"]
            occurrences = [row for group in rows for row in group["occurrences"]]
            actual = [(row["raw_text"], row["start"], row["end"]) for row in occurrences]
            assert sorted(actual, key=lambda row: row[1]) == EXPECTED, (name, actual)
            hit = api.search("准备好了 我们现在出发", "复杂样式验收", name)
            assert len(hit["results"][0]["occurrences"]) == 2, (name, hit)
            selected[name] = hit["results"][0]["occurrences"][0]

        yellow_counts = {}
        for label, target in (("before", "0.64"), ("two-lines", "1.12"), ("overlap", "2.20"),
                              ("early-highlight", "3.84"), ("late-highlight", "5.44"),
                              ("repeated", "7.20"), ("after", "8.52")):
            timestamp = min(time for time in reference if time >= Decimal(target))
            values = {}
            for name, occurrence in selected.items():
                png = capture_selected_png(paths, occurrence, float(timestamp), False)
                (output / f"{label}-{name}.png").write_bytes(png)
                values[name] = rgb(png)
            original = rgb(capture_selected_png(
                paths, dict(selected["embedded"], source_type="hard_subtitle"), float(timestamp), False,
            ))
            has_text = label not in ("before", "after")
            embedded = values["embedded"]
            mask = np.any(embedded != original, axis=2)
            assert np.array_equal(embedded, values["external"]), (label, timestamp)
            assert np.array_equal(values["missing-embedded"], values["missing-external"]), (label, timestamp)
            assert np.array_equal(embedded, values["missing-embedded"]) == (not has_text), (label, timestamp)
            assert bool(mask.any()) == has_text, (label, timestamp)
            assert f"{zlib.adler32(embedded.tobytes(), 0):08X}" == reference[timestamp], (label, timestamp)
            mid = embedded.shape[0] // 2
            if label == "two-lines":
                bands = np.flatnonzero(np.diff(np.r_[False, mask[mid:].any(axis=1), False]))
                assert len(bands) >= 4 and not mask[:mid].any(), (label, timestamp, bands)
            if label == "overlap":
                assert mask[:mid].any() and mask[mid:].any(), (label, timestamp)
            if label.endswith("highlight"):
                colors = embedded[mask]
                yellow_counts[label] = int(np.count_nonzero((colors[:, 1] > 150) & (colors[:, 2] < 130)))
            proofs[label] = {"timestamp": str(timestamp), "rgb_sha256": sha256(embedded.tobytes()).hexdigest(),
                             "font_changes_frame": has_text, "player_crc": reference[timestamp]}

    assert 0 < yellow_counts["early-highlight"] < yellow_counts["late-highlight"], yellow_counts
    (output / "report.json").write_text(json.dumps({
        "reference_frames": len(reference), "occurrences_per_source": len(EXPECTED),
        "frames": proofs, "fonts": fonts, "yellow_counts": yellow_counts,
        "source_sha256": sha256(args.movie.read_bytes()).hexdigest(),
        "font_sha256": sha256(args.font.read_bytes()).hexdigest(),
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"COMPLEX ASS ACCEPTANCE PASSED: {len(cases)} sources, {len(proofs)} timestamps, attached font and highlight")


if __name__ == "__main__":
    main()
