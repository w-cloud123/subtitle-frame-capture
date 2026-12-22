import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.core import paths


class PathsTests(unittest.TestCase):
    def test_source_location_ignores_cwd(self):
        expected = paths.get_paths()
        original = Path.cwd()
        with TemporaryDirectory(prefix="中文 工作目录 ") as directory:
            try:
                os.chdir(directory)
                self.assertEqual(paths.get_paths(), expected)
                self.assertEqual(expected.program_dir, Path(paths.__file__).resolve().parents[2])
            finally:
                os.chdir(original)

    def test_portable_storage_and_resources(self):
        with TemporaryDirectory() as directory:
            root = Path(directory) / "中文 程序目录"
            root.mkdir()
            located = paths.AppPaths(root)
            self.assertFalse(located.data_dir.exists())
            self.assertEqual(located.prepare_data_dir(), root / "data")
            record = located.data_dir / "台词.txt"
            record.write_text("会赢的", encoding="utf-8")
            located.prepare_data_dir()
            self.assertEqual(record.read_text(encoding="utf-8"), "会赢的")
            self.assertEqual(located.cache_dir, root / "data/cache")
            self.assertEqual(located.models_dir, root / "models")
            self.assertEqual(located.ffmpeg, root / "bin/ffmpeg.exe")
            self.assertEqual(list(located.data_dir.iterdir()), [record])

    def test_frozen_location_uses_executable(self):
        with TemporaryDirectory(prefix="中文 打包 ") as directory:
            executable = Path(directory) / "工具.exe"
            with (patch.object(sys, "frozen", True, create=True),
                  patch.object(sys, "executable", str(executable)),
                  patch.object(sys, "_MEIPASS", "unused", create=True)):
                self.assertEqual(paths.get_paths().program_dir, executable.parent.resolve())

    def test_unwritable_storage_gives_move_instruction(self):
        with TemporaryDirectory() as directory:
            located = paths.AppPaths(Path(directory))
            with patch.object(paths, "TemporaryFile", side_effect=PermissionError("denied")):
                with self.assertRaisesRegex(OSError, "请将程序移动到可写目录"):
                    located.prepare_data_dir()

    def test_relocated_source_and_real_ffmpeg_from_other_cwd(self):
        # Copy only code and FFmpeg: no venv or large model duplication.
        source = paths.get_paths()
        with TemporaryDirectory(prefix="路径 验收 ") as directory:
            root = Path(directory) / "中文 程序 空格"
            shutil.copytree(source.program_dir / "app", root / "app")
            (root / "bin").mkdir()
            shutil.copy2(source.ffmpeg, root / "bin/ffmpeg.exe")
            for dll in source.ffmpeg.parent.glob("*.dll"):
                shutil.copy2(dll, root / "bin")
            foreign = Path(directory) / "其他 工作目录"
            foreign.mkdir()
            code = (
                "import sys; from pathlib import Path; "
                "sys.path.insert(0, sys.argv[1]); "
                "from app.core.paths import get_paths; "
                "from app.core.environment_check import check_ffmpeg; "
                "p=get_paths(); assert p.program_dir == Path(sys.argv[1]); "
                "assert p.prepare_data_dir() == Path(sys.argv[1])/'data'; "
                "assert check_ffmpeg()"
            )
            result = subprocess.run([sys.executable, "-B", "-c", code, str(root)],
                                    cwd=foreign, capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
