"""SQLite storage (stdlib only). One short-lived connection per call; safe for FastAPI's threadpool.

Tables: members, relations, conditions, records, reminders, consults, diet_plans, journal, settings, audit.
Every family (account) has its own database file: db() opens the one of the account that is current
for this request (see accounts.py), so no query can reach another family's rows.
"""
import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import date, datetime

from . import accounts
from .config import settings  # noqa: F401  (re-exported for older imports)
from . import clock

_LOCK = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS members (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  relation TEXT NOT NULL,            -- relation to the account holder's family, e.g. 孩子/爸爸/妈妈/爷爷
  sex TEXT,                           -- 男 / 女
  birth_date TEXT,                    -- YYYY-MM-DD
  is_child INTEGER NOT NULL DEFAULT 0,
  preterm_weeks INTEGER,              -- gestational age at birth if preterm (optional)
  notes TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS relations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  from_id INTEGER NOT NULL REFERENCES members(id) ON DELETE CASCADE,
  to_id INTEGER NOT NULL REFERENCES members(id) ON DELETE CASCADE,
  type TEXT NOT NULL                  -- parent (from is parent of to) | spouse
);
CREATE TABLE IF NOT EXISTS conditions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  member_id INTEGER NOT NULL REFERENCES members(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  category TEXT NOT NULL,             -- chronic | allergy | genetic | acute | surgery | other
  onset TEXT,
  status TEXT,                        -- active | resolved
  source TEXT,                        -- user | record:<id> | consult:<id>
  note TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS records (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  member_id INTEGER NOT NULL REFERENCES members(id) ON DELETE CASCADE,
  visit_date TEXT,
  hospital TEXT,
  department TEXT,
  doctor TEXT,
  chief_complaint TEXT,
  diagnosis TEXT,
  treatment TEXT,
  advice TEXT,
  follow_up TEXT,
  raw_text TEXT,
  image_path TEXT,
  ocr_provider TEXT,
  verified INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reminders (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  member_id INTEGER NOT NULL REFERENCES members(id) ON DELETE CASCADE,
  record_id INTEGER REFERENCES records(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  due_date TEXT NOT NULL,
  kind TEXT NOT NULL,                 -- follow_up | recheck | vaccine | other
  status TEXT NOT NULL DEFAULT 'pending',
  notified_at TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS consults (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  member_id INTEGER REFERENCES members(id) ON DELETE SET NULL,
  state_json TEXT NOT NULL,
  result_json TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS diet_plans (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  member_id INTEGER NOT NULL REFERENCES members(id) ON DELETE CASCADE,
  week_start TEXT NOT NULL,
  plan_json TEXT NOT NULL,
  emailed_at TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS journal (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  member_id INTEGER NOT NULL REFERENCES members(id) ON DELETE CASCADE,
  entry_date TEXT NOT NULL,           -- YYYY-MM-DD the change happened
  text TEXT,
  tags_json TEXT,
  temp REAL,
  fever INTEGER NOT NULL DEFAULT 0,
  outcome TEXT NOT NULL,              -- danger | urgent | clinic | watch | calm
  matched_json TEXT,                  -- ids of common changes recognised (for trend counting)
  assessment_json TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT
);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  actor TEXT NOT NULL,
  action TEXT NOT NULL,
  target TEXT,
  detail_json TEXT,
  confirmed INTEGER NOT NULL DEFAULT 0
);
"""


def now() -> str:
    return clock.now().strftime("%Y-%m-%d %H:%M:%S")


@contextmanager
def db():
    con = sqlite3.connect(accounts.db_path(), timeout=30, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    try:
        yield con
        con.commit()
    finally:
        con.close()


def rows(sql: str, args=()) -> list:
    with db() as con:
        return [dict(r) for r in con.execute(sql, args).fetchall()]


def row(sql: str, args=()):
    r = rows(sql, args)
    return r[0] if r else None


def execute(sql: str, args=()) -> int:
    with _LOCK, db() as con:
        cur = con.execute(sql, args)
        return cur.lastrowid


def get_setting(key: str, default=None):
    r = row("SELECT value FROM settings WHERE key=?", (key,))
    return r["value"] if r else default


def set_setting(key: str, value: str) -> None:
    execute("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value))


def audit(actor: str, action: str, target: str = "", detail=None, confirmed: bool = False) -> int:
    """Record sensitive actions (registration, e-mail with health data, record import)."""
    return execute("INSERT INTO audit(ts, actor, action, target, detail_json, confirmed) VALUES(?,?,?,?,?,?)",
                   (now(), actor, action, target, json.dumps(detail or {}, ensure_ascii=False), int(confirmed)))


def age_months(birth_date: str, on: date = None) -> float:
    """Age in months (fractional) from YYYY-MM-DD."""
    if not birth_date:
        return None
    b = datetime.strptime(birth_date, "%Y-%m-%d").date()
    on = on or clock.today()
    months = (on.year - b.year) * 12 + (on.month - b.month)
    day_frac = (on.day - b.day) / 30.0
    return round(max(0.0, months + day_frac), 1)


def age_label(m: float) -> str:
    if m is None:
        return "年龄未填"
    if m < 1:
        return f"{int(round(m * 30))} 天"
    if m < 24:
        return f"{int(m)} 个月"
    y, mm = int(m // 12), int(m % 12)
    return f"{y} 岁{mm} 个月" if mm else f"{y} 岁"


# ---------------------------------------------------------------- schema + demo data
DEMO_NOTE = "演示数据（虚构家庭），可在“设置”里清空"


def init_db(seed_demo: bool = True) -> None:
    with _LOCK, db() as con:
        con.executescript(SCHEMA)
    if seed_demo and not row("SELECT id FROM members LIMIT 1"):
        seed()


def seed() -> None:
    t = now()

    def member(name, relation, sex, birth, child=False, notes=None):
        return execute("INSERT INTO members(name, relation, sex, birth_date, is_child, notes, created_at) "
                       "VALUES(?,?,?,?,?,?,?)", (name, relation, sex, birth, int(child), notes, t))

    def rel(a, b, typ="parent"):
        execute("INSERT INTO relations(from_id, to_id, type) VALUES(?,?,?)", (a, b, typ))

    def cond(mid, name, cat, onset=None, status="active", note=None):
        execute("INSERT INTO conditions(member_id, name, category, onset, status, source, note, created_at) "
                "VALUES(?,?,?,?,?,?,?,?)", (mid, name, cat, onset, status, "user", note, t))

    xy = member("小宇", "孩子", "男", "2023-03-12", True, DEMO_NOTE)
    dd = member("朵朵", "孩子", "女", "2026-06-20", True, DEMO_NOTE)
    ba = member("爸爸", "爸爸", "男", "1992-05-01")
    ma = member("妈妈", "妈妈", "女", "1993-09-15")
    ye = member("爷爷", "爷爷", "男", "1962-01-10")
    nn = member("奶奶", "奶奶", "女", "1964-07-08")
    wg = member("外公", "外公", "男", "1965-03-03")
    wp = member("外婆", "外婆", "女", "1966-11-11")
    for p in (ba, ma):
        rel(p, xy)
        rel(p, dd)
    rel(ye, ba), rel(nn, ba), rel(wg, ma), rel(wp, ma)
    rel(ba, ma, "spouse"), rel(ye, nn, "spouse"), rel(wg, wp, "spouse")

    cond(xy, "鸡蛋过敏", "allergy", "2024-05", note="吃鸡蛋后出现荨麻疹")
    cond(xy, "婴儿期湿疹", "chronic", "2023-06", "resolved")
    cond(ba, "哮喘（儿童期）", "chronic", "1998", "resolved")
    cond(ma, "过敏性鼻炎", "allergy", "2010")
    cond(ye, "高血压", "chronic", "2015")
    cond(wp, "2型糖尿病", "chronic", "2018")
    cond(wg, "G6PD缺乏症（蚕豆病）", "genetic", None, note="外公自述，幼年确诊")

    rid = execute("INSERT INTO records(member_id, visit_date, hospital, department, doctor, chief_complaint, diagnosis,"
                  " treatment, advice, follow_up, raw_text, ocr_provider, verified, created_at)"
                  " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (xy, "2026-11-14", "示例市儿童医院（演示）", "小儿呼吸科", "（演示医生）", "咳嗽3天，发热1天",
                   "急性支气管炎", "（演示数据，略）", "多饮水，注意休息；如出现呼吸急促、精神差及时就诊",
                   "一周后复诊，复查血常规", "演示病历文本", "mock", 1, t))
    execute("INSERT INTO reminders(member_id, record_id, title, due_date, kind, created_at) VALUES(?,?,?,?,?,?)",
            (xy, rid, "小宇：复诊并复查血常规（小儿呼吸科）", "2026-11-21", "recheck", t))
    set_setting("user_email", "")
    set_setting("demo_location", json.dumps({"lat": 31.2304, "lng": 121.4737, "label": "演示位置"}))
    # a few days of the daily journal so the 7-day timeline is not empty
    from datetime import timedelta
    from .agents import journal                     # imported here to avoid a circular import
    for days_ago, text in ((3, "晚上睡得不踏实，醒了两次"), (2, "今天吃得少，精神挺好"), (1, "偶尔咳几声，精神好")):
        journal.add_entry(xy, text, entry_date=(clock.today() - timedelta(days=days_ago)).isoformat())


def reset_all(seed_demo: bool = True) -> None:
    with _LOCK, db() as con:
        con.executescript("""
        DROP TABLE IF EXISTS audit; DROP TABLE IF EXISTS settings; DROP TABLE IF EXISTS diet_plans;
        DROP TABLE IF EXISTS journal;
        DROP TABLE IF EXISTS consults; DROP TABLE IF EXISTS reminders; DROP TABLE IF EXISTS records;
        DROP TABLE IF EXISTS conditions; DROP TABLE IF EXISTS relations; DROP TABLE IF EXISTS members;
        """)
    init_db(seed_demo)
