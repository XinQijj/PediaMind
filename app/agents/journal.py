"""A6 每日状况记录: parents jot down today's small changes; the system answers calmly but safely.

Order of checks (never changed):
  1. the same rule-first triage as the consult (danger signs -> 立即就医 / 24 小时内就医)
  2. trends from the last 7 days of entries: fever on consecutive days, the same change on
     3 or more days, or words like 越来越 / 没好转 -> suggest an outpatient visit
  3. only then a reassuring card for common, usually harmless changes, each with its own
     "see a doctor if" list and the general safety net
"""
import json
import re
from datetime import date, datetime, timedelta

from .. import storage
from ..knowledge.common_changes import ITEMS, QUICK_TAGS, WORSENING
from ..knowledge.triage_rules import triage
from . import family
from .extract import extract
from .. import clock

OUTCOMES = {
    "danger": {"rank": 5, "color": "red", "title": "请立即就医",
               "lead": "这次记录里有危险信号，不属于小变化。"},
    "urgent": {"rank": 4, "color": "orange", "title": "建议 24 小时内就医",
               "lead": "这次的情况需要医生尽快看一下。"},
    "clinic": {"rank": 3, "color": "yellow", "title": "建议约个门诊看看（不着急）",
               "lead": "目前没有危险信号，但值得让医生看一看。"},
    "watch": {"rank": 2, "color": "green", "title": "多半是常见的小变化，先观察就好",
              "lead": "这些情况在孩子身上很常见，通常不需要马上就医。"},
    "calm": {"rank": 1, "color": "green", "title": "暂时没发现需要就医的情况",
             "lead": "可以先观察并记录；拿不准时，随时可以做一次完整问诊。"},
}
FEVER_WORDS = re.compile(r"体温(有点|有些|偏|稍)?高|低烧|发烧|发热|烧起来|有点烧")
ITEM_BY_ID = {i["id"]: i for i in ITEMS}


def quick_tags():
    return [{"label": a, "text": b} for a, b in QUICK_TAGS]


def _day(s):
    return datetime.strptime(s, "%Y-%m-%d").date()


def _past(member_id, entry_day: date, days=6):
    lo = (entry_day - timedelta(days=days)).isoformat()
    return storage.rows("SELECT * FROM journal WHERE member_id=? AND entry_date>=? AND entry_date<? ORDER BY entry_date",
                        (member_id, lo, entry_day.isoformat()))


def assess(member, text, tags=(), temp=None, entry_day: date = None, past=None) -> dict:
    entry_day = entry_day or clock.today()
    age = storage.age_months(member["birth_date"], entry_day) if member.get("birth_date") else None
    full = "；".join([text or ""] + [t for t in tags or [] if t])
    feats = dict(extract(full)["features"])
    if temp:
        feats["temp_max"] = max(float(temp), feats.get("temp_max") or 0)
    fever_today = bool(FEVER_WORDS.search(full)) or (feats.get("temp_max") or 0) >= 37.5
    if fever_today:
        feats["fever"] = True
    past = past if past is not None else _past(member["id"], entry_day)
    notes = []
    # fever on consecutive days, counted from the journal (including today)
    if fever_today:
        fever_days_logged = {p["entry_date"] for p in past if p.get("fever")}
        streak, d = 1, entry_day - timedelta(days=1)
        while d.isoformat() in fever_days_logged:
            streak += 1
            d -= timedelta(days=1)
        if streak >= 2:
            feats["fever_days"] = max(streak, feats.get("fever_days") or 0)
            notes.append(f"日记里已经连续 {streak} 天记录发热。")
    t = triage(feats, age)
    matched = [i for i in ITEMS if re.search(i["match"], full) and (age is None or i["min_m"] <= age < i["max_m"])]
    # the same change on several days
    seen_days = {}
    for p in past:
        for mid in json.loads(p.get("matched_json") or "[]"):
            seen_days.setdefault(mid, set()).add(p["entry_date"])
    repeats = {i["id"]: len(seen_days.get(i["id"], set())) + 1 for i in matched}
    persistent = [ITEM_BY_ID[k]["title"] for k, n in repeats.items() if n >= 3]
    worsening = bool(re.search(WORSENING, full))
    if persistent:
        notes.append("最近 7 天里反复出现：" + "、".join(persistent) + "。")
    if worsening:
        notes.append("你提到情况在加重或一直没好转。")

    if t["level"] == 1:
        outcome = "danger"
    elif t["level"] == 2:
        outcome = "urgent"
    elif fever_today and age is not None and age < 3 and not feats.get("temp_max"):
        outcome = "urgent"
        notes.append("不满 3 个月的宝宝体温有点高：请马上测量，体温 ≥38℃ 要立即就医。")
    elif fever_today and age is not None and age < 6 and not feats.get("temp_max"):
        outcome = "clinic"
        notes.append("3–6 个月的宝宝体温有点高：请马上测量，体温 ≥39℃ 要在 24 小时内就医。")
    else:
        gen_only = all(r["sources"] == ["GEN"] for r in t["reasons"])
        explained = bool(matched) and gen_only and all(
            r["rule"] in ("rash", "eye", "constipation", "head_injury", "poor_feeding", "burn") for r in t["reasons"])
        if t["level"] == 3 and not explained:
            outcome = "clinic"
        elif persistent or worsening:
            outcome = "clinic"
        elif matched:
            outcome = "watch"
        else:
            outcome = "calm"
    if fever_today and not feats.get("temp_max") and outcome not in ("danger",):
        notes.append("记录里提到体温偏高，建议量一下具体度数并记下来。")
    info = OUTCOMES[outcome]
    return {
        "outcome": outcome, "title": info["title"], "color": info["color"], "lead": info["lead"],
        "level": t["level"], "action": t["action"] if outcome in ("danger", "urgent") else "",
        "reasons": t["reasons"] if outcome in ("danger", "urgent", "clinic") else [],
        "notes": notes,
        "common": [{"id": i["id"], "title": i["title"], "why": i["why"], "home": i["home"],
                    "see_doctor": i["see_doctor"], "days_seen": repeats.get(i["id"], 1)}
                   for i in matched] if outcome in ("watch", "calm", "clinic") else [],
        "watch_for": t["watch_for"],
        "fever": fever_today, "matched_ids": [i["id"] for i in matched],
        "source_note": "危险信号按国家卫健委指南、WHO、NICE 的分诊规则判断；常见小变化的说明是通用育儿常识，待导师审核。",
    }


def add_entry(member_id: int, text: str, tags=(), temp=None, entry_date: str = None) -> dict:
    m = family.member(int(member_id))
    if not m:
        raise KeyError("member not found")
    if not (text or "").strip() and not tags and not temp:
        raise ValueError("请写一句今天的情况，或点选一个标签")
    day = _day(entry_date) if entry_date else clock.today()
    if day > clock.today():
        raise ValueError("不能记录未来的日期")
    a = assess(m, text, tags, temp, day)
    eid = storage.execute(
        "INSERT INTO journal(member_id, entry_date, text, tags_json, temp, fever, outcome, matched_json, assessment_json,"
        " created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (m["id"], day.isoformat(), (text or "").strip(), json.dumps(list(tags or []), ensure_ascii=False), temp,
         int(a["fever"]), a["outcome"], json.dumps(a["matched_ids"]), json.dumps(a, ensure_ascii=False), storage.now()))
    return {"id": eid, "entry_date": day.isoformat(), "member": {"id": m["id"], "name": m["name"]}, **a}


def entries(member_id: int, days: int = 14) -> dict:
    lo = (clock.today() - timedelta(days=days - 1)).isoformat()
    rs = storage.rows("SELECT * FROM journal WHERE member_id=? AND entry_date>=? ORDER BY entry_date DESC, id DESC",
                      (member_id, lo))
    items = []
    for r in rs:
        a = json.loads(r["assessment_json"])
        items.append({"id": r["id"], "entry_date": r["entry_date"], "text": r["text"],
                      "tags": json.loads(r["tags_json"] or "[]"), "temp": r["temp"], "created_at": r["created_at"],
                      **{k: a[k] for k in ("outcome", "title", "color", "notes")}})
    timeline = []
    for i in range(6, -1, -1):
        d = (clock.today() - timedelta(days=i)).isoformat()
        day_items = [x for x in items if x["entry_date"] == d]
        worst = max(day_items, key=lambda x: OUTCOMES[x["outcome"]]["rank"]) if day_items else None
        timeline.append({"date": d, "count": len(day_items), "color": worst["color"] if worst else None,
                         "title": worst["title"] if worst else ""})
    return {"entries": items, "timeline": timeline, "quick_tags": quick_tags()}


def delete_entry(entry_id: int):
    storage.execute("DELETE FROM journal WHERE id=?", (entry_id,))


def today_summary(member_id: int):
    t = clock.today().isoformat()
    rs = storage.rows("SELECT outcome, text FROM journal WHERE member_id=? AND entry_date=? ORDER BY id DESC", (member_id, t))
    if not rs:
        return {"count": 0}
    worst = max(rs, key=lambda r: OUTCOMES[r["outcome"]]["rank"])
    return {"count": len(rs), "outcome": worst["outcome"], "title": OUTCOMES[worst["outcome"]]["title"],
            "color": OUTCOMES[worst["outcome"]]["color"], "last_text": rs[0]["text"]}
