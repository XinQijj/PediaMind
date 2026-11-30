"""Live check of the local IMCS-21 model inside the running website (not part of the smoke test).

    python tests/live_local_model_check.py [--base http://127.0.0.1:8765]

Needs: the website running with LOCAL_LLM_BASE_URL set, training/serve_local_model.cmd running, and
DEMO_USERNAME / DEMO_PASSWORD in .env (the fictional demo family). Runs the demo-route consult (fever 38.6 ℃
for 2 days + cough), answers every question with the first option, prints the A1 data-driven follow-ups and
the local model's draft, then puts the demo family back (清空并放回演示家庭) and logs out.
"""
import argparse
import json
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.config import _env  # noqa: E402  (.env is loaded by app.config)


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8765")
    a = ap.parse_args()
    s = requests.Session()
    r = s.post(a.base + "/api/auth/login", json={"username": _env("DEMO_USERNAME"), "password": _env("DEMO_PASSWORD")}, timeout=20)
    r.raise_for_status()
    try:
        kid = next(m for m in s.get(a.base + "/api/members", timeout=20).json()["members"] if m["name"] == "小宇")
        t0 = time.time()
        r = s.post(a.base + "/api/consult/start", timeout=60, json={
            "member_id": kid["id"], "form": {"fever": True, "temp_max": 38.6, "fever_days": 2, "cough": True},
            "free_text": "昨天开始发烧，晚上咳得比较多，精神还可以，吃饭比平时少一点"}).json()
        asked, t_q = [], time.time()
        print(f"start (local model reads the parent's words): {t_q - t0:.1f} s")
        while r.get("question"):
            q = r["question"]
            asked.append((q["text"], time.time() - t_q, q["qid"]))
            body = {"qid": q["qid"], "option_id": q["options"][0]["id"]} if q["options"] else {"qid": q["qid"], "text": "不清楚"}
            t_q = time.time()
            r = s.post(a.base + f"/api/consult/{r['consult_id']}/answer", json=body, timeout=180).json()
        res = r["result"]
        print(f"triage: {res['triage']['title']} | department: {res['department']['department']} | "
              f"{len(asked)} questions | {time.time() - t0:.0f} s in total")
        for t, sec, qid in asked:
            if qid.startswith("q_imcs"):
                print(f"  data-driven follow-up ({sec:.1f} s to prepare): {t}")
        sm, dx = res.get("summary") or {}, res.get("diagnosis") or {}
        print("summary: has", sm.get("has"), "| not", sm.get("not"), "|", "；".join(sm.get("facts", [])))
        if dx.get("status") == "ok":
            for i, d in enumerate([dx["primary"]] + dx["others"]):
                print(f"  diagnosis {i + 1}. {d['name']} ({d['p']:.0%})  basis {d['basis']}")
            for d in dx["differential"]:
                print(f"  differential {d['name']} ({d['p']:.0%}): {d['reason']}")
            print("  exams", [e["name"] for e in dx["exams"]], "| severity", dx["severity"])
            print("  cross-check:", dx.get("review"))
        else:
            print("  diagnosis:", dx)
        ai = res.get("ai_draft")
        print("local model draft:", json.dumps(ai, ensure_ascii=False, indent=1))
        ok = bool(ai and not ai.get("error") and ai.get("symptoms"))
        print("RESULT:", "OK" if ok else "NO LOCAL MODEL DRAFT")
        return 0 if ok else 1
    finally:
        s.post(a.base + "/api/reset", json={"seed_demo": True}, timeout=30)
        s.post(a.base + "/api/auth/logout", timeout=10)


if __name__ == "__main__":
    sys.exit(main())
