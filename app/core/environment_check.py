import logging
import shutil
import subprocess
import sys


from app.core.paths import get_paths


LOGGER = logging.getLogger(__name__)


def check_python():
    version = sys.version.split()[0]
    if sys.version_info[:2] != (3, 12):
        LOGGER.error("需要 Python 3.12，当前是 %s（%s）。请用项目的 Python 3.12 虚拟环境运行。", version, sys.executable)
        return False
    LOGGER.info("Python %s（%s）", version, sys.executable)
    return True


def check_tool(name, executable, version_flag):
    command = [str(executable), version_flag]
    try:
        result = subprocess.run(
            command, check=True, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=10,
        )
    except subprocess.CalledProcessError as error:
        detail = (error.stderr or error.stdout or "无输出").strip()
        LOGGER.error("%s 检查失败（%s %s，退出码 %s）：%s", name, executable, version_flag, error.returncode, detail)
        return False
    except (OSError, subprocess.TimeoutExpired) as error:
        LOGGER.error("%s 检查失败（%s %s）：%s", name, executable, version_flag, error)
        return False

    lines = result.stdout.strip().splitlines()
    if not lines:
        LOGGER.error("%s 没有输出版本（%s %s）。", name, executable, version_flag)
        return False
    LOGGER.info("%s（%s）", lines[0], executable)
    return True


def check_ffmpeg():
    bundled = get_paths().ffmpeg
    if not bundled.is_file():
        LOGGER.error("未找到项目的 FFmpeg。请将 ffmpeg.exe 放到此位置：%s", bundled)
        return False
    return check_tool("FFmpeg", bundled, "-version")


def check_git():
    executable = shutil.which("git")
    if executable is None:
        LOGGER.error("未在 PATH 中找到 Git。请检查 Git 安装和 PATH 设置。")
        return False
    return check_tool("Git", executable, "--version")


def main():
    checks = (check_python(), check_ffmpeg(), check_git())
    if all(checks):
        LOGGER.info("环境检查通过（3/3）。")
        return 0
    LOGGER.error("环境检查通过 %s/3 项。", sum(checks))
    return 1


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    raise SystemExit(main())
