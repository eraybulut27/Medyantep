import hashlib
import json
from email.utils import parsedate_to_datetime
import os
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from html import unescape
from html.parser import HTMLParser
from urllib.parse import quote, urljoin, urlparse, urlencode
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import feedparser

CONFIG = "config/feeds.json"
OUTPUT = "data/pending_news.json"
ARCHIVE_OUTPUT = "data/news_archive.json"
MAX_AGE_DAYS = 7
# Her çalıştırmada daha geniş ama süre ve kaynak sınırlarına uygun görsel tamamlama.
MAX_IMAGE_LOOKUPS = 24
MAX_FALLBACK_LOOKUPS = 16
FEED_IMAGE_LOOKUP_LIMIT = 10
# Branch runs validate only; production data writes stay on main.
# The scheduled validation also syntax-checks the browser bundle and service worker.
# Bounded enrichment leaves time for RSS collection, validation, and safe publication.
USER_AGENT = "MedyantepBot/1.3 (news image lookup; contact: medyantep.com.tr)"
_FALLBACK_RATE_LIMITED = False
_OPENVERSE_RATE_LIMITED = False
_WIKIMEDIA_RATE_LIMITED = False


def clean(value):
    value = unescape(str(value or ""))
    value = re.sub(r"<[^>]+>", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def normalize_search_text(value):
    """Normalize Turkish accents for reliable entity-name matching."""
    normalized = unicodedata.normalize("NFKD", clean(value).casefold())
    return "".join(char for char in normalized if not unicodedata.combining(char))


def title_words(value):
    title = clean(value).lower().replace("’", "'").replace("‘", "'")
    title = re.sub(r"\s[-|–]\s[^-|–]+$", "", title)
    words = re.sub(r"[^a-z0-9çğıöşü]+", " ", title).split()
    ignored = {"gaziantep", "gaziantepte", "gaziantep'te", "son", "dakika", "haber", "haberi", "haberleri"}
    return {word for word in words if len(word) > 2 and word not in ignored}


def title_similarity(first, second):
    a = title_words(first)
    b = title_words(second)
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def breaking_importance(item):
    """Rank national headlines by editorial urgency, public impact and freshness."""
    title = clean(item.get("title")).casefold()
    score = 0
    urgent = ("son dakika", "flaş gelişme", "acil", "az önce", "son durum")
    high_impact = (
        "deprem", "afet", "salgın", "seferberlik", "olağanüstü hal",
        "cumhurbaşkanı", "bakanlar kurulu", "meclis", "yasa", "kararname",
        "merkez bankası", "faiz kararı", "enflasyon", "asgari ücret",
        "şehit", "terör saldırısı", "güvenlik", "kapatıldı", "istifa",
        "seçim", "savaş", "ateşkes", "patlama", "sel", "yangın"
    )
    important = ("açıklandı", "duyuruldu", "karar verildi", "yasak", "uyarı", "kritik", "türkiye")
    if any(term in title for term in urgent):
        score += 100
    if any(term in title for term in high_impact):
        score += 35
    if any(term in title for term in important):
        score += 10
    try:
        stamp = float(item.get("timestamp") or 0)
        age_hours = max(0.0, (datetime.now(timezone.utc).timestamp() - stamp) / 3600) if stamp else 24.0
    except (TypeError, ValueError):
        age_hours = 24.0
    score += max(0, 30 - int(age_hours * 2))
    source = clean(item.get("source")).casefold()
    if any(name in source for name in ("trt", "anadolu ajansı", "ntv")):
        score += 4
    return score


def deduplicate_news(items):
    # Benzer basliklari tek haberde birlestirirken farkli RSS kaynaklarindaki
    # gorunme sayisini sakla. Bu sosyal medya yorum sayisi degil, kaynak kapsami.
    ordered = sorted(items, key=lambda item: str(item.get("collected_at") or item.get("date") or ""), reverse=True)
    unique = []
    for item in ordered:
        duplicate = None
        for existing in unique:
            same_source = clean(item.get("source")).casefold() == clean(existing.get("source")).casefold()
            threshold = 0.40 if same_source else 0.88
            if title_similarity(item.get("title"), existing.get("title")) >= threshold:
                duplicate = existing
                break
        item_sources = item.get("trend_sources") or ([clean(item.get("source"))] if clean(item.get("source")) else [])
        if duplicate:
            combined = list(dict.fromkeys((duplicate.get("trend_sources") or ([clean(duplicate.get("source"))] if clean(duplicate.get("source")) else [])) + item_sources))
            duplicate["trend_sources"] = combined
            duplicate["trend_score"] = len(combined)
        else:
            item["trend_sources"] = list(dict.fromkeys(item_sources))
            item["trend_score"] = len(item["trend_sources"])
            unique.append(item)
    return unique



    # En yeni kaydi koru; ayni kaynaktaki yakin basliklari ve farkli
    # kaynaklardaki neredeyse ayni basliklari tek habere indir.
    ordered = sorted(
        items,
        key=lambda item: str(item.get("collected_at") or item.get("date") or ""),
        reverse=True
    )
    unique = []
    for item in ordered:
        source = clean(item.get("source")).casefold()
        duplicate = False
        for existing in unique:
            same_source = source == clean(existing.get("source")).casefold()
            threshold = 0.40 if same_source else 0.88
            if title_similarity(item.get("title"), existing.get("title")) >= threshold:
                duplicate = True
                break
        if not duplicate:
            unique.append(item)
    return unique


def valid_url(value):
    try:
        parsed = urlparse(str(value or "").strip())
        if parsed.scheme in ("http", "https") and parsed.netloc:
            return parsed.geturl()
    except Exception:
        pass
    return ""


def fetch_url(url, timeout=15, limit=2_000_000):
    # URL'lerdeki Turkce karakterleri urllib icin percent-encode et.
    encoded_url = quote(url, safe=":/?#[]@!$&'()*+,;=%")
    request = Request(encoded_url, headers={"User-Agent": USER_AGENT})
    # DNS kaynakli gecici hatalarda kisa araliklarla yeniden dene.
    for attempt in range(3):
        try:
            with urlopen(request, timeout=timeout) as response:
                return response.read(limit), response.geturl()
        except URLError as error:
            reason = str(getattr(error, "reason", error)).lower()
            dns_error = any(term in reason for term in (
                "temporary failure in name resolution",
                "name or service not known",
                "nodename nor servname provided",
                "failed to resolve",
            ))
            if not dns_error or attempt == 2:
                raise
            wait = 2 * (attempt + 1)
            print("DNS gecici hatasi; yeniden denenecek:", urlparse(url).hostname, "|", wait, "sn")
            time.sleep(wait)

def usable_image_url(value):
    image = valid_url(value)
    if not image:
        return ""
    host = urlparse(image).netloc.lower()
    path = urlparse(image).path.lower()
    # Google News RSS proxy images are often the same generic thumbnail
    # for unrelated stories; do not publish them as article photographs.
    if host == "news.google.com":
        return ""
    # Yayincilarin genel paylasim karti, manifest ve logo gorsellerini
    # haber fotografi gibi gostermeyelim.
    if any(word in path for word in (
        "/logo", "/avatar", "/icon", "/sprite", "placeholder", "default-image",
        "manifest", "share-img", "og_image", "og-image", "favicon",
        "no-image", "noimage", "social-share"
    )):
        return ""
    return image


class ImageMetadataParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.images = []
        self._jsonld = False
        self._jsonld_chunks = []

    def handle_starttag(self, tag, attrs):
        attrs = {str(k).lower(): str(v or "") for k, v in attrs}
        tag = tag.lower()
        if tag == "script" and "ld+json" in attrs.get("type", "").lower():
            self._jsonld = True
            self._jsonld_chunks = []
        elif tag == "meta":
            key = (attrs.get("property") or attrs.get("name") or attrs.get("itemprop") or "").lower()
            if key in ("og:image", "og:image:url", "twitter:image", "twitter:image:src", "image"):
                self.images.append(attrs.get("content", ""))
        elif tag == "link" and "image_src" in attrs.get("rel", "").lower():
            self.images.append(attrs.get("href", ""))
        elif tag in ("img", "source"):
            for key in ("src", "data-src", "data-lazy-src", "data-original",
                        "data-original-src", "data-lazy", "data-image"):
                candidate = attrs.get(key, "")
                if candidate and attrs.get("width", "999") not in ("1", "0"):
                    self.images.append(candidate)
            # Lazy-loaded publishers often keep the real photo in srcset.
            for srcset in (attrs.get("srcset", ""), attrs.get("data-srcset", "")):
                if srcset:
                    for part in srcset.split(","):
                        candidate = part.strip().split(" ")[0]
                        if candidate:
                            self.images.append(candidate)

    def handle_data(self, data):
        if self._jsonld:
            self._jsonld_chunks.append(data)

    def handle_endtag(self, tag):
        if tag.lower() != "script" or not self._jsonld:
            return
        self._jsonld = False
        try:
            payload = json.loads("".join(self._jsonld_chunks))
        except (ValueError, TypeError):
            return

        def collect(value):
            if isinstance(value, dict):
                for key, child in value.items():
                    if str(key).lower() in ("image", "thumbnailurl", "contenturl"):
                        collect_image(child)
                    elif isinstance(child, (dict, list)):
                        collect(child)
            elif isinstance(value, list):
                for child in value:
                    collect(child)

        def collect_image(value):
            if isinstance(value, str):
                self.images.append(value)
            elif isinstance(value, dict):
                for key in ("url", "contentUrl", "@id"):
                    if value.get(key):
                        self.images.append(str(value[key]))
                if not any(value.get(key) for key in ("url", "contentUrl", "@id")):
                    collect(value)
            elif isinstance(value, list):
                for child in value:
                    collect_image(child)

        collect(payload)


def parse_news_datetime(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        try:
            parsed = parsedate_to_datetime(str(value))
        except (TypeError, ValueError, OverflowError):
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def read_json_list(path):
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as file:
            data = json.load(file)
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError) as error:
        print("UYARI: JSON dosyasi okunamadi:", path, error)
        return []


def write_json_atomic(path, data):
    temp_path = path + ".tmp"
    with open(temp_path, "w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=2)
        file.write("\n")
    os.replace(temp_path, path)


def read_existing_news():
    if not os.path.exists(OUTPUT):
        return []
    try:
        with open(OUTPUT, "r", encoding="utf-8") as file:
            data = json.load(file)
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
        print("UYARI: Haber dosyasi liste degil; bos liste kullaniliyor.")
    except (OSError, json.JSONDecodeError) as error:
        print("UYARI: Haber dosyasi okunamadi:", error)
    return []


def get_image(entry, article_url):
    # RSS 2.0 media:content / media:thumbnail and Media RSS groups.
    media_items = []
    for key in ("media_content", "media_thumbnail", "media_group"):
        value = entry.get(key, []) or []
        if isinstance(value, dict):
            value = [value]
        for item in value:
            if isinstance(item, dict):
                media_items.append(item)
                media_items.extend(x for x in (item.get("contents") or []) if isinstance(x, dict))
                media_items.extend(x for x in (item.get("thumbnails") or []) if isinstance(x, dict))

    for media in media_items:
        image = usable_image_url(media.get("url") or media.get("href"))
        mime = str(media.get("type", "")).lower()
        if image and (not mime or mime.startswith("image/")):
            return image

    # RSS enclosures and Atom links with rel=enclosure.
    link_items = list(entry.get("enclosures", []) or [])
    link_items.extend(x for x in (entry.get("links", []) or []) if isinstance(x, dict))
    for enclosure in link_items:
        rel = str(enclosure.get("rel", "enclosure")).lower()
        mime = str(enclosure.get("type", "")).lower()
        if rel not in ("enclosure", "") and not mime.startswith("image/"):
            continue
        image = usable_image_url(enclosure.get("href") or enclosure.get("url"))
        if image and (not mime or mime.startswith("image/")):
            return image

    # Some feeds expose a single image object rather than media_content.
    image_object = entry.get("image")
    if isinstance(image_object, dict):
        image = usable_image_url(image_object.get("href") or image_object.get("url"))
        if image:
            return image

    html_parts = [entry.get("summary", ""), entry.get("summary_detail", {}).get("value", "")]
    html_parts.extend(item.get("value", "") for item in entry.get("content", []) or [] if isinstance(item, dict))
    for html in html_parts:
        parser = ImageMetadataParser()
        try:
            parser.feed(str(html))
        except Exception:
            pass
        for candidate in parser.images:
            image = usable_image_url(urljoin(article_url, unescape(candidate)))
            if image:
                return image
    return ""


def get_video(entry):
    """RSS Media/enclosure alanlarindan dogrudan oynatilabilir video adresini al."""
    candidates = []
    for key in ("media_content", "media_group"):
        value = entry.get(key, []) or []
        if isinstance(value, dict):
            value = [value]
        for group in value:
            if isinstance(group, dict):
                candidates.append(group)
                candidates.extend(x for x in (group.get("contents") or []) if isinstance(x, dict))
    candidates.extend(x for x in (entry.get("enclosures", []) or []) if isinstance(x, dict))
    candidates.extend(x for x in (entry.get("links", []) or []) if isinstance(x, dict) and str(x.get("rel", "")).lower() == "enclosure")
    for media in candidates:
        mime = str(media.get("type", "")).lower()
        url = valid_url(media.get("url") or media.get("href"))
        if url and (mime.startswith("video/") or re.search(r"\.(mp4|webm|ogv)(?:$|[?#])", url, re.I)):
            return url
    return ""


def get_publisher_url(entry, article_url):
    # Google News RSS bazen haberin asil adresi yerine kendi yonlendirme
    # baglantisini verir. Feed icindeki source/alternate baglantilarindan
    # yayinci adresini bulabilirsek gorseli dogrudan o sayfadan al.
    candidates = []
    source = entry.get("source")
    if isinstance(source, dict):
        candidates.extend((source.get("href", ""), source.get("url", "")))
    for link_item in entry.get("links", []) or []:
        if isinstance(link_item, dict):
            rel = str(link_item.get("rel", "")).lower()
            href = link_item.get("href") or link_item.get("url") or ""
            host = (urlparse(valid_url(href)).hostname or "").lower()
            if href and rel in ("alternate", "") and host and not (
                host == "news.google.com" or host.endswith(".google.com")
            ):
                candidates.append(href)
    for candidate in candidates:
        publisher_url = valid_url(candidate)
        host = (urlparse(publisher_url).hostname or "").lower()
        if publisher_url and host and host != "news.google.com" and not host.endswith(".google.com"):
            return publisher_url
    return valid_url(article_url)


def decode_google_news_url(article_url):
    """Resolve current Google News RSS tokens to the publisher URL."""
    parsed = urlparse(valid_url(article_url))
    if (parsed.hostname or "").lower() != "news.google.com":
        return valid_url(article_url)
    match = re.search(r"/(?:rss/)?articles/([^/?]+)|/__i/rss/rd/articles/([^/?]+)", parsed.path)
    if not match:
        return valid_url(article_url)
    article_id = match.group(1) or match.group(2)
    page_url = "https://news.google.com/rss/articles/" + article_id
    try:
        raw, _ = fetch_url(page_url, timeout=15, limit=2_000_000)
        html = raw.decode("utf-8", errors="replace")
        signature = re.search(r'data-n-a-sg="([^"]+)"', html)
        timestamp = re.search(r'data-n-a-ts="([^"]+)"', html)
        if not signature or not timestamp:
            print("Google News URL cozumlenemedi: imza bulunamadi")
            return ""
        inner = json.dumps([
            "garturlreq",
            [["X", "X", ["X", "X"], None, None, 1, 1, "TR:tr", None, 1,
              None, None, None, None, None, 0, 1],
             "X", "X", 1, [1, 1, 1], 1, 1, None, 0, 0, None, 0],
            article_id, int(timestamp.group(1)), signature.group(1)
        ], separators=(",", ":"))
        body = urlencode({
            "f.req": json.dumps([[["Fbv4je", inner, None, "generic"]]], separators=(",", ":"))
        }).encode("utf-8")
        request = Request(
            "https://news.google.com/_/DotsSplashUi/data/batchexecute",
            data=body,
            headers={
                "User-Agent": USER_AGENT,
                "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
                "Referer": page_url,
            },
            method="POST",
        )
        with urlopen(request, timeout=20) as response:
            payload = response.read(2_000_000).decode("utf-8", errors="replace")
        for line in payload.splitlines():
            if not line.startswith("[["):
                continue
            try:
                rows = json.loads(line)
            except ValueError:
                continue
            for row in rows:
                if len(row) > 2 and row[1] == "Fbv4je" and isinstance(row[2], str):
                    resolved = json.loads(row[2])[1]
                    if valid_url(resolved):
                        print("Google News kaynak adresi çözüldü:", urlparse(resolved).hostname)
                        return resolved
        print("Google News URL cozumlenemedi: kaynak adresi yanitta yok")
    except Exception as error:
        print("Google News URL cozumleme hatasi:", str(error)[:160])
    return ""


def get_article_image(article_url):
    # Google News RSS uses signed tokens rather than ordinary HTTP redirects.
    # Resolve the publisher URL before reading its Open Graph image metadata.
    parsed = urlparse(valid_url(article_url))
    if (parsed.hostname or "").lower() == "news.google.com":
        article_url = decode_google_news_url(article_url)
        if not article_url:
            return ""
    # Some publishers rate-limit requests, so keep retries and request volume low.
    for attempt in range(2):
        try:
            raw, final_url = fetch_url(article_url, timeout=8, limit=3_000_000)
            final_host = (urlparse(final_url).hostname or "").lower()
            if final_host == "news.google.com" or final_host.endswith(".google.com"):
                print("Yayinci adresine yonlendirme tamamlanamadi:", final_host)
                return ""
            parser = ImageMetadataParser()
            parser.feed(raw.decode("utf-8", errors="replace"))
            for candidate in parser.images:
                image = usable_image_url(urljoin(final_url, unescape(candidate)))
                image_host = (urlparse(image).hostname or "").lower()
                if (image and image_host and
                        not any(word in image.lower() for word in ("logo", "avatar", "icon", "sprite"))):
                    return image
            return ""
        except HTTPError as error:
            if error.code == 429 and attempt == 0:
                print("Gorsel kaynagi istek siniri koydu; bekleniyor.")
                print("Gorsel kaynagi istek siniri koydu; tekrar denenmeyecek.")
                return ""
            print("Gorsel alinamadi:", str(error)[:140])
            return ""
        except Exception as error:
            print("Gorsel alinamadi:", str(error)[:140])
            return ""
    return ""


def get_fallback_image(title, category="Gaziantep", used_images=None):
    """Find a relevant CC0/public-domain image; stop immediately when API rate-limits us."""
    global _OPENVERSE_RATE_LIMITED
    if _OPENVERSE_RATE_LIMITED:
        return ""
    used_images = used_images or set()
    category_terms = {
        "Gaziantep": "Gaziantep Turkey city",
        "Araban": "Araban Gaziantep Turkey",
        "Spor": "football soccer stadium match",
        "Asayiş": "police emergency services",
        "Siyaset": "parliament political meeting government",
        "Ekonomi": "industry factory business economy",
        "Eğitim": "school university students classroom",
        "Kültür-Sanat": "culture art museum traditional art",
        "Sağlık": "hospital healthcare doctors",
        "Dünya": "international news world",
        "Türkiye": "Turkey government city",
        "Gaziantep": "Gaziantep city landmarks streets bazaar",
        "Araban": "Araban Gaziantep Turkey town agriculture",
    }
    words = [
        word for word in re.findall(r"[a-zA-Z0-9çğıöşüÇĞİÖŞÜ]+", clean(title))
        if len(word) > 3 and word.casefold() not in {
            "son", "dakika", "haber", "haberi", "haberleri"
        }
    ]
    title_lower = clean(title).casefold()
    semantic_terms = [
        (("gaziantep üniversitesi",), "Gaziantep University campus aerial view"),
        (("gaziantep fk",), "Gaziantep FK football club official crest"),
        (("baklava", "katmer", "lahmacun", "mutfak", "yemek"), "Gaziantep traditional food baklava restaurant"),
        (("zeugma", "mozaik", "arkeoloji", "müze"), "Zeugma mosaic museum ancient Roman mosaic"),
        (("fıstık", "antep fıstığı", "hasat", "çiftçi", "tarım"), "Antep pistachio agriculture harvest farmers"),
        (("gaziantep fk", "futbol", "maç", "stadyum", "transfer"), "Gaziantep football club stadium soccer match"),
        (("belediye", "başkan", "meclis", "ihale"), "Gaziantep municipality city hall council"),
        (("üniversite", "öğrenci", "okul", "eğitim", "öğretmen"), "Gaziantep university school students classroom"),
        (("hastane", "doktor", "sağlık", "ameliyat"), "Gaziantep hospital doctors healthcare"),
        (("yangın", "itfaiye"), "firefighters fire engine emergency"),
        (("kaza", "trafik", "yol"), "road traffic cars accident"),
        (("festival", "konser", "sergi", "kültür", "sanat"), "Gaziantep culture festival art event"),
        (("sanayi", "fabrika", "ihracat", "ekonomi"), "Gaziantep industry factory economy"),
        (("deprem", "artçı", "sarsıntı"), "earthquake seismology buildings"),
    ]
    semantic_query = next((query for keys, query in semantic_terms if any(key in title_lower for key in keys)), "")
    category_query = semantic_query or category_terms.get(category, "Turkey news")
    title_query = " ".join(words[:4])
    if "gaziantep üniversitesi" in title_lower:
        title_query = "Gaziantep University campus"
    elif "gaziantep fk" in title_lower:
        title_query = "Gaziantep FK football club"
    queries = []
    if title_query:
        queries.append(title_query)
    if category_query.casefold() not in title_query.casefold():
        queries.append(category_query)
    # A final broad query helps when a title contains names or wording
    # that Openverse does not index well.
    if category in ("Gaziantep", "Araban"):
        queries.append("Turkey city street architecture")
    for query in queries[:1]:
        if _OPENVERSE_RATE_LIMITED:
            break
        params = (
            "q=" + quote(query)
            + "&license=cc0,pdm"
            + "&page_size=20&mature=false"
        )
        try:
            raw, _ = fetch_url(
                "https://api.openverse.org/v1/images/?" + params,
                timeout=8,
                limit=2_000_000,
            )
            payload = json.loads(raw.decode("utf-8", errors="replace"))
            results = payload.get("results") or []
            query_tokens = {
                token.casefold()
                for token in re.findall(r"[a-zA-Z0-9çğıöşüÇĞİÖŞÜ]+", query)
                if len(token) > 3
            }
            category_tokens = {
                "Spor": {"football", "soccer", "stadium", "match", "basketball"},
                "Asayiş": {"police", "emergency", "firefighter", "ambulance"},
                "Siyaset": {"parliament", "political", "government", "election"},
                "Ekonomi": {"industry", "factory", "business", "economy"},
                "Eğitim": {"school", "university", "student", "classroom"},
                "Kültür-Sanat": {"culture", "art", "museum", "traditional"},
                "Sağlık": {"hospital", "healthcare", "doctor", "medical"},
                "Dünya": {"international", "world", "global"},
                "Türkiye": {"turkey", "turkish", "ankara", "istanbul"},
            }.get(category, set())
            for result in results:
                license_name = str(result.get("license", "")).lower()
                if license_name not in ("cc0", "pdm"):
                    continue
                image = usable_image_url(result.get("url") or result.get("thumbnail"))
                if not image or image in used_images:
                    continue
                width = int(result.get("width") or 0)
                height = int(result.get("height") or 0)
                if width and height and (width < 500 or height < 300):
                    continue
                tags = result.get("tags") or []
                tag_text = " ".join(
                    str(tag.get("name", "")) if isinstance(tag, dict) else str(tag)
                    for tag in tags
                )
                searchable = " ".join((
                    str(result.get("title", "")),
                    str(result.get("description", "")),
                    tag_text,
                )).casefold()
                result_tokens = {
                    token.casefold()
                    for token in re.findall(r"[a-zA-Z0-9çğıöşüÇĞİÖŞÜ]+", searchable)
                    if len(token) > 3
                }
                title_match_count = len(query_tokens & result_tokens)
                category_match_count = len(category_tokens & result_tokens)
                # Baslik aramasi yalnizca baslikla guclu eslesen fotograflari kabul eder.
                # Kategori aramasi ise haberin kategorisine uygun genel editoryal gorsel
                # saglayabilir; alakasiz kategorileri yine reddeder.
                is_title_query = bool(title_query and query == title_query)
                if is_title_query and query_tokens and title_match_count < min(2, len(query_tokens)):
                    continue
                if not is_title_query and category_tokens and category_match_count == 0:
                    continue
                if not is_title_query and not category_tokens and query_tokens and title_match_count == 0:
                    continue
                # Openverse etiketlerinde sehir adi her zaman bulunmuyor.
                # Sorgu kelimeleri yeterince eslestiginde yerel fotograflari
                # yalnizca etiket eksikligi nedeniyle eleme.
                print(
                    "ALTERNATIF GORSEL (Openverse):",
                    query,
                    "| lisans:",
                    license_name,
                    "|",
                    clean(result.get("title"))[:100],
                )
                return image
            print("ALTERNATIF GORSEL BULUNAMADI (Openverse):", query)
        except HTTPError as error:
            if error.code == 429:
                _OPENVERSE_RATE_LIMITED = True
                print("OPENVERSE 429: API istek siniri doldu; bu calistirmada diger alternatif aramalar durduruldu.")
                break
            print("OPENVERSE GORSEL ARAMASI HATASI:", str(error)[:160])
        except Exception as error:
            print("OPENVERSE GORSEL ARAMASI HATASI:", str(error)[:160])
    return ""



def get_wikimedia_image(title, category="Gaziantep", used_images=None):
    """Search Wikimedia Commons conservatively and stop after an API rate limit."""
    global _WIKIMEDIA_RATE_LIMITED
    if _WIKIMEDIA_RATE_LIMITED:
        return ""
    used_images = used_images or set()
    normalized = clean(title).casefold()
    # Entity-aware queries beat broad category searches.
    entity_queries = [
        ("gaziantep üniversitesi", "Gaziantep University campus"),
        ("gaziantep fk", "Gaziantep FK football club crest"),
        ("iyi parti", "IYI Party logo"),
        ("ak parti", "Justice and Development Party Turkey logo"),
        ("chp", "Republican People's Party Turkey logo"),
        ("cumhuriyet halk partisi", "Republican People's Party Turkey logo"),
        ("mhp", "Nationalist Movement Party Turkey logo"),
        ("dem parti", "Peoples' Equality and Democracy Party logo"),
        ("zafer partisi", "Victory Party Turkey logo"),
        ("anahtar parti", "Anahtar Party Turkey logo"),
        ("gaziantep fk", "Gaziantep FK football club"),
        ("kocaelispor", "Kocaelispor football club"),
        ("trafik kaz", "car crash traffic accident"),
        ("çarpış", "two cars collision traffic accident"),
        ("yangın", "building fire firefighters"),
        ("deprem", "earthquake damaged buildings"),
        ("altın", "gold bullion"),
        ("dolar", "US dollar banknotes"),
        ("borsa", "stock exchange trading"),
        ("belediye", "municipal city hall Turkey"),
        ("üniversite", "university students Turkey"),
        ("hastane", "hospital doctors"),
        ("baklava", "Gaziantep baklava Turkish dessert shop"),
        ("zeugma", "Zeugma mosaic museum Gaziantep"),
        ("mozaik", "ancient Roman mosaic museum"),
        ("kale", "Gaziantep castle Turkey"),
        ("belediye", "Gaziantep municipality city hall"),
        ("şahinbey", "Sahinbey Gaziantep city district"),
        ("şehitkamil", "Sehitkamil Gaziantep city district"),
        ("araban", "Araban Gaziantep Turkey town"),
        ("nizip", "Nizip Gaziantep Turkey town"),
        ("islahiye", "Islahiye Gaziantep Turkey town"),
        ("nurdağı", "Nurdagi Gaziantep Turkey town"),
        ("fıstık", "Antep pistachio harvest agriculture"),
        ("çiftçi", "Turkish farmers agriculture field"),
        ("üniversite", "Gaziantep university campus students"),
        ("festival", "Gaziantep cultural festival people"),
        ("konser", "concert audience stage Turkey"),
        ("yol", "Gaziantep city road traffic"),
        ("toplantı", "Turkey public meeting conference"),
    ]
    query = next((term for key, term in entity_queries if key in normalized), "")
    if not query:
        words = [
            word for word in re.findall(r"[a-zA-Z0-9çğıöşüÇĞİÖŞÜ]+", clean(title))
            if len(word) > 3 and word.casefold() not in {
                "son", "dakika", "haber", "haberi", "haberleri", "gaziantep"
            }
        ]
        query = " ".join(words[:5])
    if not query:
        query = {
            "Spor": "football soccer stadium match",
            "Asayiş": "traffic accident police emergency",
            "Siyaset": "Turkey political party parliament",
            "Ekonomi": "gold currency stock exchange",
        }.get(category, "Gaziantep Turkey")
    params = urlencode({
        "action": "query",
        "generator": "search",
        "gsrsearch": "filetype:bitmap " + query,
        "gsrnamespace": 6,
        "gsrlimit": 12,
        "prop": "imageinfo",
        "iiprop": "url|extmetadata|size",
        "iiurlwidth": 1200,
        "format": "json",
    })
    try:
        raw, _ = fetch_url(
            "https://commons.wikimedia.org/w/api.php?" + params,
            timeout=8,
            limit=2_000_000,
        )
        payload = json.loads(raw.decode("utf-8", errors="replace"))
        pages = (payload.get("query") or {}).get("pages") or {}
        query_tokens = {
            token.casefold()
            for token in re.findall(r"[a-zA-Z0-9çğıöşüÇĞİÖŞÜ]+", query)
            if len(token) > 3
        }
        candidates = []
        for page in pages.values():
            info = (page.get("imageinfo") or [{}])[0]
            meta = info.get("extmetadata") or {}
            license_name = clean((meta.get("LicenseShortName") or {}).get("value", "")).casefold()
            # Keep only public-domain / CC0 images to avoid uncredited reuse.
            if not any(term in license_name for term in ("cc0", "public domain", "pd-us", "pd-old")):
                continue
            image = usable_image_url(info.get("thumburl") or info.get("url"))
            if not image or image in used_images:
                continue
            width, height = int(info.get("width") or 0), int(info.get("height") or 0)
            if width and height and (width < 500 or height < 300):
                continue
            page_title = clean(page.get("title", "")).casefold()
            matched = sum(1 for token in query_tokens if token in page_title)
            candidates.append((matched, image, page.get("title", "")))
        if candidates:
            candidates.sort(key=lambda item: item[0], reverse=True)
            # If title-specific search returned weak matches, do not publish an unrelated photo.
            if candidates[0][0] >= (1 if len(query_tokens) <= 2 else 2):
                print("ALTERNATIF GORSEL (Wikimedia Commons):", query, "|", candidates[0][2])
                return candidates[0][1]
        print("WIKIMEDIA UYGUN GORSEL BULUNAMADI:", query)
    except HTTPError as error:
        if error.code == 429:
            # Wikimedia bu calistirmada istek siniri uyguladi.
            # Ayni workflow icinde tekrar tekrar istek gondermeyerek
            # diger haber kaynaklarinin ve gorsel servislerinin korunmasini sagla.
            _WIKIMEDIA_RATE_LIMITED = True
            print("WIKIMEDIA 429: API istek siniri doldu; bu calistirmada Wikimedia aramalari durduruldu.")
        else:
            print("WIKIMEDIA GORSEL ARAMASI HATASI:", str(error)[:160])
    except Exception as error:
        print("WIKIMEDIA GORSEL ARAMASI HATASI:", str(error)[:160])
    return ""


def get_entity_image(title, category="Gaziantep", used_images=None):
    """Use an entity's own official mark when a story has no photograph."""
    normalized = normalize_search_text(title)
    # Official club logo asset; used only as a clearly relevant sports fallback.
    if "gaziantep fk" in normalized:
        return "https://www.gaziantepfk.org/storage/uploads/f4dabf4e-eaae-4b46-96f4-2d8911acee1a/GFK-Logo.png"
    # For Gaziantep University, prefer a Commons/Openverse campus photograph
    # with a reusable licence rather than a generic university illustration.
    if "gaziantep universitesi" in normalized or "gaziantep university" in normalized:
        return get_wikimedia_image("Gaziantep Üniversitesi kampüs", "Eğitim", used_images) or get_fallback_image(
            "Gaziantep University campus", "Eğitim", used_images
        )
    return get_wikimedia_image(title, category, used_images) or get_fallback_image(title, category, used_images)

def get_category(title, default="Gaziantep"):
    title = clean(title).casefold()
    rules = {
        "Gündem": ["deprem", "afet", "artçı", "sarsıntı", "fay hattı", "sel", "heyelan", "çığ", "fırtına", "meteoroloji uyarısı"],
        "Spor": ["spor", "futbol", "maç", "transfer", "gaziantep fk", "basketbol", "voleybol", "süper lig"],
        "Asayiş": ["kaza", "tutuklandı", "gözaltı", "operasyon", "yangın", "hırsızlık", "polis", "jandarma"],
        "Siyaset": ["siyaset", "parti", "milletvekili", "belediye başkanı", "seçim", "istifa", "meclis"],
        "Ekonomi": ["ekonomi", "sanayi", "ticaret", "ihracat", "enflasyon", "yatırım", "faiz", "borsa"],
        "Eğitim": ["eğitim", "okul", "üniversite", "öğrenci", "öğretmen", "sınav"],
        "Kültür-Sanat": ["kültür", "sanat", "festival", "konser", "tiyatro", "müze"],
        "Sağlık": ["sağlık", "hastane", "doktor", "sağlık bakanlığı"],
        "Dünya": ["israil", "filistin", "ukrayna", "rusya", "abd", "avrupa"],
        "Türkiye": ["tbmm", "cumhurbaşkanı", "bakanlık", "yargıtay"]
    }
    for category, words in rules.items():
        if any(word in title for word in words):
            return category
    return clean(default) or "Gaziantep"


def get_district(title, default=""):
    title = clean(title).casefold()
    districts = ["şahinbey", "şehitkamil", "araban", "islahiye", "nizip",
                 "oğuzeli", "nurdağı", "karkamış", "yavuzeli"]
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

    # RSS saglayicilari bazen tum haberler icin ayni varsayilan gorseli verir.
    # Birden fazla haberde tekrar eden gorselleri mevcut kayitlardan temizle.
    image_counts = {}
    for item in news:
        image = valid_url(item.get("image_url"))
        if image:
            image_counts[image] = image_counts.get(image, 0) + 1

    repeated_images = {image for image, count in image_counts.items() if count > 1}
    cleared_images = 0
    if repeated_images:
        for item in news:
            if valid_url(item.get("image_url")) in repeated_images:
                item["image_url"] = ""
                cleared_images += 1
    image_usage = {
        valid_url(item.get("image_url")): 1
        for item in news if valid_url(item.get("image_url"))
    }
    print("Tekrarlanan gorsel temizligi:", cleared_images)

    known = {str(item.get("id")): item for item in news if item.get("id")}
    feeds = load_feeds()
    breaking_items = []
    if not feeds:
        raise RuntimeError("RSS kaynak listesi bos. Haber dosyasi degistirilmedi.")

    cutoff = datetime.now(timezone.utc) - timedelta(days=MAX_AGE_DAYS)
    added = updated = successful_feeds = failed_feeds = total_entries = image_lookups = 0

    failed_dns_hosts = set()
    fallback_lookups = 0
    for source in feeds:
        name = clean(source.get("name")) or "RSS"
        feed_url = valid_url(source.get("url"))
        host = urlparse(feed_url).hostname.lower() if feed_url else ""
        if host and host in failed_dns_hosts:
            failed_feeds += 1
            print("ATLANDI: Ayni alan adinda DNS hatasi daha once goruldu:", name, "|", host)
            continue
        if not feed_url:
            failed_feeds += 1
            print("ATLANDI: Gecersiz RSS adresi:", name)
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

                if source.get("ticker_only"):
                    breaking_items.append({
                        "title": title,
                        "link": link,
                        "source": name,
                        "date": published.isoformat() if published else (entry.get("published") or entry.get("updated") or ""),
                        "timestamp": published.timestamp() if published else 0
                    })
                    source_added += 1
                    continue

                news_id = hashlib.sha256(link.encode("utf-8")).hexdigest()[:20]
                old = known.get(news_id)
                image_url = get_image(entry, link)

                # RSS gorseli daha once baska bir haberde kullanildiysa
                # haber sayfasinin kendi og:image bilgisini dene.
                if image_url and image_usage.get(image_url, 0) > 0:
                    image_url = ""

                # Backfill missing images on existing stories as well as
                # newly collected stories. The per-run cap and delay limit
                # requests to publishers and reduce HTTP 429 responses.
                # Rotate through missing-image stories instead of retrying
                # the same first eight Google News links on every run.
                last_attempt = ""
                if old:
                    last_attempt = str(old.get("image_last_attempt") or "")
                retry_allowed = True
                if last_attempt:
                    try:
                        attempted_at = datetime.fromisoformat(last_attempt.replace("Z", "+00:00"))
                        retry_allowed = datetime.now(timezone.utc) - attempted_at >= timedelta(hours=2)
                    except ValueError:
                        retry_allowed = True

                if (not image_url and (not old or not old.get("image_url"))
                        and image_lookups < FEED_IMAGE_LOOKUP_LIMIT and retry_allowed):
                    image_url = get_article_image(get_publisher_url(entry, link))
                    image_lookups += 1
                    attempt_time = datetime.now(timezone.utc).isoformat()
                    if old:
                        old["image_last_attempt"] = attempt_time
                        old["image_attempts"] = int(old.get("image_attempts") or 0) + 1
                        updated += 1
                    else:
                        # Yeni haberlerde de başarısız denemeyi kaydet;
                        # böylece aynı haber her 30 dakikada yeniden denenmez.
                        entry["_medyantep_image_last_attempt"] = attempt_time
                        entry["_medyantep_image_attempts"] = 1

                # Kaynak sayfasi da ayni genel gorseli veriyorsa kullanma.
                if image_url and image_usage.get(image_url, 0) > 0:
                    image_url = ""

                # Kaynakta fotoğraf yoksa yeni ve mevcut tüm haberler için
                # başlığa, ardından kategoriye uygun CC0/Public Domain görsel ara.
                # Aynı haber için başarısız aramayı 12 saat dolmadan tekrarlama.
                fallback_last_attempt = ""
                if old:
                    fallback_last_attempt = str(old.get("fallback_last_attempt") or "")
                else:
                    fallback_last_attempt = str(entry.get("_medyantep_fallback_last_attempt") or "")

                # Eski kayıtta fallback_version=2 olsa bile hiç deneme yapılmamışsa
                # görsel aramasını engelleme. Önceki mantık, boş deneme zamanı olan
                # kayıtları kalıcı olarak kilitliyordu.
                fallback_retry_allowed = (
                    not old
                    or not fallback_last_attempt
                    or str(old.get("fallback_version") or "") != "3"
                )
                if fallback_last_attempt and not fallback_retry_allowed:
                    try:
                        fallback_attempted_at = datetime.fromisoformat(
                            fallback_last_attempt.replace("Z", "+00:00")
                        )
                        fallback_retry_allowed = (
                            datetime.now(timezone.utc) - fallback_attempted_at
                            >= timedelta(hours=3)
                        )
                    except ValueError:
                        fallback_retry_allowed = True

                if (not image_url and (not old or not old.get("image_url"))
                        and fallback_retry_allowed
                        and fallback_lookups < MAX_FALLBACK_LOOKUPS):
                    fallback_last_attempt = datetime.now(timezone.utc).isoformat()
                    fallback_category = get_category(title, source.get("category", "Gaziantep"))
                    fallback = get_entity_image(
                        title, fallback_category, set(image_usage)
                    )
                    fallback_lookups += 1
                    if old:
                        old["fallback_last_attempt"] = fallback_last_attempt
                        old["fallback_attempts"] = int(old.get("fallback_attempts") or 0) + 1
                        old["fallback_version"] = "3"
                    else:
                        entry["_medyantep_fallback_last_attempt"] = fallback_last_attempt
                        entry["_medyantep_fallback_attempts"] = 1
                    if fallback and image_usage.get(fallback, 0) == 0:
                        image_url = fallback
                        image_usage[image_url] = 1

                # Yeni kayitlarda da kullanim sayisini aninda artir.
                # Aksi halde ayni RSS varsayilan gorseli tek calistirmada
                # birden fazla habere tekrar atanabilir.
                if image_url:
                    image_usage[image_url] = image_usage.get(image_url, 0) + 1

                if old:
                    changed = False
                    if image_url and not old.get("image_url"):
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
                    "video_url": get_video(entry),
                    "image_last_attempt": entry.get("_medyantep_image_last_attempt", ""),
                    "image_attempts": entry.get("_medyantep_image_attempts", 0),
                    "fallback_last_attempt": entry.get("_medyantep_fallback_last_attempt", ""),
                    "fallback_attempts": entry.get("_medyantep_fallback_attempts", 0),
                    "fallback_version": "3",
                    "date": entry.get("published") or entry.get("updated") or "",
                    "status": "approved",
                    "collected_at": datetime.now(timezone.utc).isoformat()
                }
                news.append(item)
                known[news_id] = item
                added += 1
                source_added += 1

            print("KAYNAK:", name, "| RSS kaydi:", len(entries), "| yeni haber:", source_added)
        except Exception as error:
            failed_feeds += 1
            reason = str(getattr(error, "reason", error)).lower()
            if host and any(term in reason for term in (
                "temporary failure in name resolution",
                "name or service not known",
                "nodename nor servname provided",
                "failed to resolve",
            )):
                failed_dns_hosts.add(host)
            print("RSS KAYNAGI HATASI:", name, "|", str(error)[:220])

    # RSS akışlarında artık görünmeyen eski haberlerin görsellerini de
    # bağımsız olarak tamamla. Önce en uzun süredir denenmemiş kayıtlar işlenir.
    backfill_candidates = sorted(
        (
            item for item in news
            if item.get("status") == "approved"
            and not item.get("image_url")
            and item.get("link")
        ),
        key=lambda item: str(item.get("image_last_attempt") or "")
    )
    for item in backfill_candidates:
        if image_lookups >= MAX_IMAGE_LOOKUPS:
            break
        last_attempt = str(item.get("image_last_attempt") or "")
        if last_attempt:
            try:
                attempted_at = datetime.fromisoformat(last_attempt.replace("Z", "+00:00"))
                if datetime.now(timezone.utc) - attempted_at < timedelta(minutes=30):
                    continue
            except ValueError:
                pass
        image_url = get_article_image(get_publisher_url({}, item["link"]))
        image_lookups += 1
        item["image_last_attempt"] = datetime.now(timezone.utc).isoformat()
        item["image_attempts"] = int(item.get("image_attempts") or 0) + 1

        # Makale fotoğrafı bulunamazsa yalnızca lisansı uygun, başlıkla ilişkili
        # Wikimedia/Openverse görseli kullan. Başarısız denemeleri de kaydet.
        fallback_last_attempt = str(item.get("fallback_last_attempt") or "")
        fallback_allowed = True
        if fallback_last_attempt:
            try:
                fallback_time = datetime.fromisoformat(fallback_last_attempt.replace("Z", "+00:00"))
                fallback_allowed = datetime.now(timezone.utc) - fallback_time >= timedelta(hours=6)
            except ValueError:
                fallback_allowed = True
        if (not image_url and fallback_allowed
                and fallback_lookups < MAX_FALLBACK_LOOKUPS):
            item["fallback_last_attempt"] = datetime.now(timezone.utc).isoformat()
            item["fallback_attempts"] = int(item.get("fallback_attempts") or 0) + 1
            item["fallback_version"] = "4"
            image_url = get_entity_image(
                item.get("title", ""),
                item.get("category", "Gaziantep"),
                set(image_usage)
            )
            fallback_lookups += 1

        if image_url and image_usage.get(image_url, 0) == 0:
            item["image_url"] = image_url
            image_usage[image_url] = 1
            updated += 1

    if successful_feeds == 0:
        raise RuntimeError("Hicbir RSS kaynagi okunamadi. Mevcut haber dosyasi korunuyor.")

    before_deduplication = len(news)
    news = deduplicate_news(news)
    print("Tekrarlanan haber temizligi:", before_deduplication - len(news))

    # Yedi gunden eski haberleri aktif akistan cikar; kalici arsivde sakla.
    retention_cutoff = datetime.now(timezone.utc) - timedelta(days=7)
    active_news = []
    expired_news = []
    for item in news:
        story_time = parse_news_datetime(item.get("date")) or parse_news_datetime(item.get("collected_at"))
        if story_time and story_time < retention_cutoff:
            expired_news.append(item)
        else:
            active_news.append(item)

    archived = read_json_list(ARCHIVE_OUTPUT)
    archive_by_id = {
        str(item.get("id") or item.get("link") or hashlib.sha256(
            clean(item.get("title")).encode("utf-8")
        ).hexdigest()): item
        for item in archived
    }
    for item in expired_news:
        key = str(item.get("id") or item.get("link") or hashlib.sha256(
            clean(item.get("title")).encode("utf-8")
        ).hexdigest())
        archive_by_id[key] = item
    archived = sorted(
        archive_by_id.values(),
        key=lambda item: str(item.get("date") or item.get("collected_at") or ""),
        reverse=True
    )
    write_json_atomic(ARCHIVE_OUTPUT, archived)
    news = active_news
    print("7 gunluk aktif haber:", len(news))
    print("Arsivde saklanan eski haber:", len(expired_news))
    print("Toplam arsiv kaydi:", len(archived))

    # Son dakika bandı için ayrı, yalnızca başlık/link içeren akış.
    # Bu kayıtlar ana haber havuzuna veya editör onay kuyruğuna girmez.
    breaking_unique = {}
    ranked_breaking = sorted(
        breaking_items,
        key=lambda value: (breaking_importance(value), float(value.get("timestamp") or 0)),
        reverse=True
    )
    for item in ranked_breaking:
        title = clean(item.get("title"))
        link = item.get("link")
        if not title or not link:
            continue
        duplicate = next(
            (existing for existing in breaking_unique.values()
             if title_similarity(title, existing.get("title")) >= 0.78),
            None
        )
        if duplicate:
            duplicate["importance_score"] = max(
                int(duplicate.get("importance_score") or 0),
                breaking_importance(item)
            )
            continue
        item["importance_score"] = breaking_importance(item)
        breaking_unique[link] = item
    breaking_payload = sorted(
        breaking_unique.values(),
        key=lambda value: (int(value.get("importance_score") or 0), float(value.get("timestamp") or 0)),
        reverse=True
    )[:40]
    breaking_temp = "data/breaking_news.json.tmp"
    with open(breaking_temp, "w", encoding="utf-8") as file:
        json.dump(breaking_payload, file, ensure_ascii=False, indent=2)
        file.write("\n")
    os.replace(breaking_temp, "data/breaking_news.json")
    print("Son dakika bandi kaydi:", len(breaking_payload))

    write_json_atomic(OUTPUT, news)

    print("RSS kaydi:", total_entries)
    print("Yeni haber:", added)
    print("Gorsel eklenen/guncellenen kayit:", updated)
    print("Gorsel aramasi:", image_lookups)
    print("Alternatif gorsel aramasi:", fallback_lookups)
    print("Basarili kaynak:", successful_feeds)
    print("Hatali kaynak:", failed_feeds)
    print("Toplam haber:", len(news))


if __name__ == "__main__":
    main()
