import logging
from pathlib import Path

import webview

from app.core.paths import get_paths
from .search_api import SearchApi


LOGGER = logging.getLogger(__name__)


def main():
    from webview.platforms import winforms

    if winforms.renderer != "edgechromium":
        LOGGER.error("桌面检索需要 Microsoft Edge WebView2 Runtime。安装后请重新启动。")
        return 1
    paths = get_paths()
    page = Path(__file__).resolve().parent / "assets" / "index.html"
    webview.create_window(
        "台词检索", str(page), js_api=SearchApi(paths),
        width=1080, height=760, min_size=(650, 480), background_color="#10131b",
    )
    webview.start(gui="edgechromium", http_server=True)
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    raise SystemExit(main())
