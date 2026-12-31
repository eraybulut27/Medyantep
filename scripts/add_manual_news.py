import json
import os
import re
import sys
from datetime import datetime, timezone
from urllib.parse import urlparse

DATA_FILE = "data/pending_news.json"
with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as f:
    event = json.load(f)
issue = event.get("issue") or {}
labels = {str(x.get("name", "")).lower() for x in issue.get("labels", [])}
if "manual-news" not in labels:
    print("Manuel haber etiketi yok; işlem yapılmadı.")
    sys.exit(0)

body = str(issue.get("body") or "")
def field(name):
    pattern = r"(?im)^###\\s+" + re.escape(name) + r"\\s*\\n+(.*?)(?=\\n###\\s+|\\Z)"
    match = re.search(pattern, body, re.S)
    value = match.group(1).strip() if match else ""
    if value.lower() in {"_no response_", "n/a", "yok"}:
        return ""
    return value

category = field("Kategori")
spot = field("Haber spotu")
article = field("Haber metni")
image_url = field("Haber fotoğrafı bağlantısı")
source = field("Kaynak / Muhabir") or "Medyantep Editör"
if not category or not spot or not article:
    sys.exit("Kategori, haber spotu veya haber metni eksik.")

# Issue gövdesine eklenen GitHub görselini de bul.
if not image_url:
    match = re.search(r"!\\[[^]]*\\]\\((https://[^)]+)\\)", body)
    if match:
        image_url = match.group(1).strip()
if image_url:
    parsed = urlparse(image_url)
    if parsed.scheme != "https" or not parsed.netloc:
        sys.exit("Görsel bağlantısı HTTPS olmalı.")

news_id = "manual-issue-" + str(issue.get("number"))
title = re.sub(r"^\\[EDITÖR\\]\\s*", "", str(issue.get("title") or "")).strip()
if not title or title == "[EDITÖR]":
    sys.exit("Haber başlığı eksik.")
now = datetime.now(timezone.utc).isoformat()
with open(DATA_FILE, encoding="utf-8") as f:
    news = json.load(f)
if not isinstance(news, list):
    sys.exit("Haber verisi liste biçiminde değil.")

existing = next((x for x in news if x.get("id") == news_id), None)
if existing:
    if existing.get("status") != "pending":
        print("Bu manuel haber daha önce karara bağlanmış; mevcut karar korundu.")
        sys.exit(0)
    existing.update({"title": title, "category": category, "district": "Araban" if category == "Araban" else "",
                     "summary": spot, "description": article, "content": article,
                     "image_url": image_url, "source": source, "link": issue.get("html_url", ""),
                     "updated_at": now})
else:
    news.insert(0, {"id": news_id, "title": title, "category": category,
                    "district": "Araban" if category == "Araban" else "",
                    "summary": spot, "description": article, "content": article,
                    "image_url": image_url, "source": source,
                    "link": issue.get("html_url", ""), "date": now,
                    "collected_at": now, "status": "pending", "manual": True})
with open(DATA_FILE, "w", encoding="utf-8") as f:
    json.dump(news, f, ensure_ascii=False, indent=2)
    f.write("\\n")
print("Manuel haber onay kuyruğuna kaydedildi:", news_id)
