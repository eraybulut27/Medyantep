
import os
import re
import json
import hashlib
import feedparser

from datetime import datetime, timezone, timedelta
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen
from html import unescape


CONFIG = "config/feeds.json"
OUTPUT = "data/pending_news.json"

os.makedirs("data", exist_ok=True)


def clean(text):
    text = unescape(str(text or ""))
    return re.sub(r"\s+", " ", text).strip()


def valid_url(url):
    try:
        parsed = urlparse(str(url or ""))
        if parsed.scheme in ("http", "https") and parsed.netloc:
            return url
    except Exception:
        pass
    return ""


def get_image(entry):
    for key in ("media_content", "media_thumbnail"):
        for media in entry.get(key, []) or []:
            image = valid_url(media.get("url"))
            if image:
                return image

    for enclosure in entry.get("enclosures", []) or []:
        image = valid_url(enclosure.get("href") or enclosure.get("url"))
        if image:
            return image

    for content in entry.get("content", []) or []:
        html = content.get("value", "")
        match = re.search(
            r'<img[^>]+src=["\']([^"\']+)',
            html,
            re.I
        )
        if match:
            return valid_url(match.group(1))

    link = valid_url(entry.get("link"))
    if not link:
        return ""

    try:
        request = Request(
            link,
            headers={"User-Agent": "Mozilla/5.0"}
        )

        with urlopen(request, timeout=8) as response:
            page = response.read(1500000).decode(
                "utf-8", errors="replace"
            )

        patterns = [
            r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)',
            r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']'
        ]

        for pattern in patterns:
            match = re.search(pattern, page, re.I)
            if match:
                image = valid_url(urljoin(link, match.group(1)))
                if image:
                    return image

    except Exception as error:
        print("Görsel alınamadı:", error)

    return ""


def get_category(title, default="Gaziantep"):
    title = clean(title).casefold()

    rules = {
        "Spor": [
            "spor", "futbol", "maç", "transfer",
            "gaziantep fk", "basketbol", "şampiyon"
        ],
        "Asayiş": [
            "kaza", "tutuklandı", "gözaltı",
            "operasyon", "yangın", "hırsızlık",
            "polis", "jandarma", "trafik"
        ],
        "Siyaset": [
            "siyaset", "parti", "milletvekili",
            "belediye başkanı", "seçim", "istifa"
        ],
        "Ekonomi": [
            "ekonomi", "sanayi", "ticaret",
            "ihracat", "enflasyon", "yatırım"
        ],
        "Eğitim": [
            "eğitim", "okul", "üniversite",
            "öğrenci", "öğretmen", "sınav"
        ],
        "Kültür-Sanat": [
            "kültür", "sanat", "festival",
            "konser", "tiyatro", "müze"
        ],
        "Dünya": [
            "israil", "filistin", "ukrayna",
            "rusya", "abd", "avrupa"
        ],
        "Türkiye": [
            "tbmm", "cumhurbaşkanı",
            "bakanlık", "yargıtay"
        ]
    }

    for category, words in rules.items():
        if any(word in title for word in words):
            return category

    return default or "Gaziantep"


def get_district(title, default=""):
    title = clean(title).casefold()

    districts = [
        "şahinbey", "şehitkamil", "araban",
        "islahiye", "nizip", "oğuzeli",
        "nurdağı", "karkamış", "yavuzeli"
    ]

    for district in districts:
        if district in title:
            return district.title()

    return default or ""


def main():
    if not os.path.exists(CONFIG):
        print("RSS ayar dosyası bulunamadı:", CONFIG)
        return

    with open(CONFIG, "r", encoding="utf-8") as file:
        config = json.load(file)

    feeds = config.get("beslemeler", config.get("feeds", []))

    if isinstance(feeds, dict):
        feeds = list(feeds.values())

    if os.path.exists(OUTPUT):
        with open(OUTPUT, "r", encoding="utf-8") as file:
            news = json.load(file)

        if not isinstance(news, list):
            news = []
    else:
        news = []

    known = {
        item.get("id"): item
        for item in news
        if item.get("id")
    }

    added = 0
    updated = 0

    for source in feeds:
        url = valid_url(source.get("url"))

        if not url:
            continue

        try:
            feed = feedparser.parse(url)

            for entry in feed.entries:
                link = valid_url(entry.get("link"))
                title = clean(entry.get("title"))

                if not link or not title:
                    continue

                published = (
                    entry.get("published_parsed")
                    or entry.get("updated_parsed")
                )

                if published:
                    published_at = datetime(
                        *published[:6],
                        tzinfo=timezone.utc
                    )

                    if published_at < (
                        datetime.now(timezone.utc) -
                        timedelta(days=7)
                    ):
                        continue

                news_id = hashlib.sha256(
                    link.encode("utf-8")
                ).hexdigest()[:16]

                image = get_image(entry)

                category = get_category(
                    title,
                    source.get("category", "Gaziantep")
                )

                district = get_district(
                    title,
                    source.get("district", "")
                )

                if news_id in known:
                    item = known[news_id]

                    if image and not item.get("image_url"):
                        item["image_url"] = image
                        updated += 1

                    if district and not item.get("district"):
                        item["district"] = district

                    continue

                item = {
                    "id": news_id,
                    "title": title,
                    "link": link,
                    "source": source.get("name", "RSS"),
                    "category": category,
                    "district": district,
                    "image_url": image,
                    "date": entry.get("published", ""),
                    "status": "approved",
                    "collected_at": datetime.now(
                        timezone.utc
                    ).isoformat()
                }

                news.append(item)
                known[news_id] = item
                added += 1

        except Exception as error:
            print("RSS kaynağı okunamadı:", url, error)

    with open(OUTPUT, "w", encoding="utf-8") as file:
        json.dump(
            news,
            file,
            ensure_ascii=False,
            indent=2
        )

    print("Yeni haber:", added)
    print("Güncellenen görsel:", updated)
    print("Toplam haber:", len(news))


if __name__ == "__main__":
    main()
