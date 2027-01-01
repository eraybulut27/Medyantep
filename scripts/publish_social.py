#!/usr/bin/env python3
"""Publish an approved Medyantep story to Instagram and/or its linked Facebook Page.

Required GitHub Actions secrets:
  META_PAGE_ID
  META_PAGE_ACCESS_TOKEN

The Instagram professional account is discovered from the linked Facebook Page.
No passwords or access tokens are stored in the repository.
"""
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

API_VERSION = "v27.0"
BASE = f"https://graph.facebook.com/{API_VERSION}"
NEWS_FILE = Path("data/pending_news.json")
LOG_FILE = Path("data/social_publications.json")


def api(method, path, data=None, token=None):
    payload = dict(data or {})
    if token:
        payload["access_token"] = token
    encoded = urlencode(payload).encode("utf-8") if method == "POST" else None
    url = BASE + path
    if method == "GET" and payload:
        url += "?" + urlencode(payload)
    req = Request(url, data=encoded, method=method)
    try:
        with urlopen(req, timeout=45) as response:
            result = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        raise RuntimeError(f"Meta API HTTP {exc.code}: {detail}") from exc
    except (URLError, TimeoutError) as exc:
        raise RuntimeError(f"Meta API bağlantı hatası: {exc}") from exc
    if isinstance(result, dict) and result.get("error"):
        raise RuntimeError("Meta API: " + json.dumps(result["error"], ensure_ascii=False))
    return result


def load_json(path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save_log(log):
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    LOG_FILE.write_text(json.dumps(log, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    news_id = os.environ.get("NEWS_ID", "").strip()
    do_ig = os.environ.get("PUBLISH_INSTAGRAM", "false").lower() == "true"
    do_fb = os.environ.get("PUBLISH_FACEBOOK", "false").lower() == "true"
    if not news_id or not (do_ig or do_fb):
        sys.exit("Haber ID ve en az bir sosyal platform seçilmelidir.")

    token = os.environ.get("META_PAGE_ACCESS_TOKEN", "").strip()
    page_id = os.environ.get("META_PAGE_ID", "").strip()
    if not token or not page_id:
        sys.exit("GitHub Secrets içinde META_PAGE_ID ve META_PAGE_ACCESS_TOKEN tanımlanmalı.")

    news = load_json(NEWS_FILE, [])
    matches = [item for item in news if str(item.get("id", "")) == news_id]
    if len(matches) != 1:
        sys.exit("Belirtilen haber data/pending_news.json içinde bulunamadı.")
    item = matches[0]
    if item.get("status") != "approved":
        sys.exit("Yalnızca onaylanmış haberler sosyal medyada paylaşılabilir.")

    image_url = str(item.get("image_url") or "").strip()
    article_url = str(item.get("public_url") or (f"https://medyantep.com.tr/haber.html?id={news_id}" if item.get("manual") else item.get("link") or "https://medyantep.com.tr")).strip()
    title = str(item.get("title") or "").strip()
    if not image_url.startswith("https://"):
        sys.exit("Haberde herkese açık HTTPS image_url yok. Önce haber görselini ekleyin.")
    if not article_url.startswith("https://"):
        article_url = "https://medyantep.com.tr"
    if not title:
        sys.exit("Haber başlığı boş.")

    caption = f"{title}\n\nHaberin devamı: {article_url}\n\n#Medyantep #Gaziantep #SonDakika"
    log = load_json(LOG_FILE, {})
    entry = log.setdefault(news_id, {})
    page = api("GET", f"/{page_id}", {"fields": "instagram_business_account"}, token)
    ig_id = (page.get("instagram_business_account") or {}).get("id")

    if do_ig:
        if not ig_id:
            sys.exit("Bağlı Facebook Sayfasında Instagram profesyonel hesabı bulunamadı.")
        if entry.get("instagram", {}).get("id"):
            print("Instagram paylaşımı zaten kayıtlı; tekrar gönderilmiyor.")
        else:
            container = api("POST", f"/{ig_id}/media", {
                "image_url": image_url,
                "caption": caption[:2200]
            }, token)
            creation_id = container.get("id")
            if not creation_id:
                sys.exit("Instagram medya taslağı oluşturulamadı: " + json.dumps(container, ensure_ascii=False))
            # Meta may need a short interval to fetch and process the public image.
            time.sleep(3)
            published = api("POST", f"/{ig_id}/media_publish", {"creation_id": creation_id}, token)
            if not published.get("id"):
                sys.exit("Instagram gönderisi yayınlandı yanıtı alınamadı.")
            entry["instagram"] = {"id": published["id"], "published_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
            save_log(log)
            print("Instagram gönderisi yayınlandı:", published["id"])

    if do_fb:
        if entry.get("facebook", {}).get("id"):
            print("Facebook paylaşımı zaten kayıtlı; tekrar gönderilmiyor.")
        else:
            posted = api("POST", f"/{page_id}/photos", {
                "url": image_url,
                "caption": caption,
                "published": "true"
            }, token)
            post_id = posted.get("post_id") or posted.get("id")
            if not post_id:
                sys.exit("Facebook paylaşımı için gönderi kimliği alınamadı.")
            entry["facebook"] = {"id": post_id, "published_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
            save_log(log)
            print("Facebook gönderisi yayınlandı:", post_id)

    save_log(log)
    print("Sosyal medya paylaşım işlemi tamamlandı.")


if __name__ == "__main__":
    main()
