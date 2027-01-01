#!/usr/bin/env python3
"""Collect public RSS headlines for the Medyantep newspaper carousel."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import feedparser

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "data" / "press_headlines.json"
FEEDS = [
    {"paper":"Hürriyet","group":"national","url":"https://www.hurriyet.com.tr/rss/gundem"},
    {"paper":"Sabah","group":"national","url":"https://www.sabah.com.tr/rss/anasayfa.xml"},
    {"paper":"Sözcü","group":"national","url":"https://www.sozcu.com.tr/rss.xml"},
    {"paper":"Milliyet","group":"national","url":"https://www.milliyet.com.tr/rss/rssnew/gundemrss.xml"},
    {"paper":"Cumhuriyet","group":"national","url":"http://www.cumhuriyet.com.tr/rss/son_dakika.xml"},
    {"paper":"TRT Haber","group":"national","url":"https://www.trthaber.com/sondakika.rss"},
    {"paper":"NTV","group":"national","url":"https://www.ntv.com.tr/son-dakika.rss"},
    {"paper":"Gaziantep Pusula","group":"gaziantep","url":"https://www.gazianteppusula.com/rss.xml"},
    {"paper":"Gaziantep Haberci","group":"gaziantep","url":"https://www.gaziantepinhabercisi.com/rss.xml"},
    {"paper":"Gaziantep gündemi","group":"local","url":"https://news.google.com/rss/search?q=Gaziantep+haber&hl=tr&gl=TR&ceid=TR:tr"},
    {"paper":"Araban gündemi","group":"local","url":"https://news.google.com/rss/search?q=Araban+Gaziantep&hl=tr&gl=TR&ceid=TR:tr"},
]
def clean(value):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", str(value or ""))).strip()
def main():
    items=[]
    for source in FEEDS:
        try:
            parsed=feedparser.parse(source["url"], request_headers={"User-Agent":"MedyantepNewsBot/1.1 (+https://medyantep.com.tr)"})
            if getattr(parsed,"bozo",False) and not parsed.entries:
                print("RSS okunamadı:",source["paper"],str(getattr(parsed,"bozo_exception",""))[:140]);continue
            for entry in parsed.entries[:18]:
                title=clean(entry.get("title"))
                link=str(entry.get("link") or "").strip()
                if not title or not link or urlparse(link).scheme not in ("http","https"):continue
                items.append({"paper":source["paper"],"group":source["group"],"title":title[:240],"link":link})
            print(source["paper"],"->",len(parsed.entries[:18]),"kayıt")
        except Exception as exc:
            print("RSS hatası:",source["paper"],str(exc)[:140])
    unique=[];seen=set()
    for item in items:
        key=(item["paper"].casefold(),item["title"].casefold())
        if key not in seen:seen.add(key);unique.append(item)
    unique=unique[:180]
    OUTPUT.parent.mkdir(parents=True,exist_ok=True)
    OUTPUT.write_text(json.dumps({"updated_at":datetime.now(timezone.utc).isoformat(),"items":unique},ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print("Gazete manşetleri kaydedildi:",len(unique))
if __name__=="__main__":main()
