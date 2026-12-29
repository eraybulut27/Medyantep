import json
import os
import sys
from datetime import datetime, timezone

DATA_FILE = "data/pending_news.json"

news_id = os.environ.get("NEWS_ID", "").strip()
decision = os.environ.get("DECISION", "").strip().lower()

if not news_id or decision not in {"approve", "reject"}:
    sys.exit("Geçersiz haber ID veya karar.")

with open(DATA_FILE, "r", encoding="utf-8") as f:
    news = json.load(f)

matches = [x for x in news if x.get("id") == news_id]

if len(matches) != 1:
    sys.exit("Haber bulunamadı veya ID benzersiz değil.")

item = matches[0]

if item.get("status") != "pending":
    sys.exit("Bu haber zaten işlem görmüş.")

item["status"] = (
    "approved" if decision == "approve" else "rejected"
)

item["moderated_at"] = datetime.now(
    timezone.utc
).isoformat()

with open(DATA_FILE, "w", encoding="utf-8") as f:
    json.dump(news, f, ensure_ascii=False, indent=2)
    f.write("\n")

print("Haber kararı kaydedildi:", item["status"])
