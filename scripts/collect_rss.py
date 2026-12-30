from urllib.parse import urljoin
from urllib.request import Request, urlopen
from html import unescape
import json
import os
import hashlib
import feedparser
import re
from datetime import datetime, timezone, timedelta
from urllib.parse import urlparse

CONFIG = "config/feeds.json"
OUTPUT = "data/pending_news.json"

os.makedirs("data", exist_ok=True)

def valid_image(url):
    if not url:
        return ""
    try:
        p = urlparse(url)
        if p.scheme in ("http", "https") and p.netloc:
            return url
    except Exception:
        pass
    return ""

def get_image(entry):
    for key in ("media_content", "media_thumbnail"):
        for media in entry.get(key, []) or []:
            url = valid_image(media.get("url"))
            if url:
                return url

    for enclosure in entry.get("enclosures", []) or []:
        url = valid_image(
            enclosure.get("href") or enclosure.get("url")
        )
        if url:
            return url

    html = entry.get("summary", "") or ""
    match = re.search(
        r'<img[^>]+src=["\']([^"\']+)["\']',
        html,
        re.I
    )
    if match:
        return valid_image(match.group(1))

    return ""

def get_category(title, default):
    title = title.lower()

    rules = {
        "Araban": ["araban"],
        "Şehitkâmil": ["şehitkâmil", "şehitkamil"],
        "Şahinbey": ["şahinbey"],
        "Spor": ["spor", "futbol", "maç", "transfer"],
        "Ekonomi": ["ekonomi", "sanayi", "ticaret", "ihracat"],
        "Siyaset": ["siyaset", "parti", "milletvekili", "bakan"]
    }

    for category, words in rules.items():
        if any(word in title for word in words):
            return category

    return default or "Gaziantep"

with open(CONFIG, "r", encoding="utf-8") as file:
    config = json.load(file)

feeds = config.get("beslemeler", [])

if os.path.exists(OUTPUT):
    with open(OUTPUT, "r", encoding="utf-8") as file:
        news = json.load(file)
else:
    news = []

known = {item["id"]: item for item in news if item.get("id")}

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

                published = entry.get("published_parsed") or entry.get("updated_parsed")

                if published:
                    published_at = datetime(*published[:6], tzinfo=timezone.utc)
                    if published_at < datetime.now(timezone.utc) - timedelta(days=7):
                        continue

                news_id = hashlib.sha256(
                    link.encode("utf-8")
                ).hexdigest()[:16]

                image = get_image(entry)
                category = get_category(
                    title,
                    source.get("category", "Gaziantep")
                )

                if news_id in known:
                    item = known[news_id]

                    if image and not item.get("image_url"):
                        item["image_url"] = image

                    continue

                item = {
                    "id": news_id,
                    "title": title,
                    "link": link,
                    "source": source.get("name", "RSS"),
                    "category": category,
                    "image_url": image,
                    "date": entry.get("published", ""),
                    "status": "approved",
                    "collected_at": datetime.now(
                        timezone.utc
                    ).isoformat()
                }

                news.append(item)
                known[news_id] = item

        except Exception as error:
            print("Kaynak okunamadı:", url, error)
with open(OUTPUT, "w", encoding="utf-8") as file:
    json.dump(news, file, ensure_ascii=False, indent=2)


