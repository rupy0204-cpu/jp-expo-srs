import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
BASE_DIR = Path(__file__).parent
CARDS_PATH = BASE_DIR / "cards_jp_expo.json"
STATE_PATH = BASE_DIR / "srs_progress.json"


def add_cards(new_items: list[dict], start_in_days: int = 0) -> None:
    cards = json.loads(CARDS_PATH.read_text(encoding="utf-8")) if CARDS_PATH.exists() else []
    state = json.loads(STATE_PATH.read_text(encoding="utf-8")) if STATE_PATH.exists() else {}

    used_ids = {int(c["id"]) for c in cards}
    next_id = (max(used_ids) + 1) if used_ids else 1
    due_date = (datetime.now(KST).date() + timedelta(days=start_in_days)).isoformat()

    added = []
    for item in new_items:
        cid = int(item.get("id", next_id))
        while cid in used_ids:
            cid += 1
        used_ids.add(cid)
        next_id = cid + 1

        cards.append(
            {
                "id": cid,
                "day": item.get("day", "Day 3"),
                "topic": item.get("topic", "실전 표현"),
                "ko": item["ko"],
                "ja": item["ja"],
                "yomi": item.get("yomi", ""),
                "tip": item.get("tip", ""),
            }
        )
        state[str(cid)] = {
            "stage": 0,
            "due_date": due_date,
            "reps": 0,
            "lapses": 0,
        }
        added.append(cid)

    CARDS_PATH.write_text(json.dumps(cards, ensure_ascii=False, indent=2), encoding="utf-8")
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"추가 완료 ID: {added} (첫 복습일: {due_date})")


if __name__ == "__main__":
    new_cards = [
        {
            "day": "Day 3",
            "topic": "OEM 대응",
            "ko": "OEM 생산도 가능하신가요?",
            "ja": "OEM生産にも対応されていますか？",
            "yomi": "오-이-에무 세-산니모 타이오- 사레테 이마스카?",
            "tip": "〜にも対応する",
        }
    ]
    add_cards(new_cards, start_in_days=0)
