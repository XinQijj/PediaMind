"""When should A1 stop asking follow-ups? Fixed 5 vs. dynamic rules, with simulated parents (IMCS-21).

    python training/eval_dynamic_stop.py

The website's follow-up policy (inquiry.candidates: similar consultations, danger signs first, symptoms the fixed
questions cover excluded) is replayed for every consultation up to MMAX follow-ups; the parent answers with what the
real consultation established (eval_inquiry.simulate semantics). Before each follow-up the stopping signals
(inquiry.stop_signals) and the diagnosis at that point (inquiry.classify + inquiry.clinical, as on the result page)
are recorded. A stopping rule only decides WHEN to stop, never what to ask, so every rule is scored on the same
trajectories:

  followups  follow-ups asked (mean and distribution)
  recall     share of the symptoms the real doctor uncovered that A1 asked about (eval_inquiry metric)
  primary    the primary diagnosis names the doctor's diagnosis (clinical entity, eval_clinical_dx metric)
  listed     the doctor's diagnosis is among the primary / other / differential diagnoses

Choice on DEV only, in two steps (test is only reported):
  1. cost-neutral: among the rules that ask no more follow-ups on average than the old website rule (at most 5, stop
     when nothing was discussed in >= 20 % of similar consultations) and whose primary diagnosis is at most 0.5 point
     below it, the highest recall. Result: the old rule itself. At equal cost no stopping rule asks better: recall
     grows with the number of questions along one curve, and the primary diagnosis hardly moves (58-60 %).
  2. the website's dynamic count (the product decision: no fixed number of follow-ups): budget = what the same 20 %
     rule asks when it is not cut at 5; among the rules within that budget whose recall is at most 0.5 point below
     it, the best primary diagnosis (ties: fewer follow-ups), since the count should follow the diagnosis.
Output: data/derived/inquiry_eval/dynamic_stop_eval.json
"""
import collections
import itertools
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "training"))
from app.knowledge import inquiry  # noqa: E402
from app.knowledge.inquiry import BANK_COVERED, DANGER, PARAMS, canon  # noqa: E402
from eval_inquiry import EVAL, KB, boot, episodes  # noqa: E402

MMAX = 10
CURRENT = {"max": 5, "open": 0.20, "settled": None, "settled_share": 1.0}


def candidates(kb, known, asked, k=5, danger_min=0.10):
    """inquiry.candidates(known, asked, k, exclude=BANK_COVERED), vectorised (checked in self_check)."""
    pool = kb.rank(known, list(asked) + sorted(BANK_COVERED), 2 * k, PARAMS)
    danger = [c for c in pool if c[0] in DANGER and c[1] >= danger_min]
    rest = [c for c in pool if c not in danger]
    return (danger + rest)[:k]


def self_check(kb, eps):
    bad = 0
    for e in eps[:40]:
        a = [s for s, *_ in inquiry.candidates(e["explicit"], k=5, exclude=BANK_COVERED)]
        b = [s for s, _ in candidates(kb, e["explicit"], [])]
        bad += a != b
    print(f"self-check: website candidates == eval candidates on {40 - bad}/40 states", flush=True)
    assert bad <= 2


def trajectory(kb, e):
    """Steps 0..MMAX: signals before the next follow-up, diagnosis correctness, and the symptom asked."""
    known, asked, steps = dict(e["explicit"]), [], []
    gold = inquiry.CLINICAL[e["diagnosis"]]
    for t in range(MMAX + 1):
        cands = candidates(kb, known, asked)
        sig = inquiry.stop_signals(known, e["self_report"], cands)
        c = inquiry.clinical(inquiry.classify(known, e["self_report"]), known)
        names = [c["primary"]["entity"]] + [x["entity"] for x in c["others"] + c["differential"]]
        nxt = cands[0][0] if cands and t < MMAX else None
        steps.append({"sig": sig, "primary": c["primary"]["entity"] == gold, "listed": gold in names, "n_listed": len(names),
                      "next": nxt})
        if not nxt:
            break
        s = canon(nxt)
        asked.append(s)
        known[s] = e["target"].get(s) or e["explicit"].get(s) or "0"
    return steps


def score(eps, trajs, rules):
    n, rec, pos, prim, lst, nl, why = [], [], [], [], [], [], collections.Counter()
    for e, steps in zip(eps, trajs):
        t = 0
        while True:
            r = inquiry.stop_reason(steps[t]["sig"], t, rules) or (t == len(steps) - 1 and "no_candidate")
            if r:
                break
            t += 1
        why[r] += 1
        asked = [steps[i]["next"] for i in range(t)]
        n.append(t)
        tgt = e["target"]
        if tgt:
            rec.append(sum(s in tgt for s in asked) / len(tgt))
        p = [s for s, l in tgt.items() if l == "1"]
        if p:
            pos.append(sum(s in p for s in asked) / len(p))
        prim.append(float(steps[t]["primary"]))
        lst.append(float(steps[t]["listed"]))
        nl.append(steps[t]["n_listed"])
    m = lambda xs: round(100 * sum(xs) / len(xs), 1)  # noqa: E731
    return {"followups": round(sum(n) / len(n), 2), "followups_dist": dict(sorted(collections.Counter(n).items())),
            "recall": m(rec), "recall_ci": boot(rec), "pos_recall": m(pos), "primary": m(prim), "primary_ci": boot(prim),
            "listed": m(lst), "n_listed": round(sum(nl) / len(nl), 2), "stop_reasons": dict(why), "n": len(eps)}


def variants():
    v = {"现在：最多 5 个，没有值得问的就停": CURRENT}
    for k in (3, 8, 10):
        v[f"固定最多 {k} 个（同样的停止条件）"] = {**CURRENT, "max": k}
    for op in (0.10, 0.15, 0.25, 0.30):
        v[f"最多 10 个，相似问诊里讨论过的 < {op:.0%} 就停"] = {**CURRENT, "max": 10, "open": op}
    how = ["p>=0.5", "p>=0.6", "p>=0.7", "p>=0.8", "p>=0.9", "noflip1", "noflip3", "noflip5", "p>=0.6&noflip3", "p>=0.7&noflip1"]
    for mx, op, st, ss in itertools.product((8, 10), (0.10, 0.15, 0.20), how, (0.25, 0.30, 0.40, 1.01)):
        v[f"动态 max={mx} open={op} settled={st} settled_share={ss}"] = {"max": mx, "open": op, "settled": st, "settled_share": ss}
    return v


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    kb = KB(inquiry.kb()["cases"])
    dev, test = episodes("dev"), episodes("test")
    self_check(kb, dev)
    T = {"dev": [trajectory(kb, e) for e in dev]}
    print("dev trajectories done", flush=True)
    V = variants()
    res = {"rules_grid": len(V), "dev": {name: score(dev, T["dev"], r) for name, r in V.items()}}
    cur = res["dev"]["现在：最多 5 个，没有值得问的就停"]
    ok = [k for k, x in res["dev"].items() if x["followups"] <= cur["followups"] and x["primary"] >= cur["primary"] - 0.5]
    neutral = max(ok, key=lambda k: (res["dev"][k]["recall"], -res["dev"][k]["followups"]))
    ref = res["dev"]["固定最多 10 个（同样的停止条件）"]
    ok2 = [k for k, x in res["dev"].items() if x["followups"] <= ref["followups"] and x["recall"] >= ref["recall"] - 0.5]
    chosen = max(ok2, key=lambda k: (res["dev"][k]["primary"], -res["dev"][k]["followups"]))
    res["step1_cost_neutral"], res["chosen"], res["chosen_rules"] = neutral, chosen, V[chosen]
    print("step 1 (cost-neutral):", neutral, "| step 2 (dynamic count):", chosen, res["dev"][chosen])
    assert inquiry.STOP_RULES == V[chosen], ("set inquiry.STOP_RULES to", V[chosen])
    print("current on dev:", {k: cur[k] for k in ("followups", "recall", "primary", "listed")})
    for k in sorted(ok, key=lambda k: -res["dev"][k]["recall"])[:8]:
        x = res["dev"][k]
        print(f"  dev {x['recall']:5.1f} recall  {x['followups']:.2f} q  primary {x['primary']}  listed {x['listed']}  {k}")
    print("chosen:", chosen, flush=True)

    T["test"] = [trajectory(kb, e) for e in test]
    report = {k: V[k] for k in V if not k.startswith("动态")}
    report[chosen] = V[chosen]
    res["test"] = {name: score(test, T["test"], r) for name, r in report.items()}
    for k, x in res["test"].items():
        print(f"  test {x['followups']:5.2f} q  recall {x['recall']:5.1f} {x['recall_ci']}  pos {x['pos_recall']:5.1f}  "
              f"primary {x['primary']:5.1f} {x['primary_ci']}  listed {x['listed']:5.1f}  {k}")
    print("  test distribution (chosen):", res["test"][chosen]["followups_dist"], res["test"][chosen]["stop_reasons"])
    (EVAL / "dynamic_stop_eval.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print("wrote", EVAL / "dynamic_stop_eval.json")


if __name__ == "__main__":
    main()
