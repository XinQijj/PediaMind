"""Evaluate the diagnosis exactly as the website shows it (inquiry.clinical on top of the shipped classifier).

    python training/eval_clinical_dx.py

The website writes a doctor-style diagnosis: one primary diagnosis (clinical name; 上呼吸道感染 and 小儿感冒 are the
same entity), at most one second diagnosis of another organ system, and up to 3 differential diagnoses. Scored
against the doctor's diagnosis of each IMCS-21 consultation, in the same information settings as
training/train_diagnosis.py (only the opening words; after 5 / 10 follow-ups; ...):

  primary  = the primary diagnosis names the doctor's diagnosis (clinical entity)
  listed   = the doctor's diagnosis is the primary, the second or one of the differential diagnoses
  n_listed = how many diagnoses the page lists on average

The rule variants (merge 上感 + 感冒; primary needs a typical symptom; 发热 / 咳嗽 give way to a specific disease) are
compared on dev; the website's rules must be within 0.5 point of the best variant there. Then reported on test.
Output: data/derived/inquiry_eval/clinical_dx_eval.json
"""
import itertools
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "training"))
from app.knowledge import inquiry  # noqa: E402
from eval_inquiry import EVAL, boot, episodes  # noqa: E402
from train_diagnosis import settings  # noqa: E402

VARIANTS = {f"merge={m} need_support={s}": {"merge": m, "need_support": s, "prefer_specific": 0}
            for m, s in itertools.product((False, True), (False, True))}
# 发热 / 咳嗽 (symptom labels) on top: name the specific disease instead when its typical picture is there and it is
# at least this likely relative to the top class
VARIANTS.update({f"merge=False need_support=True prefer_specific={x}": {"merge": False, "need_support": True, "prefer_specific": x}
                 for x in (0.3, 0.5, 0.7)})


def score(eps, split, rules):
    out = {}
    for name, fn in settings(eps, split).items():
        prim, strict, listed, n = [], [], [], []
        for e in eps:
            known = fn(e)
            if known is None:
                continue
            probs = inquiry.classify(known, e["self_report"])
            c = inquiry.clinical(probs, known, rules=rules)
            gold = inquiry.CLINICAL[e["diagnosis"]]
            names = [c["primary"]["entity"]] + [x["entity"] for x in c["others"] + c["differential"]]
            prim.append(1.0 if c["primary"]["entity"] == gold else 0.0)
            strict.append(1.0 if c["primary"]["disease"] == e["diagnosis"] else 0.0)
            listed.append(1.0 if gold in names else 0.0)
            n.append(len(names))
        out[name] = {"n": len(prim), "primary": round(100 * sum(prim) / len(prim), 1), "primary_ci": boot(prim),
                     "primary_10class": round(100 * sum(strict) / len(strict), 1),
                     "listed": round(100 * sum(listed) / len(listed), 1), "listed_ci": boot(listed),
                     "n_listed": round(sum(n) / len(n), 2)}
    return out


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    dev, test = episodes("dev"), episodes("test")
    res = {"dev": {}, "test": {}}
    for v, rules in VARIANTS.items():
        r = score(dev, "dev", rules)
        res["dev"][v] = r
        mean = sum(x["primary"] for x in r.values()) / len(r)
        print(f"dev  {v:32s} mean primary {mean:5.1f}  " + "  ".join(f"{k[:8]} {x['primary']}/{x['listed']}" for k, x in r.items()))
    mean = {v: sum(x["primary"] for x in res["dev"][v].values()) / len(res["dev"][v]) for v in VARIANTS}
    res["dev_mean_primary"] = {v: round(m, 2) for v, m in mean.items()}
    res["best_on_dev"] = max(mean, key=mean.get)
    # the website's rules (inquiry.CLINICAL_RULES); kept only when within 0.5 point of the best variant on dev
    best = next(v for v, r in VARIANTS.items() if r == {**r, **inquiry.CLINICAL_RULES} and set(r) == set(inquiry.CLINICAL_RULES))
    assert mean[best] >= mean[res["best_on_dev"]] - 0.5, (best, mean[best], res["best_on_dev"], mean[res["best_on_dev"]])
    res["chosen"] = best
    res["chosen_rules"] = VARIANTS[best]
    for v, rules in VARIANTS.items():
        res["test"][v] = score(test, "test", rules)
    print("best on dev:", res["best_on_dev"], "| website rules:", best, f"(dev {mean[best]:.2f} vs {mean[res['best_on_dev']]:.2f})")
    for k, x in res["test"][best].items():
        print(f"  test {k:28s} primary {x['primary']:5.1f} {x['primary_ci']}  (10-class {x['primary_10class']})"
              f"  listed {x['listed']:5.1f} {x['listed_ci']}  n_listed {x['n_listed']}  n={x['n']}")
    (EVAL / "clinical_dx_eval.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print("wrote", EVAL / "clinical_dx_eval.json")


if __name__ == "__main__":
    main()
