import json
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
FILES = ("data/pending_news.json", "data/breaking_news.json")


def load_list(relative_path):
    path = ROOT / relative_path
    with path.open("r", encoding="utf-8") as stream:
        value = json.load(stream)
    if not isinstance(value, list):
        raise ValueError(f"{relative_path}: root must be a JSON array")
    return value


def valid_http_url(value):
    parsed = urlparse(str(value or ""))
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def validate_news(items, relative_path, require_status=False):
    seen_ids = set()
    missing_images = 0
    for index, item in enumerate(items):
        label = f"{relative_path}[{index}]"
        if not isinstance(item, dict):
            raise ValueError(f"{label}: news item must be an object")
        required_fields = ("id", "title", "link") if require_status else ("title", "link")
        for field in required_fields:
            if not str(item.get(field) or "").strip():
                raise ValueError(f"{label}: missing {field}")
        if not valid_http_url(item["link"]):
            raise ValueError(f"{label}: invalid article URL")
        image = str(item.get("image_url") or "").strip()
        if image and not valid_http_url(image):
            raise ValueError(f"{label}: invalid image URL")
        if not image:
            missing_images += 1
        if require_status and not str(item.get("status") or "").strip():
            raise ValueError(f"{label}: missing publication status")
        item_id = str(item.get("id") or "").strip()
        if item_id:
            if item_id in seen_ids:
                raise ValueError(f"{label}: duplicate news id {item_id}")
            seen_ids.add(item_id)
    print(
        f"OK {relative_path}: {len(items)} records; "
        f"{missing_images} without source image (frontend fallback required)"
    )


def main():
    pending = load_list(FILES[0])
    breaking = load_list(FILES[1])
    validate_news(pending, FILES[0], require_status=True)
    validate_news(breaking, FILES[1])
    approved = sum(1 for item in pending if item.get("status") == "approved")
    categories = len({str(item.get("category") or "") for item in pending})
    if not pending:
        raise ValueError("No news records found")
    print(f"Health: {approved} approved stories across {categories} categories")


if __name__ == "__main__":
    main()
