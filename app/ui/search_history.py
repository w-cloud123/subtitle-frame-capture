import json
from pathlib import Path
from tempfile import NamedTemporaryFile


HISTORY_LIMIT = 20


def read_history(path):
    try:
        with path.open(encoding="utf-8") as source:
            items = json.load(source)
    except FileNotFoundError:
        return []
    if not isinstance(items, list) or any(
        not isinstance(item, dict) or not isinstance(item.get("query"), str)
        or not item["query"].strip()
        or any(field not in item or (item[field] is not None and not isinstance(item[field], str))
               for field in ("work", "episode"))
        for item in items
    ):
        raise ValueError("搜索历史文件格式无效。")
    return items[:HISTORY_LIMIT]


def record_search(path, query, work, episode):
    entry = {"query": query, "work": work, "episode": episode}
    items = [entry] + [item for item in read_history(path) if item != entry]
    target = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    staged = Path(target.name)
    try:
        with target:
            json.dump(items[:HISTORY_LIMIT], target, ensure_ascii=False)
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)
