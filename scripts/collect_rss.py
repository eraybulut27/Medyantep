
import json
import os
import hashlib
import feedparser
from datetime import datetime, timezone

CONFIG = "config/feeds.json"
OUTPUT = "data/pending_news.json"

os.makedirs("data", exist_ok=True)

with open(CONFIG, "r", encoding="utf-8") as file:
    config = json.load(file)

feeds = config.get("beslemeler", [])

if not feeds:
    print("Henüz haber kaynağı eklenmedi.")
    exit(0)

if os.path.exists(OUTPUT):
    with open(OUTPUT, "r", encoding="utf-8") as file:
        news = json.load(file)
else:
    news = []

known = {item["id"] for item in news}

for source in feeds:
    url = source.get("url", "")
    if not url:
        continue

    try:
        feed = feedparser.parse(url)

        for entry in feed.entries:
            link = entry.get("link", "")
            title = entry.get("title", "")

            if not link or not title:
                continue

            news_id = hashlib.sha256(
                link.encode("utf-8")
            ).hexdigest()[:16]

            if news_id in known:
                continue

            news.append({
                "id": news_id,
                "title": title,
                "link": link,
                "source": source.get("name", "RSS"),
                "category": source.get("category", "Gaziantep"),
                "date": entry.get("published", ""),
                "status": "pending",
                "collected_at": datetime.now(
                    timezone.utc
                ).isoformat()
            })

            known.add(news_id)

    except Exception as error:
        print("Kaynak okunamadı:", url, error)

with open(OUTPUT, "w", encoding="utf-8") as file:
    json.dump(news, file, ensure_ascii=False, indent=2)

print("Toplanan haber sayısı:", len(news))

