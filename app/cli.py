import argparse
import logging
import sys

from app.core import screenshots, subtitle_baseline, vector_index


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    commands = {
        "ocr": subtitle_baseline.main,
        "index": vector_index.main,
        "screenshots": screenshots.main,
    }
    parser = argparse.ArgumentParser(description="本地硬字幕识别、检索和截图。")
    parser.add_argument("command", choices=commands)
    if not argv:
        parser.print_help()
        return 0
    args = parser.parse_args(argv[:1])
    return commands[args.command](argv[1:])


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    raise SystemExit(main())
