"""Diagnosis by the local record model in the WEBSITE setting: it reads only what a pre-consultation knows
(the parent's opening words + the A1 follow-up questions and answers), never the doctor's own turns.

    python training/eval_diagnosis_local.py [--k 5] [--n 200]

Uses the running local model server (training/serve_local_model.cmd). The transcripts come from the saved
simulated-parent trajectories of the website configuration (traj_local_200__ask_kb.jsonl). Generation stops
before the 建议 field; the 诊断 text is mapped to the 10 IMCS-21 classes. Resumable:
data/derived/inquiry_eval/diag_local_k<k>.jsonl
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "training"))
from app.knowledge import inquiry  # noqa: E402
from app.knowledge.imcs_task import INSTRUCTION, format_dialogue  # noqa: E402
from eval_inquiry import EVAL, boot, episodes  # noqa: E402

SUBSET = ROOT / "data" / "derived" / "imcs21_sft" / "test_subset200.txt"
URL = "http://127.0.0.1:8001/v1/chat/completions"


def transcript(e, asked, k):
    turns = []
    for s in asked[:k]:
        if s:
            lab = e["target"].get(s) or e["explicit"].get(s) or "0"
            turns += [("医生", inquiry.phrase(s)), ("家长", {"1": "有", "0": "没有", "2": "不确定"}[lab])]
    return format_dialogue(e["self_report"], turns)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--batched", action="store_true", help="run on the GPU directly instead of the server")
    a = ap.parse_args()
    eps = {e["id"]: e for e in episodes("test")}
    ids = SUBSET.read_text().split()[:a.n]
    tr = {json.loads(l)["id"]: json.loads(l)["asked"] for l in (EVAL / "traj_local_200__ask_kb.jsonl").read_text(encoding="utf-8").splitlines()}
    out = EVAL / f"diag_local_k{a.k}.jsonl"
    done = {json.loads(l)["id"]: json.loads(l) for l in out.read_text(encoding="utf-8").splitlines()} if out.exists() else {}
    t0 = time.time()
    if a.batched:                     # transformers on the GPU directly (stop the server first): much faster
        from eval_inquiry_llm import Local, watchdog
        watchdog()
        loc = Local(5.0)
        todo = [i for i in ids if i not in done]
        texts = loc.gen([INSTRUCTION + "\n" + transcript(eps[i], tr[i], a.k) for i in todo], 600, adapter="imcs21",
                        batch=8, stop=['"建议"'])
        for i, text in zip(todo, texts):
            m = re.search(r'"诊断"\s*:\s*"([^"]*)"', text)
            row = {"id": i, "diagnosis_text": m.group(1) if m else "", "pred": inquiry.diag_class(m.group(1) if m else ""),
                   "label": eps[i]["diagnosis"]}
            done[i] = row
            with out.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(f"batched: {len(todo)} in {time.time() - t0:.0f} s", flush=True)
    for n, i in enumerate([i for i in ids if i not in done], 1):
        content = INSTRUCTION + "\n" + transcript(eps[i], tr[i], a.k)
        r = requests.post(URL, json={"model": "pediamind-imcs21", "messages": [{"role": "user", "content": content}],
                                     "max_tokens": 600, "stop": ['"建议"']}, timeout=300)
        r.raise_for_status()
        text = r.json()["choices"][0]["message"]["content"]
        m = re.search(r'"诊断"\s*:\s*"([^"]*)"', text)
        row = {"id": i, "diagnosis_text": m.group(1) if m else "", "pred": inquiry.diag_class(m.group(1) if m else ""),
               "label": eps[i]["diagnosis"]}
        done[i] = row
        with out.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        if n % 20 == 0:
            print(f"{len(done)}/{len(ids)}  {(time.time() - t0) / n:.1f} s each", flush=True)
    hits = [1.0 if done[i]["pred"] == done[i]["label"] else 0.0 for i in ids]
    res = {"k": a.k, "n": len(ids), "top1": round(100 * sum(hits) / len(hits), 1), "top1_ci": boot(hits),
           "unmapped": sum(1 for i in ids if not done[i]["pred"])}
    (EVAL / f"diag_local_k{a.k}.metrics.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(res)


if __name__ == "__main__":
    main()
