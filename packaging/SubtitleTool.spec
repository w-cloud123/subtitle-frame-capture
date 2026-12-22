import argparse
from importlib.metadata import distribution
import json
from pathlib import Path
import sys
from urllib.parse import urlsplit
from zipfile import ZIP_DEFLATED, ZipFile

from PyInstaller.utils.hooks import collect_data_files


root = Path(SPECPATH).resolve().parent
sys.path.insert(0, str(root))
from app.core.model_recovery import ARCHIVE_NAME, E5_DIR, MANIFEST_NAME, MODEL_FILES, file_sha256

parser = argparse.ArgumentParser()
parser.add_argument("--ffmpeg-dir", type=Path, default=root / "bin")
parser.add_argument("--model-recovery-release", help="固定版本的 GitHub Release 下载目录")
options = parser.parse_args()
ffmpeg_dir = options.ffmpeg_dir.resolve()
e5_dir = root / E5_DIR
datas = collect_data_files("rapidocr_onnxruntime")
datas += [(str(ffmpeg_dir / name), "bin")
          for name in ("ffmpeg.exe", "ffprobe.exe", "LICENSE", "README.txt")]
fribidi = ffmpeg_dir / "libfribidi-0.dll"
if fribidi.is_file():
    datas.append((str(fribidi), "bin"))
datas += [(str(e5_dir / name), E5_DIR)
          for name in ("model.onnx", "tokenizer.json", "revision.txt")]

if options.model_recovery_release:
    base_url = options.model_recovery_release.rstrip("/")
    parsed = urlsplit(base_url)
    parts = parsed.path.split("/")
    if (parsed.scheme != "https" or parsed.netloc != "github.com" or parsed.query or parsed.fragment
            or len(parts) != 6 or parts[3:5] != ["releases", "download"] or not all(parts[1:])):
        parser.error("--model-recovery-release 需为 https://github.com/组织/仓库/releases/download/版本")

    bundled = {f"{target}/{Path(source).name}".replace("\\", "/"): source for source, target in datas}
    archive_path = Path(DISTPATH) / ARCHIVE_NAME
    with ZipFile(archive_path, "w", ZIP_DEFLATED, compresslevel=6) as archive:
        for name in MODEL_FILES:
            archive.write(bundled[name], name)
        for name in ("e5/LICENSE", "rapidocr/LICENSE", "rapidocr/MODEL_LICENSES.md"):
            archive.write(root / "packaging/licenses" / name, f"licenses/{name}")
    manifest_path = Path(workpath) / MANIFEST_NAME
    manifest_path.write_text(json.dumps({
        "url": f"{base_url}/{ARCHIVE_NAME}",
        "size": archive_path.stat().st_size,
        "sha256": file_sha256(archive_path),
    }, indent=2) + "\n", encoding="utf-8")
    datas.append((str(manifest_path), "."))

datas.append((str(root / "app/ui/assets"), "app/ui/assets"))
datas.append((str(root / "packaging/licenses"), "licenses"))
datas.append((str(root / "packaging/台词检索.exe.config"), "."))
datas.append((str(root / "LICENSE"), "."))
datas.append((str(Path(sys.base_prefix) / "LICENSE.txt"), "licenses/python"))
runtime_pins = (root / "requirements.lock.txt").read_text(encoding="utf-8-sig").splitlines()
notice_packages = [pin.partition("==")[0] for pin in runtime_pins]
# PyInstaller 还会收录 Setuptools 及其内嵌模块。
notice_packages.append("setuptools")
for name in notice_packages:
    package = distribution(name)
    for entry in package.files or ():
        if entry.name.lower().startswith(("license", "notice", "thirdpartynotices", "copying", "copyright")):
            datas.append((str(package.locate_file(entry)), f"licenses/{name}/{entry.parent}"))

cli = root / "app/cli.py"
desktop = root / "app/desktop.py"
analysis = Analysis([str(cli), str(desktop)], pathex=[str(root)], datas=datas)
pyz = PYZ(analysis.pure)


def entry_scripts(other_entry):
    return [script for script in analysis.scripts if Path(script[1]) != other_entry]


cli_exe = EXE(pyz, entry_scripts(desktop), [], exclude_binaries=True, name="SubtitleTool",
              console=True, contents_directory=".", upx=False)
gui_exe = EXE(pyz, entry_scripts(cli), [], exclude_binaries=True, name="台词检索",
              console=False, contents_directory=".", upx=False)
bundle = COLLECT(cli_exe, gui_exe, analysis.binaries, analysis.datas, name="SubtitleTool-Desktop", upx=False)
