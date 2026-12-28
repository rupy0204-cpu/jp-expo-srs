import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
INTERVALS = [1, 3, 7, 14]  # 망각곡선 대응 복습 주기 (일)

BASE_DIR = Path(__file__).parent
CARDS_PATH = BASE_DIR / "cards_jp_expo.json"
STATE_PATH = BASE_DIR / "srs_progress.json"


def load_cards() -> list[dict]:
    if not CARDS_PATH.exists():
        raise FileNotFoundError(f"카드 파일이 없습니다: {CARDS_PATH}")
    return json.loads(CARDS_PATH.read_text(encoding="utf-8"))


def load_state(cards: list[dict], today_str: str) -> dict:
    state = json.loads(STATE_PATH.read_text(encoding="utf-8")) if STATE_PATH.exists() else {}
    changed = False
    for c in cards:
        key = str(c["id"])
        if key not in state:
            state[key] = {
                "stage": 0,
                "due_date": today_str,
                "reps": 0,
                "lapses": 0,
            }
            changed = True
    if changed or not STATE_PATH.exists():
        save_state(state)
    return state


def save_state(state: dict) -> None:
    STATE_PATH.write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def send_telegram(text: str) -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("[DRY-RUN]\n" + text)
        return

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = json.dumps(
        {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url, data=payload, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        resp.read()


def select_batch(
    cards: list[dict],
    state: dict,
    today_str: str,
    total_limit: int = 5,
    new_limit: int = 2,
) -> tuple[list[dict], int, int]:
    """복습(reps > 0)과 신규(reps == 0)를 분리해 일일 신규 한도를 적용한다."""
    due = [c for c in cards if state[str(c["id"])]["due_date"] <= today_str]

    reviews = [c for c in due if state[str(c["id"])]["reps"] > 0]
    new_cards = [c for c in due if state[str(c["id"])]["reps"] == 0]

    reviews.sort(
        key=lambda c: (
            -state[str(c["id"])]["lapses"],
            state[str(c["id"])]["stage"],
            c["id"],
        )
    )
    new_cards.sort(key=lambda c: c["id"])

    chosen_new = new_cards[: max(new_limit, 0)]
    remaining_slots = max(total_limit - len(chosen_new), 0)
    chosen_reviews = reviews[:remaining_slots]

    batch = (chosen_reviews + chosen_new)[:total_limit]
    return batch, len(chosen_reviews), len(chosen_new)


def build_quiz_message(
    today_str: str,
    batch: list[dict],
    state: dict,
    review_count: int,
    new_count: int,
) -> str:
    lines = [
        f"<b>🇯🇵 일본어 박람회 SRS 복습 퀴즈 ({today_str})</b>",
        f"오늘 출제: <b>{len(batch)}문항</b> (복습 {review_count} · 신규 {new_count})\n",
    ]
    for idx, c in enumerate(batch, start=1):
        st = state[str(c["id"])]
        kind = "신규" if st["reps"] == 0 else "복습"
        interval = INTERVALS[min(st["stage"], len(INTERVALS) - 1)]
        spoiler = f"{c['ja']} ({c['yomi']}) / {c['tip']}"
        lines.append(
            f"{idx}. [{kind} | ID:{c['id']} · {c['day']}·{c['topic']} | 주기 {interval}일]\n"
            f"   Q. {c['ko']}\n"
            f"   A. <tg-spoiler>{spoiler}</tg-spoiler>"
        )
    lines.append("\n💡 채점: <code>python srs_quiz_bot.py grade 1:o,2:x,3:o</code>")
    return "\n".join(lines)


def cmd_send(total_limit: int = 5, new_limit: int = 2) -> None:
    now = datetime.now(KST)
    today_str = now.strftime("%Y-%m-%d")
    cards = load_cards()
    state = load_state(cards, today_str)

    batch, review_count, new_count = select_batch(
        cards=cards,
        state=state,
        today_str=today_str,
        total_limit=total_limit,
        new_limit=new_limit,
    )
    if not batch:
        send_telegram(f"✅ {today_str} 예정된 일본어 복습 카드가 없습니다.")
        return

    msg = build_quiz_message(today_str, batch, state, review_count, new_count)
    send_telegram(msg)


def cmd_grade(results_arg: str) -> None:
    """예: 1:o,2:x,3:o (o=성공, x=재학습)"""
    today = datetime.now(KST).date()
    cards = load_cards()
    state = load_state(cards, today.isoformat())

    updated = []
    for item in results_arg.split(","):
        item = item.strip()
        if ":" not in item:
            continue
        cid_str, verdict = [x.strip().lower() for x in item.split(":", 1)]
        if cid_str not in state:
            continue

        st = state[cid_str]
        st["reps"] += 1
        if verdict in ("o", "ok", "1", "pass"):
            st["stage"] = min(st["stage"] + 1, len(INTERVALS) - 1)
            days = INTERVALS[st["stage"]]
            mark = "⭕"
        else:
            st["lapses"] += 1
            st["stage"] = 0
            days = 1
            mark = "❌"

        st["due_date"] = (today + timedelta(days=days)).isoformat()
        updated.append(f"{mark} #{cid_str} → 다음 복습 {st['due_date']} (+{days}일)")

    save_state(state)
    print("\n".join(updated) if updated else "반영된 항목이 없습니다.")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "send"
    if mode == "send":
        total_limit = int(sys.argv[2]) if len(sys.argv) > 2 else 5
        new_limit = int(sys.argv[3]) if len(sys.argv) > 3 else 2
        cmd_send(total_limit=total_limit, new_limit=new_limit)
    elif mode == "grade" and len(sys.argv) > 2:
        cmd_grade(sys.argv[2])
    else:
        print("사용법: python srs_quiz_bot.py [send [total_limit] [new_limit] | grade 1:o,2:x]")
