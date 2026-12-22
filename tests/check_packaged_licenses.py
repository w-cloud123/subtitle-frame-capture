import argparse
from importlib.metadata import distribution
from pathlib import Path
from zipfile import ZipFile

from PyInstaller.archive.readers import CArchiveReader


ROOT = Path(__file__).resolve().parents[1]


def verify(bundle, archive):
    setuptools = distribution("setuptools")
    notices = {
        f"licenses/setuptools/{entry.as_posix()}": setuptools.locate_file(entry)
        for entry in setuptools.files or ()
        if entry.name.lower().startswith(("license", "notice", "thirdpartynotices", "copying", "copyright"))
    }
    if not any("_vendor/" in name for name in notices):
        raise ValueError("验收环境中的 Setuptools 缺少内嵌依赖许可文件。")
    notices["LICENSE"] = ROOT / "LICENSE"
    for name in ("台词检索.exe", "SubtitleTool.exe"):
        program = CArchiveReader(str(bundle / name)).open_embedded_archive("PYZ.pyz")
        if "setuptools" not in program.toc:
            raise ValueError(f"打包程序 {name} 中没有 Setuptools，请复核其许可收录范围。")

    with ZipFile(archive) as package:
        members = set(package.namelist())
        for name, original in notices.items():
            member = f"{bundle.name}/{name}"
            if member not in members:
                raise ValueError(f"ZIP 缺少许可文件：{member}")
            expected = original.read_bytes()
            if (bundle / name).read_bytes() != expected or package.read(member) != expected:
                raise ValueError(f"许可内容与来源不同：{name}")
    print(f"已核对目录包和 ZIP 中的 {len(notices)} 份文件，Setuptools {setuptools.version}。")


def main():
    parser = argparse.ArgumentParser(description="核对便携包中项目与 Setuptools 的许可文件。")
    parser.add_argument("bundle", type=Path)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    verify(args.bundle, args.archive)


if __name__ == "__main__":
    main()
