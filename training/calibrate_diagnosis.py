"""Calibrate the diagnosis classifier's probabilities so the numbers on the result page mean what they say.

    python training/calibrate_diagnosis.py

The website shows "可能性约 xx%" next to every diagnosis. A probability is only useful when, among all the
consultations where the page says 60 %, about 60 % really have that diagnosis. Temperature scaling (one number T:
p_i ~ p_i^(1/T), renormalised) is fitted on the DEV split, pooling the information settings of
training/train_diagnosis.py (only the opening words; after 5 / 10 follow-ups; everything askable). Reported on test:

  nll / brier            of the 10-class distribution (lower is better)
  ece                    expected calibration error of the top class (15 equal-width bins, %)
  ece_shown              same for what the page shows: the primary diagnosis' clinical entity and its probability
                         (inquiry.clinical + inquiry.shown_probs), scored against the doctor's diagnosis
  reliability            per bin: mean shown probability vs. how often it was right
Decision on dev only: 2-fold cross-validation inside dev (split by consultation id). T is used only if, fitted on
one half, it lowers the shown-primary ECE on the other half by more than 0.5 point on average; otherwise T = 1
(the raw probabilities are kept).
Output: data/derived/inquiry_eval/calibration_eval.json; T goes into inquiry.DX_TEMPERATURE.
"""
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "training"))
from app.knowledge import inquiry  # noqa: E402
from eval_inquiry import EVAL, episodes  # noqa: E402
from train_diagnosis import settings  # noqa: E402

GRID = [round(0.5 + 0.05 * i, 2) for i in range(51)]          # 0.50 .. 3.00


def rows(eps, split):
    out = []
    for name, fn in settings(eps, split).items():
        if "改进前" in name or "200 段" in name:
            continue
        for e in eps:
            known = fn(e)
            if known is not None:
                out.append((name, e, known, inquiry.classify(known, e["self_report"])))
    return out


def scale(p, T):
    w = {d: v ** (1.0 / T) for d, v in p.items()}
    s = sum(w.values())
    return {d: v / s for d, v in w.items()}


def ece(pairs, bins=15):
    """pairs: (confidence, correct). Returns ECE in % and the reliability table."""
    B = [[] for _ in range(bins)]
    for c, y in pairs:
        B[min(bins - 1, int(c * bins))].append((c, y))
    tot, table = 0.0, []
    for i, b in enumerate(B):
        if not b:
            continue
        conf = sum(c for c, _ in b) / len(b)
        acc = sum(y for _, y in b) / len(b)
        tot += len(b) * abs(conf - acc)
        table.append({"bin": f"{i / bins:.2f}-{(i + 1) / bins:.2f}", "n": len(b), "shown": round(100 * conf, 1),
                      "right": round(100 * acc, 1)})
    return round(100 * tot / len(pairs), 2), table


def metrics(R, T):
    nll = brier = 0.0
    top, shown = [], []
    for _, e, known, p in R:
        q = scale(p, T)
        g = e["diagnosis"]
        nll -= math.log(max(1e-12, q[g]))
        brier += sum((q[d] - (d == g)) ** 2 for d in q)
        d1 = max(q, key=q.get)
        top.append((q[d1], d1 == g))
        c = inquiry.clinical(p, known)                         # decisions on the raw probabilities, as on the site
        sp = inquiry.shown_probs(q, c)
        shown.append((sp[c["primary"]["entity"]], c["primary"]["entity"] == inquiry.CLINICAL[g]))
    n = len(R)
    e1, _ = ece(top)
    e2, table = ece(shown)
    return {"n": n, "T": T, "nll": round(nll / n, 4), "brier": round(brier / n, 4), "ece": e1, "ece_shown": e2,
            "reliability_shown": table}


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    dev, test = rows(episodes("dev"), "dev"), rows(episodes("test"), "test")
    fits = [(sum(-math.log(max(1e-12, scale(p, T)[e["diagnosis"]])) for _, e, _, p in dev) / len(dev), T) for T in GRID]
    fit_T = min(fits)[1]
    halves = [[r for r in dev if int(r[1]["id"]) % 2 == h] for h in (0, 1)]
    cv = []
    for h in (0, 1):
        tr, te = halves[h], halves[1 - h]
        T_h = min((sum(-math.log(max(1e-12, scale(p, T)[e["diagnosis"]])) for _, e, _, p in tr), T) for T in GRID)[1]
        cv.append({"fit_on_half": h, "T": T_h, "ece_shown_raw": metrics(te, 1.0)["ece_shown"],
                   "ece_shown_T": metrics(te, T_h)["ece_shown"]})
    gain = sum(c["ece_shown_raw"] - c["ece_shown_T"] for c in cv) / 2
    best_T = fit_T if gain > 0.5 else 1.0
    print(f"dev fit T={fit_T}; 2-fold CV inside dev: {cv}; mean gain {gain:.2f} point -> use T={best_T}")
    res = {"T": best_T, "fit_T": fit_T, "dev_cv": cv, "dev_cv_gain": round(gain, 2), "dev_nll_by_T": {str(T): round(v, 4) for v, T in fits},
           "dev": {"raw": metrics(dev, 1.0), "fit_T": metrics(dev, fit_T)},
           "test": {"raw": metrics(test, 1.0), "fit_T": metrics(test, fit_T)}}
    for split in ("dev", "test"):
        for k, m in res[split].items():
            print(f"{split:4s} {k:10s} T={m['T']:<5} nll {m['nll']:.4f}  brier {m['brier']:.4f}  ece {m['ece']:5.2f}%  "
                  f"ece(shown primary) {m['ece_shown']:5.2f}%  n={m['n']}")
    print(f"test reliability (shown primary, T={best_T}):")
    for b in res["test"]["raw" if best_T == 1.0 else "fit_T"]["reliability_shown"]:
        print(f"  {b['bin']}  n={b['n']:4d}  shown {b['shown']:5.1f}%  right {b['right']:5.1f}%")
    assert abs(inquiry.DX_TEMPERATURE - best_T) < 1e-9, ("set inquiry.DX_TEMPERATURE to", best_T)
    (EVAL / "calibration_eval.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print("wrote", EVAL / "calibration_eval.json")


if __name__ == "__main__":
    main()
