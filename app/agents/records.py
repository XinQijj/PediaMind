"""A4 病历助手: photo of a record -> transcription draft -> parent verifies -> saved -> follow-up reminders.

Follow-up times are parsed from the doctor's own words ("3天后复诊", "1周后复查血常规",
"11月21日复查"); anything the parser cannot date is listed for the parent to set by hand.
"""
import re
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

from .. import accounts, storage
from ..plugins import base
from .extract import cn_num
from .. import clock

_N = r"(\d+|[一二两三四五六七八九十半]+)"
REL = re.compile(_N + r"\s*(?:-|～|~|至|到)?\s*(?:\d+)?\s*(天|日|周|星期|个月|月)后[，,]?\s*(?:再)?"
                 r"(复诊|复查|随诊|随访|门诊|就诊|来院|回诊|换药|拆线)?([^，。；;,\s]{0,12})")
ABS = re.compile(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号][^，。；;,\s]{0,4}?(复诊|复查|随诊|随访|就诊|换药|拆线)([^，。；;,\s]{0,12})")
WORDS = {"明天": 1, "后天": 2, "下周": 7, "下星期": 7}


def parse_follow_ups(text: str, visit_date: str) -> dict:
    """Return dated reminders and undated mentions from free text."""
    try:
        base_day = datetime.strptime(visit_date, "%Y-%m-%d").date() if visit_date else clock.today()
    except ValueError:
        base_day = clock.today()
    found, undated = [], []
    for m in REL.finditer(text or ""):
        n = cn_num(m.group(1)) or 0
        unit = m.group(2)
        days = n * {"天": 1, "日": 1, "周": 7, "星期": 7, "个月": 30, "月": 30}[unit]
        what = (m.group(3) or "复诊") + (m.group(4) or "").strip()
        found.append({"due_date": (base_day + timedelta(days=int(round(days)))).isoformat(), "what": what,
                      "source_text": m.group(0).strip()})
    for m in ABS.finditer(text or ""):
        month, day = int(m.group(1)), int(m.group(2))
        year = base_day.year + (1 if month < base_day.month else 0)
        try:
            due = date(year, month, day)
        except ValueError:
            continue
        found.append({"due_date": due.isoformat(), "what": m.group(3) + (m.group(4) or "").strip(),
                      "source_text": m.group(0).strip()})
    for w, d in WORDS.items():
        for m in re.finditer(w + r"[^，。；;,\n]{0,6}(复诊|复查|随诊|就诊)", text or ""):
            found.append({"due_date": (base_day + timedelta(days=d)).isoformat(), "what": m.group(1),
                          "source_text": m.group(0)})
    if re.search(r"必要时|不适随诊|病情变化", text or ""):
        undated.append("医嘱写有“必要时 / 不适随诊”，没有固定日期")
    seen, out = set(), []
    for f in sorted(found, key=lambda x: x["due_date"]):
        key = (f["due_date"], f["what"])
        if key not in seen:
            seen.add(key)
            out.append(f)
    return {"dated": out, "undated": undated}


def ocr(member_id: int, image_bytes: bytes, filename: str, mime: str) -> dict:
    ext = (filename.rsplit(".", 1)[-1] if "." in filename else "jpg").lower()[:5]
    ext = ext if ext in ("jpg", "jpeg", "png", "webp", "heic") else "jpg"
    path = accounts.upload_dir() / f"{clock.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}.{ext}"
    path.write_bytes(image_bytes)
    plugin = base.get("ocr")
    fields = plugin.read(image_bytes, mime or "image/jpeg")
    fu = parse_follow_ups("；".join([fields.get("follow_up", ""), fields.get("advice", "")]), fields.get("visit_date"))
    storage.audit("A4-病历", "record.ocr", f"member:{member_id}", {"provider": plugin.manifest.provider,
                                                                  "image": path.name})
    return {"member_id": member_id, "fields": fields, "follow_ups": fu, "image_path": str(path),
            "provider": plugin.manifest.to_dict(),
            "notice": "请逐项核对识别结果（尤其是诊断、医嘱和复诊时间），确认无误后再保存。"}


def _own_upload(image_path):
    """Keep a photo path only if it points into this family's own upload folder."""
    if not image_path:
        return None
    try:
        p = Path(image_path).resolve()
        return str(p) if p.parent == accounts.upload_dir().resolve() and p.is_file() else None
    except (OSError, ValueError):
        return None


def save(member_id: int, fields: dict, follow_ups: list, image_path: str = None, provider: str = "manual") -> dict:
    image_path = _own_upload(image_path)
    rid = storage.execute(
        "INSERT INTO records(member_id, visit_date, hospital, department, doctor, chief_complaint, diagnosis, treatment,"
        " advice, follow_up, raw_text, image_path, ocr_provider, verified, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (member_id, fields.get("visit_date"), fields.get("hospital"), fields.get("department"), fields.get("doctor"),
         fields.get("chief_complaint"), fields.get("diagnosis"), fields.get("treatment"), fields.get("advice"),
         fields.get("follow_up"), fields.get("raw_text"), image_path, provider, 1, storage.now()))
    m = storage.row("SELECT name FROM members WHERE id=?", (member_id,))
    made = []
    for f in follow_ups or []:
        title = f"{m['name'] if m else ''}：{f['what']}（{fields.get('hospital') or ''} {fields.get('department') or ''}）".strip()
        kind = "recheck" if "复查" in f["what"] else "follow_up"
        made.append(storage.execute(
            "INSERT INTO reminders(member_id, record_id, title, due_date, kind, created_at) VALUES(?,?,?,?,?,?)",
            (member_id, rid, title, f["due_date"], kind, storage.now())))
    storage.audit("家长", "record.save", f"member:{member_id}", {"record_id": rid, "reminders": made}, confirmed=True)
    return {"record_id": rid, "reminder_ids": made}


def list_records(member_id=None):
    if member_id:
        return storage.rows("SELECT * FROM records WHERE member_id=? ORDER BY visit_date DESC, id DESC", (member_id,))
    return storage.rows("SELECT r.*, m.name AS member_name FROM records r JOIN members m ON m.id=r.member_id "
                        "ORDER BY visit_date DESC, r.id DESC")


def reminders(member_id=None, include_done=False):
    q = "SELECT r.*, m.name AS member_name FROM reminders r JOIN members m ON m.id=r.member_id WHERE 1=1"
    args = []
    if member_id:
        q += " AND r.member_id=?"
        args.append(member_id)
    if not include_done:
        q += " AND r.status='pending'"
    out = storage.rows(q + " ORDER BY due_date", tuple(args))
    today = clock.today()
    for r in out:
        d = datetime.strptime(r["due_date"], "%Y-%m-%d").date()
        r["days_left"] = (d - today).days
    return out


def set_reminder_status(rid: int, status: str):
    storage.execute("UPDATE reminders SET status=? WHERE id=?", (status, rid))


def reminders_ics(member_id=None) -> str:
    rs = reminders(member_id)
    events = [{"title": r["title"], "date": r["due_date"], "description": "来自 PediaMind 病历本：请按医嘱复诊或复查。",
               "alarm_days": 1} for r in rs]
    return base.get("calendar").ics(events)


def due_reminder_digest(days_ahead=2):
    """Reminders due within days_ahead that were not notified yet (used by the daily job)."""
    out = [r for r in reminders() if r["days_left"] <= days_ahead and not r.get("notified_at")]
    return out
