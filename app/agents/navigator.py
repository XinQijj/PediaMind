"""A3 就医导航: after the consult, where to go, which department, and how to book.

Location comes from the browser (navigator.geolocation) or the demo location; this module never
asks for an address. Registration is two-phase (prepare -> parent confirms) and fully audited.
"""
import json

from .. import storage
from ..knowledge.departments import DEPARTMENTS
from ..plugins import base
from . import family

_HOSPITAL_CACHE = {}


def demo_location():
    return json.loads(storage.get_setting("demo_location") or '{"lat": 31.2304, "lng": 121.4737, "label": "演示位置"}')


def hospitals(lat=None, lng=None, department="儿科（小儿内科）", level=3):
    loc = {"lat": lat, "lng": lng, "label": "你的位置"} if lat is not None and lng is not None else demo_location()
    keywords = DEPARTMENTS.get(department, ([department], ""))[0]
    plugin = base.get("hospitals")
    hs = plugin.search(float(loc["lat"]), float(loc["lng"]), keywords, int(level))
    for h in hs:
        _HOSPITAL_CACHE[h["id"]] = h
    tips = []
    if int(level) == 1:
        tips.append("危急情况（抽搐不停、呼吸困难、叫不醒）请直接拨打 120，不要自行驾车。")
        tips.append("只列出有 24 小时儿科急诊的医院；地图数据请先电话确认。")
    if department not in ("儿科急诊",):
        tips.append("没有该专科的医院，可以先挂儿科（小儿内科）。")
    return {"location": loc, "department": department, "level": int(level), "hospitals": hs, "tips": tips,
            "provider": plugin.manifest.to_dict()}


def slots(hospital_id, department):
    h = _HOSPITAL_CACHE.get(hospital_id)
    if not h:
        raise KeyError("请先查询附近医院")
    return {"hospital": h, "department": department, "slots": base.get("registration").slots(h, department),
            "provider": base.get("registration").manifest.to_dict()}


def prepare(hospital_id, department, slot_id, member_id):
    h = _HOSPITAL_CACHE.get(hospital_id)
    if not h:
        raise KeyError("请先查询附近医院")
    m = family.member(int(member_id)) if member_id else {"name": "孩子", "age_label": ""}
    reg = base.get("registration")
    slot = next((s for s in reg.slots(h, department) if s["slot_id"] == slot_id), None) if slot_id else None
    return reg.prepare(h, department, slot, {"name": m["name"], "age_label": m.get("age_label")})


def confirm(draft_id, confirmed):
    return base.get("registration").confirm(draft_id, bool(confirmed))
