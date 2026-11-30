"""Child memory: what PediaMind remembers about a child from one consultation to the next.

Everything stays in this family's own database on this machine, each item with its date and where it came from.
  facts     values the parent confirmed for the child's file (weight; table facts). A fact is used only while
            fresh (WEIGHT_FRESH_DAYS, shorter for babies), and the record says when it was measured.
  episode   the child's last finished consultation within EPISODE_DAYS. On a return visit the parent is first
            asked whether it is the same illness; if so the new consultation starts from what was learned:
              - symptoms and answers already known are not asked again (the question model and the knowledge
                base see them as known, marked as last time's);
              - symptoms the child HAD may have gone away, so they are re-checked in ONE question (recheck);
              - the days add up (fever on day 5 counts as 5 days, so the fever-5-days rules can fire);
              - medicines suggested last time are asked about ("used? did it help?");
              - danger signs are always screened again (they are never carried over).
  history   earlier illnesses over the last year: the number of wheezing illnesses (recurrent wheeze is a reason
            to have a paediatrician assess for asthma).
Allergies and long-term conditions were already remembered before this module (conditions table,
family.family_history); they keep working as before.

carry() / apply_recheck() are the return-visit policy. The website (consult.py) and the with/without-memory test
(training/eval_memory.py) both use them, so the test measures what the website does.
"""
import json
import re
from datetime import datetime, timedelta

from .. import clock, storage
from ..knowledge import inquiry

EPISODE_DAYS = 14
HISTORY_DAYS = 365
WEIGHT_FRESH_DAYS = 90
WEIGHT_FRESH_DAYS_INFANT = 30          # under 1 year old a weight goes out of date sooner
WHEEZE = ("喘息", "喘憋")
RECURRENT_WHEEZE = 3                   # this illness included: the 3rd wheezing illness within a year is pointed out
DURATION_KEYS = ("symptom_days", "fever_days", "cough_days")

SCHEMA = """
CREATE TABLE IF NOT EXISTS facts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  member_id INTEGER NOT NULL REFERENCES members(id) ON DELETE CASCADE,
  key TEXT NOT NULL,                  -- weight_kg
  value TEXT NOT NULL,
  observed_at TEXT NOT NULL,          -- YYYY-MM-DD HH:MM:SS
  source TEXT,                        -- consult:<id> | user
  created_at TEXT NOT NULL
);
"""


# ---------------------------------------------------------------- the return-visit policy
def carry(prev_known: dict, main=()) -> tuple:
    """Return visit of the same illness. prev_known: {IMCS symptom: "1"/"0"/"2"} learned last time;
    main: what the parent says the child has now. Returns (known to start from, symptoms to re-check):
    everything learned is kept, and the symptoms the child had (except what the parent just said) are re-checked
    in one question because they may have gone away."""
    known = dict(prev_known)
    for s in main:
        known[s] = "1"
    recheck = [s for s, lab in prev_known.items() if lab == "1" and s not in main]
    return known, recheck


def apply_recheck(known: dict, recheck, still: dict) -> dict:
    """still: {symptom: label} from the parent's answer. A re-checked symptom the answer does not mention becomes
    "不确定" (unsure) rather than staying "有"."""
    for s in recheck:
        known[s] = still.get(s, "2")
    return known


def recheck_text(recheck) -> str:
    return f"上次说孩子有：{'、'.join(inquiry.show(s) for s in recheck)}。现在这些还有吗？"


ALIAS = {"发热": ("发烧", "烧", "体温"), "咳嗽": ("咳",), "鼻流涕": ("鼻涕", "流涕"), "鼻塞": ("鼻子堵", "鼻子不通"),
         "腹泻": ("拉肚子", "拉稀", "腹泻"), "稀便": ("拉稀", "大便稀"), "呕吐": ("吐",), "喘息": ("喘",),
         "皮疹": ("疹",), "痰": ("痰",), "咽喉不适": ("嗓子",), "腹痛": ("肚子疼", "肚子痛"), "精神软": ("精神",)}
_GONE = re.compile(r"好了|没了|没有了|退了|消了|不(?:再)?(?:发烧|发热|烧|咳嗽|咳|吐|拉|流鼻涕|流涕|流|喘|痒)了|不再|已经没|恢复")


def read_recheck(recheck, text: str) -> dict:
    """The parent's own words about the re-checked symptoms ("咳嗽还有，烧退了") -> {symptom: label}.
    A symptom is matched by its name in a clause; the clause says it is gone (好了/退了/没了...) or still there."""
    out = {}
    for clause in re.split(r"[，,。；;！!\s]+", text or ""):
        for s in recheck:
            if any(w in clause for w in (s, inquiry.show(s), *ALIAS.get(s, ()))):
                out[s] = "0" if _GONE.search(clause) else "1"
    return out


def add_days(features: dict, days: float, still_fever: bool) -> dict:
    """Duration features of last time + the days since; fever days only while the fever goes on. The illness itself
    (symptom_days) has lasted at least as long as its longest-known symptom, so it is carried even when last time
    only the fever or cough days were known (otherwise "when did it start?" would be asked again)."""
    out, known = {}, {}
    for k in DURATION_KEYS:
        v = features.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            known[k] = v
            if k == "fever_days" and not still_fever:
                continue
            out[k] = round(v + days, 1)
    if known and "symptom_days" not in out:
        out["symptom_days"] = round(max(known.values()) + days, 1)
    return out


# ---------------------------------------------------------------- what is remembered (database)
def init():
    with storage.db() as con:
        con.executescript(SCHEMA)


def _dt(s: str) -> datetime:
    return datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S")


def remember_weight(member_id: int, kg: float, source: str, observed_at: str = None) -> int:
    init()
    return storage.execute("INSERT INTO facts(member_id, key, value, observed_at, source, created_at) VALUES(?,?,?,?,?,?)",
                           (member_id, "weight_kg", f"{kg:g}", observed_at or storage.now(), source, storage.now()))


def weight(member_id: int, age_months=None, now: datetime = None):
    """The latest weight the parent confirmed, while fresh: {"kg", "date", "days_ago", "source"} or None."""
    if not member_id:
        return None
    init()
    r = storage.row("SELECT * FROM facts WHERE member_id=? AND key='weight_kg' ORDER BY observed_at DESC, id DESC LIMIT 1",
                    (member_id,))
    if not r:
        return None
    now = now or clock.now()
    age = (now - _dt(r["observed_at"])).total_seconds() / 86400
    fresh = WEIGHT_FRESH_DAYS_INFANT if (age_months is not None and age_months < 12) else WEIGHT_FRESH_DAYS
    if age > fresh:
        return None
    return {"kg": float(r["value"]), "date": r["observed_at"][:10], "days_ago": round(age, 1), "source": r["source"]}


def last_episode(member_id: int, now: datetime = None, exclude_id: int = None):
    """The child's latest finished consultation within EPISODE_DAYS: {"consult_id", "created_at", "days_ago",
    "state", "result"} or None."""
    if not member_id:
        return None
    now = now or clock.now()
    since = (now - timedelta(days=EPISODE_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
    rec = storage.row("SELECT * FROM consults WHERE member_id=? AND result_json IS NOT NULL AND created_at>=? AND id!=? "
                      "ORDER BY id DESC LIMIT 1", (member_id, since, exclude_id or -1))
    if not rec:
        return None
    return {"consult_id": rec["id"], "created_at": rec["created_at"],
            "days_ago": round((now - _dt(rec["created_at"])).total_seconds() / 86400, 1),
            "state": json.loads(rec["state_json"]), "result": json.loads(rec["result_json"])}


def wheeze_illnesses(member_id: int, now: datetime = None, exclude_id: int = None) -> int:
    """Earlier illnesses (consultations, return visits of one illness counted once) with wheezing in the last year."""
    if not member_id:
        return 0
    now = now or clock.now()
    since = (now - timedelta(days=HISTORY_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
    n = 0
    for rec in storage.rows("SELECT id, state_json FROM consults WHERE member_id=? AND result_json IS NOT NULL "
                            "AND created_at>=? AND id!=?", (member_id, since, exclude_id or -1)):
        st = json.loads(rec["state_json"])
        if (st.get("memory") or {}).get("same_illness"):
            continue                                   # a return visit: its illness is counted at its first visit
        f = st.get("features") or {}
        known = st.get("known_final") or {}
        if f.get("wheeze") or any(known.get(s) == "1" for s in WHEEZE):
            n += 1
    return n
