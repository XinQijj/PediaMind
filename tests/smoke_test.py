"""End-to-end smoke test: starts the app on a temporary data folder and walks every feature.

Usage (from the pediamind folder):  python tests/smoke_test.py
Exit code 0 = all checks passed. Always uses the demo providers (no API cost), whatever .env says.
Also covers the website parts: sign-up with invite code, login, per-family data isolation, CSRF,
password lockout, password change, account deletion, CLI/jobs with several accounts.
"""
import json
import os
import re
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import sys
import tempfile
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
PORT = int(os.environ.get("SMOKE_PORT", "8799"))
BASE = f"http://127.0.0.1:{PORT}"
INVITE = "smoke-invite-code"
results = []
SESSION = requests.Session()                     # family A (first account = admin)


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name + (f"  — {detail}" if detail and not cond else ""))


def j(method, path, sess=None, **kw):
    r = (sess or SESSION).request(method, BASE + path, timeout=30, **kw)
    r.raise_for_status()
    return r.json() if "json" in r.headers.get("content-type", "") else r.text


class FakeLocalModel(BaseHTTPRequestHandler):
    """Stands in for the IMCS-21 model server (OpenAI-compatible) so the integration is tested offline."""
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        prompt = body["messages"][-1]["content"]
        if body.get("model") == "pediamind-ask":      # question model: beam-search answers, best first
            beams = ["症状：头孢\n问题：吃过头孢吗？", "症状：鼻塞\n问题：鼻子堵吗？", "症状：痰\n问题：有痰吗？"]
            return self._send([{"message": {"role": "assistant", "content": b}} for b in beams])
        if "测试标记" in prompt:      # a danger sign the rules did not catch
            out = {"症状": {"发热": "有", "抽搐": "有"}, "病历": {"主诉": "发热2天。", "现病史": "患儿发热2天，伴抽搐。",
                                                         "辅助检查": "暂缺。", "既往史": "不详。", "诊断": "热性惊厥。", "建议": "急诊。"}}
        else:
            out = {"症状": {"发热": "有", "咳嗽": "有", "痰": "有", "呕吐": "没有"},
                   "病历": {"主诉": "发热伴咳嗽2天。", "现病史": "患儿2天前出现发热，最高39.2℃，伴咳嗽。建议口服布洛芬混悬液每次5毫升。",
                            "辅助检查": "暂缺。", "既往史": "鸡蛋过敏。", "诊断": "支气管肺炎。", "建议": "口服抗生素。"}}
        self._send([{"message": {"role": "assistant", "content": json.dumps(out, ensure_ascii=False)}}])

    def _send(self, choices):
        data = json.dumps({"choices": choices}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


def run_consult(member_id, form, text, choose=None):
    choose = choose or {}
    choose.setdefault("q_mem_same", "new")     # a child's consultations follow each other: a new illness unless said
    r = j("POST", "/api/consult/start", json={"member_id": member_id, "form": form, "free_text": text})
    asked = []
    while r.get("question"):
        q = r["question"]
        asked.append(q["qid"])
        if q["qid"] in choose and isinstance(choose[q["qid"]], tuple):
            r = j("POST", f"/api/consult/{r['consult_id']}/answer", json={"qid": q["qid"], "text": choose[q["qid"]][0]})
            continue
        opt = choose.get(q["qid"]) or (q["options"][0]["id"] if q["options"] else None)
        body = {"qid": q["qid"], "option_id": opt} if opt else {"qid": q["qid"], "text": "不清楚"}
        r = j("POST", f"/api/consult/{r['consult_id']}/answer", json=body)
    return r, asked


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    tmp = tempfile.mkdtemp(prefix="pediamind-smoke-")
    # demo providers only: deterministic, offline, no API cost (real values in .env are overridden)
    env = dict(os.environ, PEDIAMIND_DATA_DIR=tmp, LLM_PROVIDER="mock", OCR_PROVIDER="mock", EMAIL_PROVIDER="outbox",
               HOSPITAL_PROVIDER="mock", REGISTRATION_PROVIDER="mock", SCHEDULER_ENABLED="false",
               SIGNUP_MODE="invite", INVITE_CODE=INVITE, PYTHONIOENCODING="utf-8")
    fake = ThreadingHTTPServer(("127.0.0.1", 0), FakeLocalModel)
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    env["LOCAL_LLM_BASE_URL"] = f"http://127.0.0.1:{fake.server_address[1]}/v1"

    def cli(*args):
        return subprocess.run([sys.executable, *args], cwd=ROOT, env=env, capture_output=True, text=True,
                              encoding="utf-8", timeout=120)

    # a single-user install made by the CLI before any account exists: the first account must adopt it
    pre = cli("-m", "app.cli", "reminders")
    check("CLI works before any account exists", pre.returncode == 0 and "复诊" in pre.stdout, pre.stderr[-300:])
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(PORT)], cwd=ROOT, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(60):
            try:
                if requests.get(BASE + "/api/health", timeout=1).ok:
                    break
            except requests.RequestException:
                time.sleep(0.5)
        check("server starts", requests.get(BASE + "/api/health", timeout=5).ok)

        # ---------------- website: log in first
        r = requests.get(BASE + "/api/members", timeout=10)
        check("API needs login", r.status_code == 401 and r.json().get("login_required"))
        check("pages and static files stay public", requests.get(BASE + "/", timeout=10).ok and
              requests.get(BASE + "/static/app.js", timeout=10).ok)
        cfg = j("GET", "/api/auth/config")
        check("sign-up config: invite mode, local data waiting", cfg["signup"]["mode"] == "invite" and cfg["signup"]["legacy_data"])
        bad = SESSION.post(BASE + "/api/auth/register", json={"username": "家长A", "password": "pw-family-a-1",
                                                              "invite_code": "wrong", "consent": True}, timeout=10)
        check("wrong invite code rejected", bad.status_code == 403)
        bad = SESSION.post(BASE + "/api/auth/register", json={"username": "家长A", "password": "pw-family-a-1",
                                                              "invite_code": INVITE, "consent": False}, timeout=10)
        check("sign-up needs privacy consent", bad.status_code == 400)
        rr = SESSION.post(BASE + "/api/auth/register", json={"username": "家长A", "password": "pw-family-a-1",
                                                             "invite_code": INVITE, "consent": True}, timeout=30)
        reg = rr.json()
        check("first account is admin and adopts local data", rr.ok and reg["account"]["is_admin"] and reg["adopted_local_data"])
        sc = rr.headers.get("set-cookie", "").lower()
        check("session cookie is HttpOnly + SameSite=Lax", "httponly" in sc and "samesite=lax" in sc, sc)
        acct_a = reg["account"]

        members = j("GET", "/api/members")["members"]
        kid = next(m for m in members if m["name"] == "小宇")
        baby = next(m for m in members if m["name"] == "朵朵")
        check("demo family seeded", len(members) == 8)
        dash = j("GET", f"/api/dashboard?member_id={kid['id']}")
        check("dashboard", dash["member"]["name"] == "小宇" and dash["today_diet"] is not None)

        r, asked = run_consult(kid["id"], {"fever": True, "temp_max": 39.2, "fever_days": 2, "cough": True},
                               "昨天开始发烧，晚上咳得厉害，精神还可以", {"q_feeding": "less", "q_weight": ("13公斤",)})
        res = r["result"]
        med = res.get("medication") or {}
        fev = next((x for x in med.get("items", []) if x["class"] == "退热药"), None)
        check("medication: the model suggests drug classes; 退热药 with a weight-based dose (13 kg: 130-195 mg)",
              med.get("status") == "ok" and fev and any("130～195 mg" in d for d in fev["dose"]), str(med)[:300])
        check("medication: prescription classes never carry a dose",
              all(not x["dose"] and "处方药" in x["how"] for x in med.get("items", []) if x["rx"]), str(med)[:300])
        check("consult: reassurance not re-asked", "q_spirit" not in asked, str(asked))
        check("consult: fever+cough -> clinic level", res["triage"]["level"] == 3, res["triage"]["title"])
        check("consult: respiratory department", res["department"]["department"] == "小儿呼吸科", res["department"]["department"])
        check("consult: allergy and family history in draft",
              any("鸡蛋过敏" in l["text"] for s in res["record_draft"] for l in s["lines"]) and
              any(s["title"] == "家族史" for s in res["record_draft"]))
        check("consult: A2 removed nothing / no advice", not res["a2_review"]["removed"])
        check("A1 asks data-driven follow-ups (IMCS-21)", "q_imcs1" in asked and "q_imcs2" in asked, str(asked))
        fu = [t["text"] for t in res["transcript"] if t["role"] == "a1" and t["qid"].startswith("q_imcs")]
        sys.path.insert(0, str(ROOT))
        from app.knowledge import inquiry
        check("follow-ups are plain questions (no data notes); danger sign first",
              not any(re.search(r"IMCS|数据依据|问诊里", t) for t in fu)
              and fu[0] in {inquiry.PHRASE.get(x) for x in inquiry.DANGER}, str(fu)[:300])
        check("local model read the parent's words first: 痰 / 呕吐 not re-asked",
              not any(t.startswith(("有没有痰", "有没有吐")) for t in fu), str(fu)[:300])
        check("question model picks among knowledge-base candidates (鼻塞, its 2nd beam)",
              any(t.startswith("鼻子堵不堵") for t in fu) and not any("头孢" in t for t in fu), str(fu)[:300])
        check("history questions are always asked (no total cap cuts allergy or weight)",
              {"q_meds", "q_allergy", "q_weight"} <= set(asked), str(asked))
        sig = {"share": 0.12, "danger": True, "entity": "急性支气管炎", "p": 0.9, "flips": [False] * 5}
        rules = {"max": 10, "open": 0.15, "settled": "p>=0.7", "settled_share": 0.3}
        check("stop rule: a danger sign is asked even when little else is left, the bound still holds",
              inquiry.stop_reason(sig, 2, rules) is None and inquiry.stop_reason(sig, 10, rules) == "max")
        sig.update(danger=False, share=0.25)
        check("stop rule: settled diagnosis + nothing common left -> stop; unsettled -> keep asking past 5",
              inquiry.stop_reason(sig, 1, rules) == "diagnosis_settled"
              and inquiry.stop_reason({**sig, "p": 0.4}, 6, rules) is None
              and inquiry.stop_reason({**sig, "p": 0.4, "share": 0.1}, 6, rules) == "nothing_likely_left")
        check("summary says why the follow-ups ended", (res.get("summary") or {}).get("followup_stop") in
              ("max", "no_candidate", "nothing_likely_left", "diagnosis_settled"), str(res.get("summary"))[:200])
        check("follow-up answers reach the draft",
              any(l["text"].startswith("追问结果") for s in res["record_draft"] for l in s["lines"]))
        ai = res.get("ai_draft") or {}
        check("local model draft attached", bool(ai.get("symptoms")) and set(ai.get("report", {})) == {"主诉", "现病史", "辅助检查", "既往史"},
              str(ai)[:200])
        check("local model: diagnosis hidden, medication sentence removed",
              "诊断" not in ai.get("report", {}) and ai.get("removed") and "布洛芬" not in json.dumps(ai["report"], ensure_ascii=False))
        sm, dx = res.get("summary") or {}, res.get("diagnosis") or {}
        check("summary lists what the consult found", {"发热", "咳嗽"} <= set(sm.get("has", [])) and sm.get("followups", 0) >= 2, str(sm)[:200])
        dxs = json.dumps(dx, ensure_ascii=False)
        check("diagnosis: a respiratory primary diagnosis with 诊断依据, differential, exams and severity",
              dx.get("status") == "ok" and dx["primary"]["disease"] in ("小儿发热", "上呼吸道感染", "小儿感冒", "小儿支气管炎", "小儿咳嗽")
              and dx["primary"]["basis"] and dx["differential"] and all(d["reason"] for d in dx["differential"])
              and any(e["name"] == "血常规" for e in dx["exams"]) and dx["severity"].startswith("轻到中度"), dxs[:400])
        like = dx.get("likelihood") or []
        check("diagnosis shows how likely each diagnosis is (calibrated, sums to <= 100 %)",
              dx.get("scope") == "common" and dx["primary"]["p"] and like and all(0 < x["p"] <= 1 for x in like)
              and abs(sum(x["p"] for x in like) + dx["other_p"] - 1) < 0.02, str(like)[:200])
        check("diagnosis page never cites the dataset, no hedging, no medication",
              not re.search(r"IMCS|数据集|不是确诊|仅供参考|布洛芬|抗生素|口服|毫升", dxs), dxs[:300])
        check("local model cross-checks: its 支气管肺炎 is among the listed diagnoses",
              (dx.get("review") or {}).get("text", "").find("支气管肺炎") > 0
              and "支气管肺炎" in [dx["primary"]["name"]] + [x["name"] for x in dx["others"] + dx["differential"]], str(dx.get("review")))
        dsec = next((s for s in res["record_draft"] if s["title"] == "初步诊断"), None)
        check("record draft ends with the diagnosis", dsec is res["record_draft"][-1] and dsec["lines"][0]["text"].startswith("1. "),
              str(dsec)[:200])

        r, _ = run_consult(kid["id"], {"fever": True, "temp_max": 38.5, "fever_days": 2}, "发烧两天，测试标记")
        check("danger sign added by the local model escalates triage",
              r["result"]["triage"]["level"] == 1 and "抽搐" in json.dumps(r["result"]["ai_draft"]["added"], ensure_ascii=False),
              str(r["result"]["triage"]["title"]))

        r, _ = run_consult(kid["id"], {"seizure": True, "fever": True, "temp_max": 39.0}, "")
        check("emergency: seizure stops at once", r["phase"] == "emergency" and r["result"]["triage"]["level"] == 1)
        edx = r["result"].get("diagnosis") or {}
        enames = [edx.get("primary", {}).get("name")] + [x["name"] for x in edx.get("others", []) + edx.get("differential", [])]
        check("emergency still gets a diagnosis first: 热性惊厥 vs 中枢神经系统感染, severity 危重",
              edx.get("status") == "ok" and edx.get("scope") == "broad" and "热性惊厥" in enames
              and "中枢神经系统感染（脑炎或脑膜炎）" in enames and edx["severity"].startswith("危重")
              and any(e["name"].startswith("腰椎穿刺") or e["name"].startswith("必要时腰椎穿刺") for e in edx["exams"]), str(edx)[:300])
        check("emergency diagnosis: no LLM -> guideline list without made-up numbers, no medication",
              "暂不可用" in edx.get("method", "") and all(x["p"] is None for x in edx.get("likelihood", []))
              and not re.search(r"布洛芬|抗生素|口服|毫升|地西泮", json.dumps(edx, ensure_ascii=False)), edx.get("method"))
        from app.agents import broad_dx
        names = {"热性惊厥": "guideline", "中枢神经系统感染（脑炎或脑膜炎）": "guideline"}
        est = broad_dx.parse({"诊断": [{"名称": "热性惊厥", "概率": 0.5, "依据": "发热时抽搐"},
                                       {"名称": "中枢神经系统感染", "概率": 0.3},
                                       {"名称": "流行性乙型脑炎", "概率": 0.1, "对应候选": "中枢神经系统感染（脑炎或脑膜炎）",
                                        "检查": ["脑脊液检查", "口服药物试验"]},
                                       {"名称": "口服地西泮后观察", "概率": 0.05}], "其他": 0.2}, names)
        jy = (est or {"items": [{}] * 3})["items"][2]
        check("LLM answer is checked: specific diagnoses linked to their candidate, treatment dropped, sums to 1",
              [x["name"] for x in est["items"]] == ["热性惊厥", "中枢神经系统感染（脑炎或脑膜炎）", "流行性乙型脑炎"]
              and jy["kind"] == "llm" and jy["link"] == "中枢神经系统感染（脑炎或脑膜炎）" and jy["exams"] == ["脑脊液检查"]
              and abs(sum(x["p"] for x in est["items"]) + est["other"] - 1) < 0.01, str(est))
        from app.agents import consult
        from app.knowledge import critical_dx
        st = {"features": {"seizure": True, "fever": True, "temp_max": 39.0}, "free_text": "", "age_months": 30,
              "triage": {"level": 1}, "phase": "emergency"}
        conds = critical_dx.match(st["features"], 30)
        cn = {c["name"]: "guideline" for c in conds}
        orig = broad_dx.estimate
        try:
            broad_dx.estimate = lambda *a: broad_dx.parse({"诊断": [{"名称": "热性惊厥", "概率": 0.7, "依据": "发热时抽搐"}],
                                                            "其他": 0.3}, cn)
            d1 = consult._broad_diagnosis(st, {}, None, {}, conds)
            broad_dx.estimate = lambda *a: broad_dx.parse({"诊断": [
                {"名称": "热性惊厥", "概率": 0.6}, {"名称": "流行性乙型脑炎", "概率": 0.2, "对应候选": "中枢神经系统感染（脑炎或脑膜炎）",
                                                "依据": "高热、抽搐", "检查": ["乙脑抗体"]}], "其他": 0.2}, cn)
            d2 = consult._broad_diagnosis(st, {}, None, {}, conds)
        finally:
            broad_dx.estimate = orig
        cns = next((x for x in d1["differential"] if x["name"].startswith("中枢神经系统感染")), None)
        check("a serious guideline condition the estimate left out stays as a differential (no number)",
              cns is not None and cns["p"] is None and [x["name"] for x in d1["likelihood"]] == ["热性惊厥"], str(d1["differential"])[:200])
        jy = next((x for x in d2["differential"] if x["name"] == "流行性乙型脑炎"), None)
        check("a more specific diagnosis carries its guideline condition and its curated exams, no duplicate",
              jy is not None and jy["p"] == 0.2 and "属于危重情况" in jy["reason"]
              and not any(x["name"].startswith("中枢神经系统感染") for x in d2["differential"])
              and any(e["name"].startswith("腰椎穿刺") for e in d2["exams"])
              and not any(e["name"] == "乙脑抗体" for e in d2["exams"]), str(d2["exams"])[:200])
        from app.config import settings as cfg
        ready = cfg.llm_ready
        try:
            cfg.llm_ready = lambda: True
            broad_dx.estimate = lambda *a: broad_dx.parse({"诊断": [{"名称": "热性惊厥", "概率": 0.7}], "其他": 0.3}, cn)
            d3 = consult._broad_diagnosis(st, {}, None, {}, conds, llm_now=False)
            d4 = consult._broad_diagnosis(st, {}, None, {}, conds, llm_now=True)
        finally:
            cfg.llm_ready, broad_dx.estimate = ready, orig
        check("emergency page is not held up by the LLM: list first (pending), probabilities in the second step",
              d3["pending"] and all(x["p"] is None for x in d3["likelihood"]) and "正在估计" in d3["method"]
              and not d4["pending"] and d4["likelihood"][0]["p"] == 0.7, d3["method"])
        e = j("POST", f"/api/consult/{r['consult_id']}/estimate")
        check("estimate endpoint returns the stored diagnosis and record draft",
              e["diagnosis"]["status"] == "ok" and e["record_draft"][-1]["title"] == "初步诊断"
              and r["result"]["consult_id"] == r["consult_id"], str(e)[:200])
        emed = r["result"].get("medication") or {}
        check("emergency: drugs still listed, with a go-to-hospital-now reminder",
              emed.get("status") == "ok" and emed["items"] and emed.get("urgent") is True and "立即就医" in emed.get("urgent_note", ""),
              str(emed)[:300])
        from app.knowledge import medication as M
        check("weight parsing: 公斤 / 斤 / bare number = 公斤 / implausible -> none",
              [M.parse_weight(w, 30) for w in ("12公斤", "24斤", "12", "120", "不清楚")] == [12.0, 12.0, 12.0, None, None])
        d = M.dose("退热药", 12.5, 30, ())
        check("antipyretic dose stays inside the guideline range (G04: 10-15 / 5-10 mg/kg), rounded inward",
              "125～185 mg" in d[0] and "65～125 mg" in d[1], str(d))
        check("no ibuprofen under 6 months or with an ibuprofen allergy",
              len(M.dose("退热药", 7, 4, ())) == 1 and len(M.dose("退热药", 12, 30, ["布洛芬过敏"])) == 1)
        pr = {c: 0.1 for c in M.INFO}
        pr.update({"抗生素": 0.45, "退热药": 0.3})
        check("prescription classes need the model to be at least 50% sure", M.suggest(pr) == ["退热药"], str(M.suggest(pr)))
        cd = M.card(["退热药", "抗生素"], pr, 3, None, 30, ["青霉素过敏"], "上呼吸道感染")
        abx = cd["items"][1]
        check("no weight -> no dose; antibiotics: allergy and 'usually viral' warnings, no dose",
              not cd["items"][0]["dose"] and "体重" in cd["items"][0]["how"] and not abx["dose"]
              and any("过敏" in c for c in abx["cautions"]) and any("病毒" in c for c in abx["cautions"]), str(cd)[:300])
        rd, _ = run_consult(kid["id"], {"diarrhea": True}, "拉肚子两天，一天五六次稀水便", {"q_weight": ("12公斤",)})
        ors = next((x for x in (rd["result"].get("medication") or {}).get("items", []) if x["class"] == "口服补液盐"), None)
        check("diarrhea: oral rehydration always listed (WHO plan A), with the age-based amount",
              rd["result"]["triage"]["level"] > 1 and ors and ors["guideline"] and ors["dose"], str(rd["result"].get("medication"))[:300])
        check("emergency: pediatric ER", r["result"]["department"]["department"] == "儿科急诊")

        # ---------------- child memory (agents/memory.py): weight file, return visit of the same illness, wheeze count
        import sqlite3
        from datetime import datetime, timedelta
        from app.agents import memory as MEM
        check("memory: re-check answer read from the parent's words",
              MEM.read_recheck(["发热", "鼻流涕", "痰"], "不发烧了，还有点鼻涕") == {"发热": "0", "鼻流涕": "1"})
        kn, rc = MEM.carry({"发热": "1", "咳嗽": "1", "鼻塞": "0"}, main=["咳嗽"])
        check("memory: the illness lasts at least as long as its longest symptom (fever gone: no fever days)",
              MEM.add_days({"fever_days": 2}, 3.0, False) == {"symptom_days": 5.0}
              and MEM.add_days({"fever_days": 2, "cough_days": 1}, 3.0, True) == {"fever_days": 5.0, "cough_days": 4.0, "symptom_days": 5.0})
        check("memory: carry keeps what was learned, re-checks only what the child had",
              rc == ["发热"] and kn["鼻塞"] == "0" and MEM.apply_recheck(kn, rc, {})["发热"] == "2")
        mk = j("POST", "/api/members", json={"name": "记忆测试", "relation": "孩子", "sex": "女", "birth_date": "2023-06-01",
                                            "is_child": True})
        r1, _ = run_consult(mk["id"], {"fever": True, "temp_max": 38.6, "fever_days": 2, "cough": True, "runny_nose": True},
                            "发烧两天，咳嗽，流鼻涕", {"q_weight": ("13公斤",)})
        res1 = r1["result"]
        check("memory: offers to remember the weight the parent gave",
              ((res1.get("memory") or {}).get("remember") or [{}])[0].get("value") == 13, str(res1.get("memory")))
        rem = j("POST", f"/api/consult/{res1['consult_id']}/remember", json={"key": "weight_kg"})
        check("memory: weight saved to the child's file", rem.get("ok") and "13" in rem["label"], str(rem))

        def shift_days(cid, days):                     # pretend a consultation happened `days` earlier
            for f in Path(tmp).rglob("pediamind.sqlite3"):
                con = sqlite3.connect(f)
                try:
                    row = con.execute("SELECT created_at FROM consults WHERE id=? AND state_json LIKE ?",
                                      (cid, "%记忆测试%")).fetchone()
                    if row:
                        old = (datetime.strptime(row[0], "%Y-%m-%d %H:%M:%S") - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
                        con.execute("UPDATE consults SET created_at=? WHERE id=?", (old, cid))
                        con.commit()
                        return True
                finally:
                    con.close()
            return False
        check("memory test: first consultation moved 3 days back", shift_days(res1["consult_id"], 3))
        r2, a2 = run_consult(mk["id"], {"cough": True}, "还在咳嗽", {"q_mem_same": "same", "q_mem_recheck": ("鼻涕好了",)})
        res2 = r2["result"]
        m2 = res2.get("memory") or {}
        check("memory: a return visit first asks whether it is the same illness, then re-checks what the child had",
              a2[:2] == ["q_mem_same", "q_mem_recheck"], str(a2))
        check("memory: weight, allergy and onset are not asked again",
              not {"q_weight", "q_allergy", "q_onset"} & set(a2), str(a2))
        check("memory: the course adds up (fever 2 days + 3 days = 5 days -> the fever-5-days rule fires)",
              (m2.get("episode") or {}).get("visit") == 2 and "流涕" in m2["episode"]["gone"]
              and any("5 天" in x["text"] for x in res2["triage"]["reasons"]), str(m2)[:300] + str(res2["triage"]["reasons"])[:300])
        check("memory: last time's medicines are asked about",
              any(x.get("qid") == "q_meds" and "上次建议了" in x["text"] for x in res2["transcript"]),
              str([x for x in res2["transcript"] if x.get("qid") == "q_meds"]))
        draft2 = json.dumps(res2["record_draft"], ensure_ascii=False)
        fev2 = next((x for x in (res2.get("medication") or {}).get("items", []) if x["class"] == "退热药"), None)
        check("memory: the record says it is a return visit; the dose uses the weight from the file",
              "复诊：同一次生病的第 2 次问诊" in draft2 and "记录）" in draft2 and "流涕" not in res2["record_draft"][0]["lines"][0]["text"]
              and fev2 and any("130～195 mg" in d for d in fev2["dose"]),
              res2["record_draft"][0]["lines"][0]["text"] + " | " + str(fev2)[:200] + " | " + draft2[draft2.find("复诊"):][:120])
        r3, a3 = run_consult(mk["id"], {"diarrhea": True}, "拉肚子一天", {"q_mem_same": "new"})
        m3 = r3["result"].get("memory") or {}
        check("memory: a new illness starts fresh, the weight from the file still used",
              "q_mem_recheck" not in a3 and "q_weight" not in a3 and not m3.get("episode") and (m3.get("weight") or {}).get("kg") == 13,
              str(a3) + str(m3))
        mw = j("POST", "/api/members", json={"name": "喘息测试", "relation": "孩子", "sex": "男", "birth_date": "2022-03-01",
                                            "is_child": True})
        for i in range(3):
            rw, _ = run_consult(mw["id"], {"wheeze": True, "cough": True}, "咳嗽，有点喘")
        mww = rw["result"].get("memory") or {}
        check("memory: the third wheezing illness in a year is pointed out (asthma assessment)",
              (mww.get("wheeze") or {}).get("n") == 3 and "哮喘" in mww["wheeze"]["text"], str(mww))

        r, asked = run_consult(None, {}, "宝宝发烧38.5度", {"q_age": ("两个月",)})
        check("no profile: age asked first", asked[:1] == ["q_age"], str(asked))
        check("infant <3 months with fever -> emergency", r["result"]["triage"]["level"] == 1, r["result"]["triage"]["title"])
        imed = r["result"].get("medication") or {}
        ifev = [x for x in imed.get("items", []) if x["class"] == "退热药"]
        check("infant <3 months: medication card still shown, antipyretic without a dose (请医生决定)",
              imed.get("urgent") is True and all(not x["dose"] and "请医生决定" in x["how"] for x in ifev), str(imed)[:300])

        h = j("POST", "/api/care/hospitals", json={"department": "小儿呼吸科", "level": 3})
        check("hospitals ranked (department first)", h["hospitals"][0]["has_department"] is True)
        he = j("POST", "/api/care/hospitals", json={"department": "儿科急诊", "level": 1})
        check("emergency hospitals all have 24h ER", all(x["er_24h"] for x in he["hospitals"]))
        s = j("POST", "/api/care/slots", json={"hospital_id": h["hospitals"][0]["id"], "department": "小儿呼吸科"})
        d = j("POST", "/api/care/registration/prepare", json={"hospital_id": h["hospitals"][0]["id"], "department": "小儿呼吸科",
                                                              "slot_id": s["slots"][0]["slot_id"], "member_id": kid["id"]})
        check("registration draft has no ID number", "id_card" not in str(d) and d["patient"]["name"] == "小宇")
        c = j("POST", "/api/care/registration/confirm", json={"draft_id": d["draft_id"], "confirmed": True})
        check("registration confirm (demo)", c["status"] == "booked_demo")

        o = j("POST", "/api/records/ocr", data={"member_id": kid["id"], "demo": "true"})
        check("record OCR finds 2 follow-ups", len(o["follow_ups"]["dated"]) == 2)
        sv = j("POST", "/api/records", json={"member_id": kid["id"], "fields": o["fields"], "follow_ups": o["follow_ups"]["dated"],
                                             "image_path": o["image_path"], "provider": "mock"})
        rem = j("GET", f"/api/reminders?member_id={kid['id']}")["reminders"]
        check("reminders created", len(sv["reminder_ids"]) == 2 and len(rem) >= 3)
        ics = j("GET", f"/api/reminders.ics?member_id={kid['id']}")
        check("calendar file", ics.startswith("BEGIN:VCALENDAR") and "VEVENT" in ics)

        w = j("GET", f"/api/diet/week?member_id={kid['id']}")
        dishes = [m["dish"] for dd in w["days"] for m in dd["meals"]]
        check("diet: 7 days x 5 meals", len(w["days"]) == 7 and len(dishes) == 35)
        check("diet: egg allergy respected", not any("蛋" in x for x in dishes))
        check("diet: infant gets guidance only", j("GET", f"/api/diet/week?member_id={baby['id']}")["days"] == [])
        j("POST", "/api/settings", json={"user_email": "parent@example.com"})
        e = j("POST", "/api/diet/email", json={"member_id": kid["id"]})
        check("diet e-mail saved to outbox", e["status"] == "saved_to_outbox" and Path(e["path"]).is_file())

        nm = j("POST", "/api/members", json={"name": "舅舅", "relation": "舅舅", "sex": "男", "birth_date": "1995-01-01",
                                            "parent_ids": [m["id"] for m in members if m["name"] in ("外公", "外婆")]})
        j("POST", f"/api/members/{nm['id']}/conditions", json={"name": "热性惊厥（儿童期）", "category": "chronic", "status": "resolved"})
        fh = j("GET", f"/api/family/history/{kid['id']}")
        check("family graph: uncle's febrile seizure flagged", any(x["condition"].startswith("热性惊厥") for x in fh["tell_doctor"]))
        g = j("GET", "/api/family/graph")
        check("family graph nodes", len(g["nodes"]) == 11)          # 8 demo + uncle + the two memory-test children

        jr = j("POST", "/api/journal", json={"member_id": baby["id"], "text": "今天打了几个喷嚏，精神很好，吃奶正常"})
        check("journal: small change -> calm advice", jr["outcome"] == "watch" and jr["common"], jr["title"])
        jr = j("POST", "/api/journal", json={"member_id": kid["id"], "text": "今天一直昏睡，叫不醒"})
        check("journal: danger sign never reassured", jr["outcome"] == "danger" and not jr["common"], jr["title"])
        jr = j("POST", "/api/journal", json={"member_id": baby["id"], "text": "体温有点高"})
        check("journal: infant fever without number -> measure", jr["outcome"] in ("clinic", "urgent"), jr["title"])
        from datetime import date, timedelta
        today = j("GET", "/api/health")["today"]          # the app's clock (APP_UTC_OFFSET aware)
        today_d = date.fromisoformat(today)
        for k in (2, 1):
            j("POST", "/api/journal", json={"member_id": kid["id"], "text": "今天吃得少",
                                             "entry_date": (today_d - timedelta(days=k)).isoformat()})
        jr = j("POST", "/api/journal", json={"member_id": kid["id"], "text": "今天又吃得少"})
        check("journal: same change 3 days -> clinic", jr["outcome"] == "clinic", jr["title"])
        for k in (4, 3, 2, 1):
            j("POST", "/api/journal", json={"member_id": kid["id"], "text": "低烧37.8",
                                             "entry_date": (today_d - timedelta(days=k)).isoformat()})
        jr = j("POST", "/api/journal", json={"member_id": kid["id"], "text": "还在发烧38.2度"})
        check("journal: fever 5 days in a row -> within 24 h", jr["outcome"] == "urgent", jr["title"])
        danger_phrases = ["刚才抽了一下，两眼往上翻", "孩子一抽一抽的，叫也不醒", "眼睛发直，口吐白沫",
                          "喘不过气，吸气的时候肋骨那里往里凹", "嘴唇发青", "一口奶都不喝", "身上有出血点，按压不褪色",
                          "咳起来像小狗叫，晚上吸气的时候喉咙有声音"]
        missed = [p for p in danger_phrases
                  if j("POST", "/api/journal", json={"member_id": kid["id"], "text": p})["outcome"] != "danger"]
        check("journal: colloquial danger phrases all caught", not missed, str(missed))
        benign = ["晚上腿抽筋", "今天去抽血了", "没有抽搐，精神好"]
        flagged = [p for p in benign if j("POST", "/api/journal", json={"member_id": kid["id"], "text": p})["outcome"] == "danger"]
        check("journal: no false alarm on 抽血 / 腿抽筋 / negation", not flagged, str(flagged))
        jl = j("GET", f"/api/journal?member_id={kid['id']}")
        check("journal: timeline and list", len(jl["timeline"]) == 7 and jl["timeline"][-1]["date"] == today and len(jl["entries"]) >= 9)
        bad = SESSION.post(BASE + "/api/journal", json={"member_id": kid["id"], "text": "x",
                                                          "entry_date": (today_d + timedelta(days=3)).isoformat()}, timeout=10)
        check("journal: future date rejected", bad.status_code == 400)

        ins = j("GET", f"/api/insurance?member_id={kid['id']}")
        check("insurance: general cards + disclaimer", len(ins["cards"]) == 5 and "不构成" in ins["disclaimer"])
        aud = j("GET", "/api/audit")["items"]
        check("audit log records sensitive actions", {"registration.confirm", "record.save", "email.diet_plan"} <=
              {a["action"] for a in aud})

        # ---------------- website: a second family sees none of the first family's data
        B = requests.Session()
        rb = j("POST", "/api/auth/register", sess=B, json={"username": "family_b", "password": "pw-family-b-1",
                                                           "invite_code": INVITE, "demo": False, "consent": True})
        check("second account is a normal family account", not rb["account"]["is_admin"] and not rb["adopted_local_data"])
        check("isolation: new family starts empty", j("GET", "/api/members", sess=B)["members"] == [])
        check("isolation: cannot open the other family's child",
              B.get(BASE + f"/api/members/{kid['id']}", timeout=10).status_code == 404)
        check("isolation: other family's records and journal invisible",
              j("GET", "/api/records", sess=B)["records"] == [] and j("GET", "/api/reminders", sess=B)["reminders"] == [])
        h = j("POST", "/api/care/hospitals", json={"department": "小儿呼吸科", "level": 3})
        s2 = j("POST", "/api/care/slots", json={"hospital_id": h["hospitals"][0]["id"], "department": "小儿呼吸科"})
        d2 = j("POST", "/api/care/registration/prepare", json={"hospital_id": h["hospitals"][0]["id"], "department": "小儿呼吸科",
                                                               "slot_id": s2["slots"][0]["slot_id"], "member_id": kid["id"]})
        stolen = B.post(BASE + "/api/care/registration/confirm", json={"draft_id": d2["draft_id"], "confirmed": True}, timeout=10)
        check("isolation: cannot confirm another family's booking draft", stolen.status_code == 404)
        check("own draft still confirmable", j("POST", "/api/care/registration/confirm",
                                               json={"draft_id": d2["draft_id"], "confirmed": True})["status"] == "booked_demo")
        j("POST", "/api/settings", sess=B, json={"user_email": "b@example.com"})
        check("isolation: settings are per family", j("GET", "/api/settings")["user_email"] == "parent@example.com")
        check("admin page only for admin", B.get(BASE + "/api/admin/accounts", timeout=10).status_code == 403 and
              len(j("GET", "/api/admin/accounts")["accounts"]) == 2)
        evil = SESSION.post(BASE + "/api/settings", json={"user_email": "x@example.com"},
                            headers={"Origin": "https://evil.example"}, timeout=10)
        check("cross-site POST rejected (CSRF)", evil.status_code == 403)

        # ---------------- website: passwords
        C = requests.Session()
        codes = [C.post(BASE + "/api/auth/login", json={"username": "family_b", "password": "wrong-password"}, timeout=10).status_code
                 for _ in range(8)]
        locked = C.post(BASE + "/api/auth/login", json={"username": "family_b", "password": "pw-family-b-1"}, timeout=10)
        check("8 wrong passwords lock the user name", codes == [401] * 8 and locked.status_code == 429)
        check("wrong old password cannot change password",
              SESSION.post(BASE + "/api/account/password", json={"old_password": "nope-nope", "new_password": "pw-new-a-22"},
                           timeout=10).status_code == 403)
        j("POST", "/api/account/password", json={"old_password": "pw-family-a-1", "new_password": "pw-new-a-22"})
        A2 = requests.Session()
        check("log in with the new password", j("POST", "/api/auth/login", sess=A2,
                                                 json={"username": "家长a", "password": "pw-new-a-22"})["account"]["id"] == acct_a["id"])
        j("POST", "/api/auth/logout", sess=A2)
        check("logout ends the session", A2.get(BASE + "/api/members", timeout=10).status_code == 401)

        # ---------------- website: CLI and jobs with several accounts
        out = cli("-m", "app.cli", "--account", "家长A", "reminders")
        check("CLI with --account reads that family", out.returncode == 0 and "复诊" in out.stdout, out.stderr[-300:])
        out = cli("-m", "app.jobs", "daily-reminders")
        check("jobs run for every family", out.returncode == 0 and "家长A" in out.stdout and "family_b" in out.stdout,
              out.stderr[-300:])

        # ---------------- website: deleting an account removes its folder
        folder_b = Path(tmp) / "accounts" / str(rb["account"]["id"])
        existed = folder_b.is_dir()
        check("wrong password cannot delete account",
              B.post(BASE + "/api/account/delete", json={"password": "nope-nope"}, timeout=10).status_code == 403)
        j("POST", "/api/account/delete", sess=B, json={"password": "pw-family-b-1"})
        check("account deletion removes the family's data", existed and not folder_b.exists() and
              B.get(BASE + "/api/members", timeout=10).status_code == 401)
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        fake.shutdown()
    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
