"""A5 膳食助手: weekly meal schedule per child, following the age band of the 2022 Chinese dietary
guidelines, avoiding the child's recorded food allergies, rotating dishes, and e-mailing the plan.

The plan is deterministic for (child, week, variant) so a parent sees the same plan until they
press 换一换. An LLM is not needed; recipes come from knowledge/recipes.py.
"""
import html
import json
import random
from datetime import date, datetime, timedelta

from .. import storage
from ..knowledge.diet_guidelines import SOURCE, band_for
from ..knowledge.recipes import RECIPES
from ..plugins import base
from . import consult, family
from .. import clock

WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
SLOT_OF = {"早餐": "breakfast", "午餐": "main", "晚餐": "main", "上午加餐": "snack", "下午加餐": "snack", "加餐": "snack",
           "上午辅食": "comp", "下午辅食": "comp", "晚间辅食": "comp"}
ALLERGEN_WORDS = {"蛋": ("蛋",), "奶": ("牛奶", "奶粉", "乳"), "鱼": ("鱼",), "虾蟹": ("虾", "蟹", "海鲜"),
                  "小麦": ("小麦", "麸质", "面粉"), "大豆": ("大豆", "黄豆", "豆制品"), "花生": ("花生",),
                  "坚果": ("坚果", "核桃", "腰果", "杏仁", "榛子"), "芝麻": ("芝麻",)}


def monday(d: date = None) -> date:
    d = d or clock.today()
    return d - timedelta(days=d.weekday())


def allergen_tags(member) -> set:
    tags = set()
    for c in member.get("conditions", []):
        if c["category"] != "allergy" or c.get("status") == "resolved":
            continue
        for tag, words in ALLERGEN_WORDS.items():
            if any(w in c["name"] for w in words):
                tags.add(tag)
    return tags


def _illness_note(member_id):
    last = consult.latest(member_id)
    if not last:
        return None
    try:
        when = datetime.strptime(last["created_at"], "%Y-%m-%d %H:%M:%S")
    except (KeyError, ValueError):
        return None
    if (clock.now() - when).days > 3:
        return None
    text = json.dumps(last.get("record_draft", []), ensure_ascii=False)
    if any(w in text for w in ("呕吐", "腹泻")):
        return "最近一次问诊提到呕吐或腹泻：这几天以清淡、易消化的食物为主，少量多餐，按医生的建议调整，本周计划仅供恢复后参考。"
    if "发热" in text:
        return "最近一次问诊提到发热：注意多喝水，食物清淡易消化，胃口差时不要强迫进食。"
    return None


def generate(member_id: int, week_start: date = None, variant: int = 0) -> dict:
    m = family.member(int(member_id))
    if not m:
        raise KeyError("member not found")
    ws = week_start or monday()
    age = storage.age_months(m["birth_date"], ws) if m.get("birth_date") else None
    band = band_for(age)
    avoid = allergen_tags(m)
    plan = {"member": {"id": m["id"], "name": m["name"], "age_label": storage.age_label(age)},
            "week_start": ws.isoformat(), "band": {k: band[k] for k in ("id", "title", "principles", "daily", "note")},
            "avoid_allergens": sorted(avoid), "days": [], "notes": [], "shopping_list": [], "source": SOURCE,
            "variant": variant}
    if avoid:
        plan["notes"].append(f"已避开记录中的过敏原：{'、'.join(sorted(avoid))}。")
    ill = _illness_note(m["id"])
    if ill:
        plan["notes"].append(ill)
    if not band["meals"]:
        return plan
    rng = random.Random(f"{m['id']}-{ws.isoformat()}-{variant}")
    pool = [r for r in RECIPES if r["min_m"] <= (age or 0) < r["max_m"] and not (set(r["allergens"]) & avoid)]
    recent = {}                       # slot -> list of recently used dish names
    fish_count = 0
    shopping = {}
    for i in range(7):
        day = ws + timedelta(days=i)
        meals, iron_today = [], False
        for meal in band["meals"]:
            slot = SLOT_OF.get(meal, "main")
            cands = [r for r in pool if r["slot"] == slot] or [r for r in pool if r["slot"] == "main"]
            used = recent.setdefault(slot, [])
            weights = []
            for r in cands:
                w = 1.0
                if r["iron"] and not iron_today:
                    w += 1.5
                if "水产" in r["groups"] and fish_count < 2 and i >= 1:
                    w += 1.5
                if r["name"] in used[-{"snack": 2, "main": 6}.get(slot, 3):]:
                    w *= 0.02                            # recently eaten: almost never repeat
                if any(r["name"] == x["dish"] for x in meals):
                    w *= 0.01                            # never twice on the same day
                weights.append(w)
            if not cands:
                continue
            r = rng.choices(cands, weights=weights, k=1)[0]
            used.append(r["name"])
            iron_today = iron_today or r["iron"]
            if "水产" in r["groups"] and slot in ("main", "comp"):
                fish_count += 1
            for ing in r["ingredients"]:
                shopping[ing] = shopping.get(ing, 0) + 1
            meals.append({"meal": meal, "dish": r["name"], "groups": r["groups"], "texture": r["texture"]})
        plan["days"].append({"date": day.isoformat(), "weekday": WEEKDAYS[i], "meals": meals})
    plan["shopping_list"] = [{"item": k, "times": v} for k, v in sorted(shopping.items(), key=lambda kv: -kv[1])]
    return plan


def get_plan(member_id: int, week_start: date = None, regenerate=False) -> dict:
    ws = (week_start or monday()).isoformat()
    row = storage.row("SELECT * FROM diet_plans WHERE member_id=? AND week_start=? ORDER BY id DESC LIMIT 1",
                      (member_id, ws))
    if row and not regenerate:
        plan = json.loads(row["plan_json"])
        plan["plan_id"], plan["emailed_at"] = row["id"], row["emailed_at"]
        return plan
    variant = (json.loads(row["plan_json"]).get("variant", 0) + 1) if row else 0
    plan = generate(member_id, datetime.strptime(ws, "%Y-%m-%d").date(), variant)
    pid = storage.execute("INSERT INTO diet_plans(member_id, week_start, plan_json, created_at) VALUES(?,?,?,?)",
                          (member_id, ws, json.dumps(plan, ensure_ascii=False), storage.now()))
    plan["plan_id"], plan["emailed_at"] = pid, None
    return plan


def today(member_id: int) -> dict:
    plan = get_plan(member_id)
    t = clock.today().isoformat()
    day = next((d for d in plan["days"] if d["date"] == t), None)
    return {"member": plan["member"], "band": plan["band"], "date": t, "day": day, "notes": plan["notes"]}


def render_email(plan) -> tuple:
    who = plan["member"]["name"]
    title = f"{who}本周膳食计划（{plan['week_start']} 起）"
    rows_html, rows_txt = [], []
    meals = plan["days"][0]["meals"] if plan["days"] else []
    head = "".join(f"<th>{html.escape(m['meal'])}</th>" for m in meals)
    for d in plan["days"]:
        cells = "".join(f"<td>{html.escape(m['dish'])}</td>" for m in d["meals"])
        rows_html.append(f"<tr><td><b>{d['weekday']}</b><br>{d['date'][5:]}</td>{cells}</tr>")
        rows_txt.append(f"{d['weekday']} {d['date']}: " + "；".join(f"{m['meal']} {m['dish']}" for m in d["meals"]))
    tips = "".join(f"<li>{html.escape(t)}</li>" for t in plan["band"]["daily"] + plan["notes"])
    body = (f"<h2>{html.escape(title)}</h2><p>年龄段：{html.escape(plan['band']['title'])}</p>"
            f"<table border='1' cellpadding='6' cellspacing='0' style='border-collapse:collapse'>"
            f"<tr><th>日期</th>{head}</tr>{''.join(rows_html)}</table>"
            f"<h3>每日要点</h3><ul>{tips}</ul>"
            f"<p style='color:#666'>依据：{html.escape(plan['source'])}。本计划只是家庭膳食参考；孩子生病、过敏或有特殊饮食要求时，请遵医嘱。</p>")
    text = title + "\n\n" + "\n".join(rows_txt) + "\n\n每日要点：\n- " + "\n- ".join(plan["band"]["daily"] + plan["notes"])
    return title, text, body


def email_plan(member_id: int, to: str) -> dict:
    plan = get_plan(member_id)
    subject, text, body = render_email(plan)
    out = base.get("email").send(to, subject, text, body)
    storage.execute("UPDATE diet_plans SET emailed_at=? WHERE id=?", (storage.now(), plan["plan_id"]))
    storage.audit("A5-膳食", "email.diet_plan", to, {"member_id": member_id, "week": plan["week_start"], **out},
                  confirmed=True)
    return out
