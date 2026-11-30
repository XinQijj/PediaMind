"""Diagnosis accuracy on the IMCS-21 test split (10 pediatric diagnoses), and how it depends on the inquiry.

    python training/eval_diagnosis.py

Knowledge base (inquiry.diagnose, similar training consultations) from what is known after:
  only the parent's opening words / 5 or 10 follow-ups of a given policy (simulated-parent trajectories saved by
  eval_inquiry*.py) / everything a perfect inquiry could learn (stated + all askable symptoms; upper bound).
Models reading the COMPLETE doctor-parent dialogue (their 诊断 field from the IMCS-21 record task,
data/derived/imcs21_eval/preds): the fine-tuned local record model, Kimi and base Qwen3-4B; plus the two
doctor-written reports of each dialogue as a reference for label agreement.
Free-text diagnoses are mapped to the 10 classes with inquiry.diag_class. Top-1 accuracy has a 95 % bootstrap CI.
"""
import collections
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "training"))
from app.knowledge import inquiry  # noqa: E402
from app.knowledge.imcs_task import parse_output  # noqa: E402
from app.knowledge.inquiry import PARAMS  # noqa: E402
from eval_inquiry import EVAL, KB, boot, episodes  # noqa: E402

PRED = ROOT / "data" / "derived" / "imcs21_eval" / "preds"
SUBSET = ROOT / "data" / "derived" / "imcs21_sft" / "test_subset200.txt"


def traj(name):
    p = EVAL / name
    return {json.loads(l)["id"]: json.loads(l)["asked"] for l in p.read_text(encoding="utf-8").splitlines() if l.strip()}


def known_after(e, asked, k):
    known = dict(e["explicit"])
    for s in asked[:k]:
        if s:
            known[s] = e["target"].get(s) or e["explicit"].get(s) or "0"
    return known


class Diag:
    def __init__(self):
        kb_ = inquiry.kb()
        self.kb = KB(kb_["cases"])
        self.diseases = inquiry.DISEASES
        idx = {d: i for i, d in enumerate(self.diseases)}
        self.Y = np.zeros((len(kb_["diagnoses"]), len(self.diseases)))
        for r, d in enumerate(kb_["diagnoses"]):
            self.Y[r, idx[d]] = 1

    def rank(self, known):
        w = self.kb.weights(known, PARAMS)
        p = w @ self.Y
        return [self.diseases[i] for i in np.argsort(-p, kind="stable")]


def score(rows):
    """rows: [(label, ranked list or [pred] or [None])] -> top-1 / top-3 accuracy (%), CI for top-1."""
    t1 = [1.0 if r and r[0] == y else 0.0 for y, r in rows]
    t3 = [1.0 if y in (r or [])[:3] else 0.0 for y, r in rows]
    return {"n": len(rows), "top1": round(100 * sum(t1) / len(t1), 1), "top1_ci": boot(t1),
            "top3": round(100 * sum(t3) / len(t3), 1)}


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    eps = {e["id"]: e for e in episodes("test")}
    full, s200 = list(eps), SUBSET.read_text().split()[:200]
    dg = Diag()
    T = {"old": traj("traj_test__checklist_A1_before.jsonl"), "kb": traj("traj_test__kb_similar_dynamic.jsonl"),
         "web": traj("traj_local_200__ask_kb.jsonl"), "base_free": traj("traj_local_200__base_free.jsonl")}
    raw = json.loads((ROOT / "data" / "raw" / "imcs21" / "test.json").read_text(encoding="utf-8"))
    majority = collections.Counter(inquiry.kb()["diagnoses"]).most_common(1)[0][0]
    res = {"majority_class": majority, "kb": {}, "models_full_dialogue": {}}

    def kb_setting(ids, fn):
        return score([(eps[i]["diagnosis"], dg.rank(fn(eps[i]))) for i in ids])

    for set_name, ids in (("ALL", full), ("S200", s200)):
        r = {"总是猜最常见的病（" + majority + "）": score([(eps[i]["diagnosis"], [majority]) for i in ids]),
             "只听家长开头的话": kb_setting(ids, lambda e: dict(e["explicit"])),
             "改进前清单问 5 个后": kb_setting(ids, lambda e: known_after(e, T["old"][e["id"]], 5)),
             "知识库每答一题重算，问 5 个后": kb_setting(ids, lambda e: known_after(e, T["kb"][e["id"]], 5)),
             "知识库每答一题重算，问 10 个后": kb_setting(ids, lambda e: known_after(e, T["kb"][e["id"]], 10))}
        if set_name == "S200":
            r["网站做法（问诊模型 + Harness），问 5 个后"] = kb_setting(ids, lambda e: known_after(e, T["web"][e["id"]], 5))
            r["网站做法（问诊模型 + Harness），问 10 个后"] = kb_setting(ids, lambda e: known_after(e, T["web"][e["id"]], 10))
        r["完美问诊（问出全部可问的症状，上限）"] = kb_setting(ids, lambda e: {**e["explicit"], **e["target"]})
        res["kb"][set_name] = r

    # models reading the complete dialogue (诊断 field)
    for name, label in (("pediamind-imcs21", "本地病历模型（IMCS-21 微调）"), ("kimi-k3.1-pro-highspeed", "Kimi k3.1"),
                        ("qwen3-4b-base", "Qwen3-4B 原版")):
        preds = {json.loads(l)["id"]: json.loads(l)["output"] for l in (PRED / f"{name}.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()}
        for set_name, ids in (("ALL", full), ("S200", s200)):
            if not all(i in preds for i in ids):
                continue
            rows = [(eps[i]["diagnosis"], [inquiry.diag_class(parse_output(preds[i])["report"].get("诊断", ""))]) for i in ids]
            res["models_full_dialogue"].setdefault(set_name, {})[label] = score(rows)
    for set_name, ids in (("ALL", full), ("S200", s200)):
        rows = [(raw[i]["diagnosis"], [inquiry.diag_class(rep.get("诊断", ""))]) for i in ids for rep in raw[i]["report"]]
        res["models_full_dialogue"].setdefault(set_name, {})["医生写的病历（两份，作参照）"] = score(rows)

    (EVAL / "diagnosis_test.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    for part in ("kb", "models_full_dialogue"):
        for set_name, r in res[part].items():
            print(f"\n[{part} · {set_name}]")
            for k, v in r.items():
                print(f"  {k:36s} top1 {v['top1']:5.1f} {v['top1_ci']}  top3 {v['top3']:5.1f}  n={v['n']}")


if __name__ == "__main__":
    main()
