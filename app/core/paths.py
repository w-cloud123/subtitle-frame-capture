"""Portable paths shared by development and the future onedir application.

Resolving paths does not create directories or remove any data.
"""
from dataclasses import dataclass
from pathlib import Path
import sys
from tempfile import TemporaryFile


@dataclass(frozen=True)
class AppPaths:
    program_dir: Path

    def __post_init__(self):
        object.__setattr__(self, "program_dir", Path(self.program_dir).resolve())

    @property
    def data_dir(self):
        return self.program_dir / "data"

    @property
    def cache_dir(self):
        return self.data_dir / "cache"

    @property
    def models_dir(self):
        return self.program_dir / "models"

    @property
    def ffmpeg(self):
        return self.program_dir / "bin" / "ffmpeg.exe"

    def prepare_data_dir(self):
        """Create portable storage and verify writing; never fall back elsewhere."""
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            with TemporaryFile(dir=self.data_dir):
                pass
        except OSError as error:
            raise OSError(
                f"无法写入便携数据目录：{self.data_dir}。请将程序移动到可写目录。"
            ) from error
        return self.data_dir


def get_paths():
    # onedir resources live beside the executable, not in _MEIPASS or cwd.
    if getattr(sys, "frozen", False):
        root = Path(sys.executable).resolve().parent
    else:
        root = Path(__file__).resolve().parents[2]
    return AppPaths(root)
