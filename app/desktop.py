import ctypes
import logging

from app.core.paths import get_paths


def main():
    try:
        data = get_paths().prepare_data_dir()
        logging.basicConfig(filename=data / "desktop.log", encoding="utf-8",
                            level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
        from app.ui.__main__ import main as open_window
        if open_window() == 0:
            return 0
        message = "请安装 Microsoft Edge WebView2 Runtime 后重新打开。"
    except (ImportError, OSError, RuntimeError) as error:
        logging.exception("桌面入口启动失败")
        message = f"无法启动台词检索。请检查程序目录的写入权限、目录包是否完整及 WebView2 运行环境。\n{error}"
    ctypes.windll.user32.MessageBoxW(None, message, "台词检索", 0x10)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
