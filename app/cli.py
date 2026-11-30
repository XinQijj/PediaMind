"""Command-line interface so other agents (Claude Code, Codex, OpenClaw...) can use the same
capabilities as the web app. Every command prints JSON. Pattern after qybaihe/SYSU-Anything:
discoverable capabilities, strict inputs, and two-phase writes (prepare, then confirm).

  python -m app.cli capabilities
  python -m app.cli triage --text "3岁，发烧39度两天，精神差" [--age-months 36] [--form '{"cough": true}']
  python -m app.cli consult-start --member 1 --form '{"fever": true}' --text "..."
  python -m app.cli consult-answer --id 5 --qid q_spirit --option ok
  python -m app.cli hospitals --department 小儿呼吸科 --level 2 [--lat 31.23 --lng 121.47]
  python -m app.cli register-prepare --hospital demo-1 --department 小儿呼吸科 --slot "2026-11-17|09:00-10:00" --member 1
  python -m app.cli register-confirm --draft <id> --yes          # only after the parent said yes
  python -m app.cli diet-week --member 1
  python -m app.cli reminders [--member 1]
  python -m app.cli family-history --member 1
  python -m app.cli journal-add --member 1 --text "今天拉了一次稀便，精神很好"
  python -m app.cli journal-list --member 1

On a website with several family accounts, add --account NAME before the command
(default: the first admin account).
"""
import argparse
import json
import sys

from . import accounts, storage
from .agents import consult, diet, family, journal, navigator, records
from .agents.extract import extract
from .knowledge.departments import recommend
from .knowledge.triage_rules import triage
from .plugins import base, loader


def out(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=1, default=str))


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    loader.reload()
    ap = argparse.ArgumentParser(prog="python -m app.cli")
    ap.add_argument("--account", help="family account on a website install (default: the first admin account)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("capabilities")
    t = sub.add_parser("triage")
    t.add_argument("--text", default="")
    t.add_argument("--age-months", type=float)
    t.add_argument("--form", default="{}")
    s = sub.add_parser("consult-start")
    s.add_argument("--member", type=int)
    s.add_argument("--form", default="{}")
    s.add_argument("--text", default="")
    a = sub.add_parser("consult-answer")
    a.add_argument("--id", type=int, required=True)
    a.add_argument("--qid", required=True)
    a.add_argument("--option")
    a.add_argument("--text", default="")
    h = sub.add_parser("hospitals")
    h.add_argument("--department", default="儿科（小儿内科）")
    h.add_argument("--level", type=int, default=3)
    h.add_argument("--lat", type=float)
    h.add_argument("--lng", type=float)
    rp = sub.add_parser("register-prepare")
    rp.add_argument("--hospital", required=True)
    rp.add_argument("--department", required=True)
    rp.add_argument("--slot")
    rp.add_argument("--member", type=int)
    rp.add_argument("--lat", type=float)
    rp.add_argument("--lng", type=float)
    rc = sub.add_parser("register-confirm")
    rc.add_argument("--draft", required=True)
    rc.add_argument("--yes", action="store_true", help="the parent explicitly confirmed this booking")
    d = sub.add_parser("diet-week")
    d.add_argument("--member", type=int, required=True)
    r = sub.add_parser("reminders")
    r.add_argument("--member", type=int)
    fh = sub.add_parser("family-history")
    fh.add_argument("--member", type=int, required=True)
    ja = sub.add_parser("journal-add", help="record today's small change and get a calm, safe assessment")
    ja.add_argument("--member", type=int, required=True)
    ja.add_argument("--text", default="")
    ja.add_argument("--temp", type=float)
    ja.add_argument("--date")
    jl = sub.add_parser("journal-list")
    jl.add_argument("--member", type=int, required=True)
    jl.add_argument("--days", type=int, default=14)
    args = ap.parse_args(argv)
    acct = _pick_account(args.account)
    with accounts.use(acct):
        if acct is None:
            storage.init_db()                          # single-user install without accounts
        return _dispatch(args, sub)


def _pick_account(name):
    if name:
        a = accounts.find(name)
        if not a:
            sys.exit(f"没有账号 {name}")
        return a
    accts = accounts.all_accounts()
    return next((a for a in accts if a.is_admin), accts[0] if accts else None)


def _with_estimate(r):
    """The CLI waits for the diagnosis probabilities (the web page shows the result first and fills them in)."""
    if r.get("result") and (r["result"].get("diagnosis") or {}).get("pending"):
        r["result"].update(consult.estimate(r["consult_id"]))
    return r


def _dispatch(args, sub):
    if args.cmd == "capabilities":
        out({"commands": [c for c in sub.choices], "providers": base.all_manifests(),
             "rules": "triage is rule-first; registration and e-mail need the parent's explicit confirmation"})
    elif args.cmd == "triage":
        feats = extract(args.text)["features"]
        feats.update(json.loads(args.form))
        res = triage(feats, args.age_months)
        res["department"] = recommend(feats, args.age_months, res["level"])
        out(res)
    elif args.cmd == "consult-start":
        out(_with_estimate(consult.start(args.member, json.loads(args.form), args.text)))
    elif args.cmd == "consult-answer":
        out(_with_estimate(consult.answer(args.id, args.qid, args.option, args.text)))
    elif args.cmd == "hospitals":
        out(navigator.hospitals(args.lat, args.lng, args.department, args.level))
    elif args.cmd == "register-prepare":
        navigator.hospitals(args.lat, args.lng, args.department, 3)        # fills the hospital cache
        out(navigator.prepare(args.hospital, args.department, args.slot, args.member))
    elif args.cmd == "register-confirm":
        if not args.yes:
            out({"error": "需要家长明确同意后加 --yes 才能确认挂号"})
            return 2
        out(navigator.confirm(args.draft, True))
    elif args.cmd == "diet-week":
        out(diet.get_plan(args.member))
    elif args.cmd == "reminders":
        out(records.reminders(args.member))
    elif args.cmd == "family-history":
        out(family.family_history(args.member))
    elif args.cmd == "journal-add":
        out(journal.add_entry(args.member, args.text, (), args.temp, args.date))
    elif args.cmd == "journal-list":
        out(journal.entries(args.member, args.days))
    return 0


if __name__ == "__main__":
    sys.exit(main())
