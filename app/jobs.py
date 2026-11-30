"""Scheduled jobs: weekly diet e-mail and daily follow-up reminders.

Run from the command line (Windows Task Scheduler / cron), or let the web app run them in a
background thread with SCHEDULER_ENABLED=true:
  python -m app.jobs weekly-diet        # every Sunday evening: next week's plan for every child
  python -m app.jobs daily-reminders    # every morning: reminders due within 2 days

On a website every family account is handled in turn, each with its own data and recipient.
"""
import sys
import threading
import time
from datetime import date, datetime, timedelta

from . import accounts, storage
from .agents import diet, records
from .plugins import base
from . import clock


def weekly_diet(for_next_week=True) -> list:
    to = storage.get_setting("user_email") or ""
    out = []
    ws = diet.monday() + (timedelta(days=7) if for_next_week else timedelta(0))
    for m in storage.rows("SELECT id, name FROM members WHERE is_child=1"):
        plan = diet.get_plan(m["id"], ws)
        res = {"member": m["name"], "week_start": plan["week_start"], "days": len(plan["days"])}
        if to and plan["days"]:
            subject, text, body = diet.render_email(plan)
            res["email"] = base.get("email").send(to, subject, text, body)
            storage.execute("UPDATE diet_plans SET emailed_at=? WHERE id=?", (storage.now(), plan["plan_id"]))
            storage.audit("定时任务", "email.diet_plan", to, res, confirmed=True)
        out.append(res)
    storage.set_setting("last_weekly_diet", clock.today().isoformat())
    return out


def daily_reminders(days_ahead=2) -> dict:
    to = storage.get_setting("user_email") or ""
    due = records.due_reminder_digest(days_ahead)
    res = {"due": [{"title": r["title"], "due_date": r["due_date"]} for r in due]}
    if due and to:
        lines = [f"- {r['due_date']}（{'今天' if r['days_left'] == 0 else ('已过期' if r['days_left'] < 0 else str(r['days_left']) + ' 天后')}）"
                 f"：{r['title']}" for r in due]
        ics = base.get("calendar").ics([{"title": r["title"], "date": r["due_date"]} for r in due])
        res["email"] = base.get("email").send(to, "复诊 / 复查提醒", "PediaMind 提醒您：\n" + "\n".join(lines),
                                              attachments=[("reminders.ics", ics.encode("utf-8"), "text/calendar")])
        for r in due:
            storage.execute("UPDATE reminders SET notified_at=? WHERE id=?", (storage.now(), r["id"]))
        storage.audit("定时任务", "email.reminders", to, res, confirmed=True)
    storage.set_setting("last_daily_reminders", clock.today().isoformat())
    return res


def for_each_family(fn, *args, **kw) -> dict:
    """Run fn once per family account (or once for a single-user install without accounts)."""
    accts = accounts.all_accounts()
    if not accts:
        storage.init_db()
        return {"local": fn(*args, **kw)}
    out = {}
    for a in accts:
        with accounts.use(a):
            try:
                out[a.username] = fn(*args, **kw)
            except Exception as e:                   # one family's mail error must not stop the others
                storage.audit("定时任务", "job.error", "", {"error": f"{type(e).__name__}: {e}"})
                out[a.username] = {"error": f"{type(e).__name__}"}
    return out


def _due_jobs():
    now = clock.now()
    today = clock.today().isoformat()
    if now.hour >= 8 and storage.get_setting("last_daily_reminders") != today:
        daily_reminders()
    if now.weekday() == 6 and now.hour >= 20 and storage.get_setting("last_weekly_diet") != today:
        weekly_diet(for_next_week=True)


def _loop():
    while True:
        try:
            for_each_family(_due_jobs)
        except Exception:                            # keep the scheduler alive
            pass
        time.sleep(600)


def start_background():
    t = threading.Thread(target=_loop, name="pediamind-jobs", daemon=True)
    t.start()
    return t


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "weekly-diet":
        print(for_each_family(weekly_diet, for_next_week="--this-week" not in sys.argv))
    elif cmd == "daily-reminders":
        print(for_each_family(daily_reminders))
    else:
        print(__doc__)
