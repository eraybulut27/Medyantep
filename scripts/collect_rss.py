import hashlib
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from html import unescape
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen

import feedparser

CONFIG = "config/feeds.json"
OUTPUT = "data/pending_news.json"
MAX_AGE_DAYS = 7
MAX_ARTICLE_IMAGE_LOOKUPS = 20
USER_AGENT = "Mozilla/5.0 (compatible; MedyantepNewsBot/1.0)"


def clean(value):
    value = unescape(str(value or ""))
    value = re.sub(r"<[^>]+>", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def valid_url(value):
    try:
        parsed = urlparse(str(value or "").strip())
        if parsed.scheme in ("http", "https") and parsed.netloc:
            return parsed.geturl()
    except Exception:
        pass
    return ""


def fetch_url(url, timeout=15, limit=2_000_000):
    request = Request(url, headers={"User-Agent": USER_AGENT})
    with urlopen(request, timeout=timeout) as response:
        return response.read(limit), response.geturl()


def read_existing_news():
    if not os.path.exists(OUTPUT):
        return []

    try:
        with open(OUTPUT, "r", encoding="utf-8") as file:
            raw = file.read().strip()

        if not raw:
            print("UYARI: Haber dosyasi bos; yeni haberlerle olusturulacak.")
            return []

        data = json.loads(raw)
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]

        print("UYARI: Haber dosyasi liste biciminde degil; yeni liste olusturulacak.")
    except (OSError, json.JSONDecodeError) as error:
        print("UYARI: Mevcut haber dosyasi okunamadi:", error)

    return []


def get_image(entry, article_url):
    for key in ("media_content", "media_thumbnail"):
        for media in entry.get(key, []) or []:
            image = valid_url(media.get("url"))
            if image:
                return image

    for enclosure in entry.get("enclosures", []) or []:
        image = valid_url(enclosure.get("href") or enclosure.get("url"))
        if image:
            return image

    html_parts = [entry.get("summary", "")]
    html_parts.extend(x.get("value", "") for x in entry.get("content", []) or [])

    for html in html_parts:
        match = re.search(r"""<img[^>]+src=["']([^"']+)""", html, re.I)
        if match:
            image = valid_url(urljoin(article_url, unescape(match.group(1))))
            if image:
                return image

    return ""


def get_article_image(article_url):
    try:
        raw, final_url = fetch_url(article_url, timeout=6, limit=900_000)
        page = raw.decode("utf-8", errors="replace")
        patterns = [
            r"""<meta[^>]+property=["']og:image["'][^>]+content=["']([^"']+)""",
            r"""<meta[^>]+content=["']([^"']+)["'][^>]+property=["']og:image["']""",
            r"""<meta[^>]+name=["']twitter:image["'][^>]+content=["']([^"']+)"""
        ]
        for pattern in patterns:
            match = re.search(pattern, page, re.I)
            if match:
                image = valid_url(urljoin(final_url, unescape(match.group(1))))
                if image:
                    return image
    except Exception as error:
        print("Gorsel alinamadi:", str(error)[:160])

    return ""


def get_category(title, default="Gaziantep"):
    title = clean(title).casefold()
    rules = {
        "Spor": ["spor", "futbol", "maç", "transfer", "gaziantep fk", "basketbol"],
        "Asayiş": ["kaza", "tutuklandı", "gözaltı", "operasyon", "yangın", "hırsızlık", "polis", "jandarma"],
        "Siyaset": ["siyaset", "parti", "milletvekili", "belediye başkanı", "seçim", "istifa"],
        "Ekonomi": ["ekonomi", "sanayi", "ticaret", "ihracat", "enflasyon", "yatırım"],
        "Eğitim": ["eğitim", "okul", "üniversite", "öğrenci", "öğretmen", "sınav"],
        "Kültür-Sanat": ["kültür", "sanat", "festival", "konser", "tiyatro", "müze"],
        "Dünya": ["israil", "filistin", "ukrayna", "rusya", "abd", "avrupa"],
        "Türkiye": ["tbmm", "cumhurbaşkanı", "bakanlık", "yargıtay"]
    }
    for category, words in rules.items():
        if any(word in title for word in words):
            return category
    return clean(default) or "Gaziantep"


def get_district(title, default=""):
    title = clean(title).casefold()
    districts = [
        "şahinbey", "şehitkamil", "araban", "islahiye",
        "nizip", "oğuzeli", "nurdağı", "karkamış", "yavuzeli"
    ]
    for district in districts:
        if district in title:
            return district.title()
    return clean(default)


def get_published_time(entry):
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if parsed:
        try:
            return datetime(*parsed[:6], tzinfo=timezone.utc)
        except (TypeError, ValueError):
            pass
    return None


def load_feeds():
    with open(CONFIG, "r", encoding="utf-8") as file:
        config = json.load(file)

    feeds = config.get("beslemeler", config.get("feeds", []))
    if isinstance(feeds, dict):
        feeds = list(feeds.values())
    if not isinstance(feeds, list):
        raise ValueError("feeds.json icindeki beslemeler liste olmali.")

    return [item for item in feeds if isinstance(item, dict)]


def main():
    os.makedirs("data", exist_ok=True)

    if not os.path.exists(CONFIG):
        raise FileNotFoundError("RSS ayar dosyasi bulunamadi: " + CONFIG)

    news = read_existing_news()
    known = {str(item.get("id")): item for item in news if item.get("id")}
    feeds = load_feeds()

    if not feeds:
        raise RuntimeError("RSS kaynak listesi bos. Haber dosyasi degistirilmedi.")

    cutoff = datetime.now(timezone.utc) - timedelta(days=MAX_AGE_DAYS)
    added = 0
    updated = 0
    successful_feeds = 0
    failed_feeds = 0
    total_entries = 0
    image_lookups = 0

    print("RSS kaynak sayisi:", len(feeds))
    print("Mevcut haber sayisi:", len(news))

    for source in feeds:
        name = clean(source.get("name")) or "RSS"
        feed_url = valid_url(source.get("url"))

        if not feed_url:
            print("ATLANDI: Gecersiz RSS adresi:", name)
            failed_feeds += 1
            continue

        try:
            raw, _ = fetch_url(feed_url, timeout=18, limit=3_000_000)
            feed = feedparser.parse(raw)

            if feed.bozo and not feed.entries:
                raise ValueError(str(feed.bozo_exception))

            successful_feeds += 1
            entries = feed.entries or []
            total_entries += len(entries)
            source_added = 0

            for entry in entries:
                title = clean(entry.get("title"))
                link = valid_url(entry.get("link"))
                if not title or not link:
                    continue

                published = get_published_time(entry)
                if published and published < cutoff:
                    continue

                                news_id = hashlib.sha256(link.encode("utf-8")).hexdigest()[:20]

                is_google_news = urlparse(link).netloc.lower() in {
                    "news.google.com", "www.news.google.com"
                }

                article_image_url = ""

                if is_google_news and image_lookups < MAX_ARTICLE_IMAGE_LOOKUPS:
                    article_image_url = get_article_image(link)
                    image_lookups += 1
                    time.sleep(0.15)

                image_url = article_image_url

                if not image_url and not is_google_news:
                    image_url = get_image(entry, link)

                if news_id in known:
                    old = known[news_id]
                    changed = False

                    if article_image_url and article_image_url != old.get("image_url"):
                        old["image_url"] = article_image_url
                        changed = True

                    elif image_url and not old.get("image_url"):
                        old["image_url"] = image_url
                        changed = True
                    district = get_district(title, source.get("district", ""))
                    if district and not old.get("district"):
                        old["district"] = district
                        changed = True
                    if changed:
                        old["updated_at"] = datetime.now(timezone.utc).isoformat()
                        updated += 1
                    continue

                item = {
                    "id": news_id,
                    "title": title,
                    "link": link,
                    "source": name,
                    "category": get_category(title, source.get("category", "Gaziantep")),
                    "district": get_district(title, source.get("district", "")),
                    "image_url": image_url,
                    "date": entry.get("published") or entry.get("updated") or "",
                    "status": "pending",
                    "collected_at": datetime.now(timezone.utc).isoformat()
                }
                news.append(item)
                known[news_id] = item
                added += 1
                source_added += 1

            print("KAYNAK:", name, "| RSS kaydi:", len(entries), "| yeni haber:", source_added)

        except Exception as error:
            failed_feeds += 1
            print("RSS KAYNAGI HATASI:", name, "|", str(error)[:220])

    if successful_feeds == 0:
        raise RuntimeError("Hicbir RSS kaynagi okunamadi. Mevcut haber dosyasi korunuyor.")

    temp_path = OUTPUT + ".tmp"
    with open(temp_path, "w", encoding="utf-8") as file:
        json.dump(news, file, ensure_ascii=False, indent=2)
        file.write("\n")
    os.replace(temp_path, OUTPUT)

    print("RSS kaydi:", total_entries)
    print("Yeni haber:", added)
    print("Guncellenen kayit:", updated)
    print("Basarili kaynak:", successful_feeds)
    print("Hatali kaynak:", failed_feeds)
    print("Toplam haber:", len(news))
    print("CIKTI:", OUTPUT)


if __name__ == "__main__":
    main()
