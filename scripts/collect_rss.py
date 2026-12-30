
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen
from html import unescape
from datetime import datetime, timezone, timedelta
import json
import os
import hashlib
import feedparser
import re

CONFIG = "config/feeds.json"
OUTPUT = "data/pending_news.json"

os.makedirs("data", exist_ok=True)


def valid_image(url):
    if not url:
        return ""

    try:
        parsed = urlparse(url)
        if parsed.scheme in ("http", "https") and parsed.netloc:
            return url
    except Exception:
        pass

    return ""


def get_page_image(link):
    link = valid_image(link)
    if not link:
        return ""

    try:
        request = Request(
            link,
            headers={"User-Agent": "Mozilla/5.0"}
        )

        with urlopen(request, timeout=8) as response:
            page_url = response.geturl()
            page = response.read(1500000).decode(
                "utf-8", errors="replace"
            )

        tags = re.findall(r"<meta\b[^>]*>", page, re.I)

        for tag in tags:
            prop = re.search(
                r"""(?:property|name)\s*=\s*["'](?:og:image|og:image:url|twitter:image)["']""",
                tag, re.I
            )

            match = re.search(
                r"""content\s*=\s*["']([^"']+)["']""",
                tag, re.I
            )

            if prop and match:
                image = valid_image(
                    urljoin(page_url, unescape(match.group(1)))
                )

                if image:
                    return image

    except Exception as error:
        print("Görsel alınamadı:", error)

    return ""


def get_image(entry):
    for key in ("media_content", "media_thumbnail"):
        for media in entry.get(key, []) or []:
            image = valid_image(media.get("url"))
            if image:
                return image

    for enclosure in entry.get("enclosures", []) or []:
        image = valid_image(
            enclosure.get("href") or enclosure.get("url")
        )
        if image:
            return image

    html_parts = [
        entry.get("summary", "") or "",
        entry.get("description", "") or ""
    ]

    for block in entry.get("content", []) or []:
        html_parts.append(block.get("value", "") or "")

    for html_text in html_parts:
        match = re.search(
            r"""<img[^>]+src=["']([^"']+)["']""",
            html_text, re.I
        )

        if match:
            image = valid_image(match.group(1))
            if image:
                return image

    return get_page_image(entry.get("link", ""))


DISTRICTS = {
    "Araban": ["araban"],
    "Şahinbey": ["şahinbey"],
    "Şehitkâmil": ["şehitkamil", "şehitkâmil"],
    "Nizip": ["nizip"],
    "İslahiye": ["islahiye"],
    "Nurdağı": ["nurdağı", "nurdagi"],
    "Oğuzeli": ["oğuzeli", "oguzeli"],
    "Yavuzeli": ["yavuzeli"],
    "Karkamış": ["karkamış", "karkamis"]
}


def get_district(title, default=""):
    title = str(title or "").casefold()

    for district, words in DISTRICTS.items():
        if any(word in title for word in words):
            return district

    default = str(default or "").casefold()

    for district in DISTRICTS:
        if default == district.casefold():
            return district

    return ""


def get_category(title, default=""):
    title = str(title or "").casefold()

    rules = {
        "Spor": [
            "spor", "futbol", "maç", "transfer",
            "gaziantep fk", "basketbol", "şampiyon"
        ],
        "Asayiş": [
            "kaza", "tutuklandı", "gözaltı",
            "operasyon", "yangın", "hırsızlık",
            "polis", "jandarma", "firari"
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

    allowed = [
        "Gaziantep", "Asayiş", "Siyaset",
        "Ekonomi", "Spor", "Eğitim",
        "Kültür-Sanat", "Türkiye", "Dünya"
    ]

    if default in allowed:
        return default

    return "Gaziantep"


def main():

    with open(CONFIG, "r", encoding="utf-8") as file:
        config = json.load(file)

    feeds = config.get("beslemeler", [])

    if os.path.exists(OUTPUT):
        with open(OUTPUT, "r", encoding="utf-8") as file:
            news = json.load(file)
    else:
        news = []

    known = {
        item["id"]: item
        for item in news
        if item.get("id")
    }

    for item in news:
        item["category"] = get_category(
            item.get("title", ""),
            item.get("category", "Gaziantep")
        )

        item["district"] = get_district(
            item.get("title", ""),
            item.get("district", "")
        )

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
                        datetime.now(timezone.utc)
                        - timedelta(days=7)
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
                    "district": get_district(title),
                    "image_url": image,
                    "date": entry.get("published", ""),
                    "status": "approved",
                    "collected_at": datetime.now(
                        timezone.utc
                    ).isoformat()
                }

                news.append(item)
                known[news_id] = item

                print("HABER:", title)
                print("GÖRSEL:", image or "BULUNAMADI")

        except Exception as error:
            print("Kaynak okunamadı:", url, error)

    with open(OUTPUT, "w", encoding="utf-8") as file:
        json.dump(
            news,
            file,
            ensure_ascii=False,
            indent=2
        )

    print("Toplam haber:", len(news))
    print("Haber toplama tamamlandı.")


if __name__ == "__main__":
    main()



