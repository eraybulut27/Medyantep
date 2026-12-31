import json
import os
from pathlib import Path
from urllib.parse import urlparse

path = Path("data/ads.json")
data = {"wide": {"enabled": False}, "sidebar": {"enabled": False}}
if path.exists():
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            data.update(loaded)
    except (json.JSONDecodeError, OSError):
        raise SystemExit("data/ads.json okunamadı; dosya bozuk olabilir.")

placement = os.environ.get("AD_PLACEMENT", "").strip()
if placement not in ("wide", "sidebar"):
    raise SystemExit("Geçersiz reklam alanı.")

def https_url(value, required=False):
    value = (value or "").strip()
    if not value:
        if required:
            raise SystemExit("Reklam görseli için HTTPS bağlantısı gerekli.")
        return ""
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.netloc:
        raise SystemExit("Yalnızca geçerli HTTPS bağlantıları kabul edilir.")
    return value

enabled = os.environ.get("AD_ENABLED", "no").strip().lower() == "yes"
image_url = https_url(os.environ.get("AD_IMAGE_URL", ""), required=enabled)
target_url = https_url(os.environ.get("AD_TARGET_URL", ""), required=False)
if enabled and not target_url:
    raise SystemExit("Yayınlanacak reklam için hedef bağlantı gerekli.")

data[placement] = {
    "enabled": enabled,
    "advertiser": os.environ.get("ADVERTISER", "").strip()[:100],
    "image_url": image_url,
    "target_url": target_url,
}
path.parent.mkdir(parents=True, exist_ok=True)
path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(f"{placement} reklam alanı güncellendi. Yayında: {enabled}")
