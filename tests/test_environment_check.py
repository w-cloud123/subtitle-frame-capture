import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.core import environment_check as check
from app.core.paths import AppPaths


SAMPLE = json.loads((Path(__file__).parent / "fixtures" / "tool_versions.json").read_text(encoding="utf-8"))


class EnvironmentCheckTests(unittest.TestCase):
    def test_project_tool_path_keeps_spaces_and_chinese(self):
        with TemporaryDirectory() as directory:
            project = Path(directory).resolve() / SAMPLE["project_directory"]
            ffmpeg = project / "bin" / "ffmpeg.exe"
            ffmpeg.parent.mkdir(parents=True)
            ffmpeg.touch()
            git = str(project / "git.exe")
            results = [
                subprocess.CompletedProcess([], 0, SAMPLE["ffmpeg_stdout"], ""),
                subprocess.CompletedProcess([], 0, SAMPLE["git_stdout"], ""),
            ]
            with (patch.object(check, "get_paths", return_value=AppPaths(project)),
                  patch.object(check.sys, "version_info", (3, 12, 0)),
                  patch.object(check.sys, "version", "3.12.0"),
                  patch.object(check.shutil, "which", return_value=git) as which,
                  patch.object(check.subprocess, "run", side_effect=results) as run,
                  self.assertLogs(check.LOGGER, level="INFO") as logs):
                self.assertEqual(check.main(), 0)
                which.assert_called_once_with("git")
                self.assertEqual([call.args[0] for call in run.call_args_list], [
                    [str(ffmpeg), "-version"], [git, "--version"],
                ])
            self.assertIn("3/3", logs.output[-1])

    def test_reports_all_missing_requirements(self):
        with (TemporaryDirectory() as directory,
              patch.object(check, "get_paths", return_value=AppPaths(Path(directory))),
              patch.object(check.sys, "version_info", (3, 14, 0)),
              patch.object(check.sys, "version", "3.14.0"),
              patch.object(check.shutil, "which", return_value=None),
              self.assertLogs(check.LOGGER, level="ERROR") as logs):
            self.assertEqual(check.main(), 1)
        messages = "\n".join(logs.output)
        for expected in ("需要 Python 3.12", "未找到项目的 FFmpeg", "未在 PATH 中找到 Git", "0/3"):
            self.assertIn(expected, messages)

    def test_failed_project_tool_reports_path_and_error(self):
        with TemporaryDirectory() as directory:
            project = Path(directory).resolve() / SAMPLE["project_directory"]
            ffmpeg = project / "bin" / "ffmpeg.exe"
            ffmpeg.parent.mkdir(parents=True)
            ffmpeg.touch()
            failure = subprocess.CalledProcessError(2, [str(ffmpeg), "-version"], stderr=SAMPLE["ffmpeg_error"])
            with (patch.object(check, "get_paths", return_value=AppPaths(project)),
                  patch.object(check.subprocess, "run", side_effect=failure),
                  self.assertLogs(check.LOGGER, level="ERROR") as logs):
                self.assertFalse(check.check_ffmpeg())
            self.assertIn(str(ffmpeg), logs.output[0])
            self.assertIn(SAMPLE["ffmpeg_error"], logs.output[0])
