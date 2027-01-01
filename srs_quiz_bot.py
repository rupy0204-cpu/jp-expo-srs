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
OFFSET_PATH = BASE_DIR / "tg_offset.json"
FALLBACK_PATH = BASE_DIR / "fallback_ids.json"


def load_cards() -> list[dict]:
    if not CARDS_PATH.exists():
        raise FileNotFoundError(f"카드 파일이 없습니다: {CARDS_PATH}")
    return json.loads(CARDS_PATH.read_text(encoding="utf-8"))


def save_cards(cards: list[dict]) -> None:
    CARDS_PATH.write_text(
        json.dumps(cards, ensure_ascii=False, indent=2), encoding="utf-8"
    )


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


def load_offset() -> int | None:
    if not OFFSET_PATH.exists():
        return None
    data = json.loads(OFFSET_PATH.read_text(encoding="utf-8"))
    return data.get("offset")


def save_offset(offset: int) -> None:
    OFFSET_PATH.write_text(
        json.dumps({"offset": offset}, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def load_fallback_ids() -> set[str]:
    if not FALLBACK_PATH.exists():
        return set()
    data = json.loads(FALLBACK_PATH.read_text(encoding="utf-8"))
    ids = data.get("ids", []) if isinstance(data, dict) else data
    return {str(x) for x in ids}


def save_fallback_ids(ids: set[str] | list[str]) -> None:
    ordered = sorted(
        {str(x) for x in ids},
        key=lambda s: (not s.isdigit(), int(s) if s.isdigit() else 0, s),
    )
    FALLBACK_PATH.write_text(
        json.dumps({"ids": ordered}, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def tg_api(method: str, payload: dict) -> dict:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN 환경변수가 없습니다.")
    url = f"https://api.telegram.org/bot{token}/{method}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def generate_new_cards_with_gemini(existing_cards: list[dict], count: int = 2) -> list[dict]:
    """GEMINI_API_KEY가 있으면 기존 문장과 겹치지 않는 박람회 B2B 일본어 문장을 생성한다."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key or count <= 0:
        return []

    existing_ko = [c["ko"] for c in existing_cards]
    used_ids = {int(c["id"]) for c in existing_cards}
    next_id = (max(used_ids) + 1) if used_ids else 1
    next_day_num = (len(existing_cards) // 2) + 1

    prompt = (
        f"당신은 식품·수출입 박람회 B2B 일본어 코치입니다. "
        f"JLPT N3 수준의 실전 비즈니스 일본어 회화 문장 {count}개를 새로 만들어 주세요.\n"
        f"기존 문장들과 의미가 겹치지 않게 작성하세요:\n"
        f"{json.dumps(existing_ko, ensure_ascii=False)}\n\n"
        f"반드시 아래 JSON 배열 형식으로만 응답하세요 (설명, 마크다운 없이):\n"
        f'[{{"topic": "짧은 주제", "ko": "한국어", "ja": "일본어", "yomi": "한글 발음", "tip": "핵심 문법/어휘 팁"}}]'
    )

    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-2.5-flash:generateContent?key={api_key}"
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json"},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
        items = json.loads(raw_text)
    except Exception as exc:
        print(f"[WARN] Gemini 자동 생성 실패: {exc}")
        return []

    created = []
    for item in items[:count]:
        created.append(
            {
                "id": next_id,
                "day": f"Day {next_day_num}",
                "topic": item.get("topic", "박람회 실전"),
                "ko": item["ko"],
                "ja": item["ja"],
                "yomi": item.get("yomi", ""),
                "tip": item.get("tip", ""),
            }
        )
        next_id += 1
    return created


def ensure_new_cards(
    cards: list[dict], state: dict, today_str: str, new_limit: int = 2
) -> list[dict]:
    """오늘 출제할 수 있는 신규 카드(reps == 0)가 부족하면 Gemini로 자동 생성해 저장한다."""
    ready_new = [
        c
        for c in cards
        if state[str(c["id"])]["due_date"] <= today_str and state[str(c["id"])]["reps"] == 0
    ]
    shortage = new_limit - len(ready_new)
    if shortage <= 0:
        return cards

    new_items = generate_new_cards_with_gemini(cards, count=shortage)
    if not new_items:
        return cards

    for c in new_items:
        cards.append(c)
        state[str(c["id"])] = {
            "stage": 0,
            "due_date": today_str,
            "reps": 0,
            "lapses": 0,
        }

    save_cards(cards)
    save_state(state)
    print(f"자동 생성 완료 ID: {[c['id'] for c in new_items]}")
    return cards


def send_quiz_card(
    card: dict, kind: str, interval: int, chat_id: str, is_fallback: bool = False
) -> None:
    spoiler = f"{card['ja']} ({card['yomi']}) / {card['tip']}"
    suffix = " · 보충" if is_fallback else ""
    text = (
        f"[{kind}{suffix} | ID:{card['id']} · {card['day']}·{card['topic']} | 주기 {interval}일]\n"
        f"Q. {card['ko']}\n"
        f"A. <tg-spoiler>{spoiler}</tg-spoiler>"
    )
    reply_markup = {
        "inline_keyboard": [
            [
                {"text": "⭕ 맞음", "callback_data": f"g:{card['id']}:o"},
                {"text": "❌ 다시", "callback_data": f"g:{card['id']}:x"},
            ]
        ]
    }
    tg_api(
        "sendMessage",
        {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
            "reply_markup": reply_markup,
        },
    )


def select_batch(
    cards: list[dict],
    state: dict,
    today_str: str,
    total_limit: int = 5,
    new_limit: int = 2,
) -> tuple[list[dict], int, int, set[str]]:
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

    batch = chosen_reviews + chosen_new
    picked_ids = {c["id"] for c in batch}
    fallback_ids: set[str] = set()

    if len(batch) < total_limit:
        fallback = [c for c in cards if c["id"] not in picked_ids]
        fallback.sort(
            key=lambda c: (
                state[str(c["id"])]["due_date"],
                state[str(c["id"])]["stage"],
                c["id"],
            )
        )
        for c in fallback:
            batch.append(c)
            picked_ids.add(c["id"])
            fallback_ids.add(str(c["id"]))
            if len(batch) == total_limit:
                break

    review_count = sum(1 for c in batch if state[str(c["id"])]["reps"] > 0)
    new_count = sum(1 for c in batch if state[str(c["id"])]["reps"] == 0)
    return batch[:total_limit], review_count, new_count, fallback_ids


def apply_grade(
    state: dict,
    today: datetime,
    cid_str: str,
    verdict: str,
    preserve_due_date: bool = False,
) -> str | None:
    if cid_str not in state:
        return None
    st = state[cid_str]
    st["reps"] += 1
    is_correct = verdict in ("o", "ok", "1", "pass")

    if preserve_due_date:
        if not is_correct:
            st["lapses"] += 1
            return f"❌ #{cid_str} → 보충 오답 (lapses={st['lapses']}, due_date 유지: {st['due_date']})"
        return f"⭕ #{cid_str} → 보충 정답 (due_date 유지: {st['due_date']})"

    if is_correct:
        st["stage"] = min(st["stage"] + 1, len(INTERVALS) - 1)
        days = INTERVALS[st["stage"]]
        mark = "⭕"
    else:
        st["lapses"] += 1
        st["stage"] = 0
        days = 1
        mark = "❌"

    st["due_date"] = (today.date() + timedelta(days=days)).isoformat()
    return f"{mark} #{cid_str} → {st['due_date']} (+{days}일)"


def cmd_send(total_limit: int = 5, new_limit: int = 2) -> None:
    now = datetime.now(KST)
    today_str = now.strftime("%Y-%m-%d")
    cards = load_cards()
    state = load_state(cards, today_str)

    cards = ensure_new_cards(cards, state, today_str, new_limit=new_limit)

    batch, review_count, new_count, fallback_ids = select_batch(
        cards, state, today_str, total_limit, new_limit
    )
    save_fallback_ids(fallback_ids)

    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()

    header = (
        f"<b>🇯🇵 일본어 박람회 SRS 퀴즈 ({today_str})</b>\n"
        f"총 {len(batch)}문항 (복습 {review_count} · 신규 {new_count})"
    )
    if not token or not chat_id:
        print("[DRY-RUN]\n" + header)
        for c in batch:
            st = state[str(c["id"])]
            kind = "신규" if st["reps"] == 0 else "복습"
            interval = INTERVALS[min(st["stage"], len(INTERVALS) - 1)]
            fb = " [보충·due 유지]" if str(c["id"]) in fallback_ids else ""
            print(f" - [{kind}] ID:{c['id']} {c['ko']} [⭕ 맞음 | ❌ 다시]{fb}")
        return

    tg_api("sendMessage", {"chat_id": chat_id, "text": header, "parse_mode": "HTML"})
    if not batch:
        tg_api(
            "sendMessage",
            {"chat_id": chat_id, "text": "✅ 오늘 예정된 복습 카드가 없습니다."},
        )
        return

    for c in batch:
        st = state[str(c["id"])]
        kind = "신규" if st["reps"] == 0 else "복습"
        interval = INTERVALS[min(st["stage"], len(INTERVALS) - 1)]
        send_quiz_card(
            c,
            kind,
            interval,
            chat_id,
            is_fallback=(str(c["id"]) in fallback_ids),
        )


def cmd_sync() -> None:
    """텔레그램에서 누른 인라인 버튼(callback_query)을 읽어 중복 제거 후 마지막 선택만 반영한다."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        print("[DRY-RUN] TELEGRAM_BOT_TOKEN 없어 sync 생략")
        return

    now = datetime.now(KST)
    cards = load_cards()
    state = load_state(cards, now.strftime("%Y-%m-%d"))
    fallback_ids = load_fallback_ids()

    offset = load_offset()
    url = f"https://api.telegram.org/bot{token}/getUpdates?allowed_updates=%5B%22callback_query%22%5D"
    if offset is not None:
        url += f"&offset={offset}"

    with urllib.request.urlopen(url, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    updates = data.get("result", [])
    max_update_id = None
    pending_grades: dict[str, tuple[str, dict]] = {}

    for upd in updates:
        uid = upd["update_id"]
        max_update_id = uid if max_update_id is None else max(max_update_id, uid)

        cq = upd.get("callback_query")
        if not cq:
            continue

        cb_id = cq["id"]
        payload = cq.get("data", "")  # 형식: g:<id>:<o|x>
        parts = payload.split(":")
        if len(parts) == 3 and parts[0] == "g":
            _, cid_str, verdict = parts
            if cid_str not in state:
                try:
                    tg_api(
                        "answerCallbackQuery",
                        {"callback_query_id": cb_id, "text": "대상 카드 없음"},
                    )
                except Exception as exc:
                    print(f"[WARN] answerCallbackQuery 실패 (#{cid_str}): {exc}")
                continue

            pending_grades[cid_str] = (verdict, cq)
            mark = "⭕ 맞음" if verdict in ("o", "ok", "1", "pass") else "❌ 다시"
            note = " (due 유지)" if cid_str in fallback_ids else ""
            try:
                tg_api(
                    "answerCallbackQuery",
                    {"callback_query_id": cb_id, "text": f"#{cid_str} {mark} 기록 예정{note}"},
                )
            except Exception as exc:
                print(f"[WARN] answerCallbackQuery 실패 (#{cid_str}): {exc}")

    logs = []
    consumed_fallback = set()
    for cid_str, (verdict, cq) in pending_grades.items():
        keep_due = cid_str in fallback_ids
        res = apply_grade(state, now, cid_str, verdict, preserve_due_date=keep_due)
        if res:
            logs.append(res)
        if keep_due:
            consumed_fallback.add(cid_str)

        msg_obj = cq.get("message") or {}
        if msg_obj.get("chat") and msg_obj.get("message_id"):
            mark = "⭕ 맞음" if verdict in ("o", "ok", "1", "pass") else "❌ 다시"
            old_text = msg_obj.get("text", "")
            base_text = old_text.split("\n\n채점됨:")[0]
            due_note = " · due_date 유지" if keep_due else ""
            try:
                tg_api(
                    "editMessageText",
                    {
                        "chat_id": msg_obj["chat"]["id"],
                        "message_id": msg_obj["message_id"],
                        "text": f"{base_text}\n\n<b>채점됨: {mark}{due_note}</b>",
                        "parse_mode": "HTML",
                    },
                )
            except Exception as exc:
                print(f"[WARN] editMessageText 실패 (#{cid_str}): {exc}")

    if consumed_fallback:
        fallback_ids -= consumed_fallback
        save_fallback_ids(fallback_ids)

    if max_update_id is not None:
        save_offset(max_update_id + 1)
    if logs:
        save_state(state)
        print("\n".join(logs))
    else:
        print("새 버튼 채점 내역이 없습니다.")


def cmd_grade(results_arg: str) -> None:
    now = datetime.now(KST)
    cards = load_cards()
    state = load_state(cards, now.strftime("%Y-%m-%d"))
    fallback_ids = load_fallback_ids()
    logs = []
    for item in results_arg.split(","):
        if ":" not in item:
            continue
        cid_str, verdict = [x.strip().lower() for x in item.split(":", 1)]
        res = apply_grade(
            state,
            now,
            cid_str,
            verdict,
            preserve_due_date=(cid_str in fallback_ids),
        )
        if res:
            logs.append(res)
    save_state(state)
    print("\n".join(logs) if logs else "반영된 항목이 없습니다.")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "send"
    if mode == "send":
        total_limit = int(sys.argv[2]) if len(sys.argv) > 2 else 5
        new_limit = int(sys.argv[3]) if len(sys.argv) > 3 else 2
        cmd_send(total_limit=total_limit, new_limit=new_limit)
    elif mode == "sync":
        cmd_sync()
    elif mode == "grade" and len(sys.argv) > 2:
        cmd_grade(sys.argv[2])
    else:
        print("사용법: python srs_quiz_bot.py [send [total] [new] | sync | grade 1:o,2:x]")
