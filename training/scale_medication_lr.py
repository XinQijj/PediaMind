"""Data-scaling curve of the logistic-regression prescribing model (the website's model, training/train_medication.py).

    python training/scale_medication_lr.py

Same recipe as train_medication.py (every IMCS-21 consultation shown with 6 different parts of its symptoms known;
L2 and the listing threshold chosen on dev; prescription classes need RX_MIN on the website), trained on:
  imcs25 / imcs50 / imcs100      the same IMCS-21 consultation subsets as the Qwen models (prepare_med_sft.py)
  imcs100_meddg                  + the same MedDG consultations as the Qwen set (one sample each: the parent's words
                                 and the symptoms known when the doctor first names a drug)
Scored on the IMCS-21 test like train_medication.py, and on the 200 consultations Kimi answered (paired comparison).
Output: data/derived/inquiry_eval/med_lr_scaling.json, med_lr_preds__<size>.json
"""
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "training"))
from eval_inquiry import EVAL, episodes  # noqa: E402
from prepare_inquiry import load  # noqa: E402
from prepare_med_sft import MEDDG, meddg_case  # noqa: E402
from train_medication import (RX_MIN, MultiLR, feats, labels, pick, score, settings,  # noqa: E402
                              train_samples)

MAIN = "知识库每答一题重算，问 5 个后"
SUBSET = ROOT / "data" / "derived" / "imcs21_sft" / "test_subset200.txt"


def meddg_rows(none_share):
    withd, without = [], []
    for split in ("train", "dev", "test"):
        for dlg in json.loads((MEDDG / f"{split}.json").read_text(encoding="utf-8")):
            c = meddg_case(dlg)
            if c:
                (withd if c[2] else without).append(c)
    random.Random(2026).shuffle(without)
    keep = withd + without[:round(none_share * len(withd) / (1 - none_share))]
    return [feats(known, sr) for sr, known, _ in keep], [cls for _, _, cls in keep]


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    train, dev_raw, test_raw = load("train"), load("dev"), load("test")
    gold = {**{k: labels(v) for k, v in dev_raw.items()}, **{k: labels(v) for k, v in test_raw.items()}}
    ids = sorted(train)
    random.Random(2026).shuffle(ids)
    dev, test = episodes("dev"), episodes("test")
    sub = [l.strip() for l in SUBSET.read_text().splitlines() if l.strip()]
    kimi_ids = set(json.loads((EVAL / "med_llm_preds__kimi.json").read_text(encoding="utf-8"))["知识库每答一题重算，问 5 个后"])
    none_share = sum(not labels(v) for v in train.values()) / len(train)
    out = {}
    for name, frac, med in (("imcs25", 0.25, False), ("imcs50", 0.5, False), ("imcs100", 1.0, False),
                            ("imcs100_meddg", 1.0, True)):
        part = {k: train[k] for k in ids[:round(frac * len(ids))]}
        X, Y = train_samples(part)
        if med:
            mx, my = meddg_rows(none_share)
            X, Y = X + mx, Y + my
        cnt = {}
        for fs in X:
            for f in set(fs):
                cnt[f] = cnt.get(f, 0) + 1
        vocab = sorted(f for f, c in cnt.items() if c >= 12)
        fdev = settings("dev")
        best = None
        for l2 in (3e-3, 1e-2, 3e-2):
            m = MultiLR(vocab).fit(X, Y, l2)
            P = {s: [(m.probs(feats(fn(e), e["self_report"])), gold[e["id"]]) for e in dev] for s, fn in fdev.items()}
            for thr in (0.2, 0.25, 0.3, 0.35, 0.4, 0.45, 0.5):
                f1 = sum(score([(pick(p, thr), g) for p, g in rows])["f1"] for rows in P.values()) / len(P)
                if best is None or f1 > best[0]:
                    best = (f1, l2, thr, m)
        _, l2, thr, m = best
        r = {"rows": len(X), "features": len(vocab), "l2": l2, "threshold": thr, "test": {}}
        preds = {}
        for s in (MAIN, "只听家长开头的话"):
            fn = settings("test")[s]
            pr = {e["id"]: m.probs(feats(fn(e), e["self_report"])) for e in test}
            web = {i: pick(p, thr, rx_min=RX_MIN) for i, p in pr.items()}
            alone = {i: pick(p, thr) for i, p in pr.items()}
            r["test"][s] = {"website": score([(web[e["id"]], gold[e["id"]]) for e in test]),
                            "model": score([(alone[e["id"]], gold[e["id"]]) for e in test])}
            if s == MAIN:
                preds = {"website": web, "model": alone}
                ks = [i for i in sub if i in kimi_ids]
                r["kimi_subset"] = {"n": len(ks), "website": score([(web[i], gold[i]) for i in ks]),
                                    "model": score([(alone[i], gold[i]) for i in ks])}
        out[name] = r
        w = r["test"][MAIN]["website"]
        print(f"{name:14s} rows {len(X):6d}  l2 {l2:g} thr {thr}  test F1 {w['sample_f1']} {w['sample_f1_ci']}  "
              f"first {w['first_right']}  model F1 {r['test'][MAIN]['model']['sample_f1']}  "
              f"Kimi-subset F1 {r['kimi_subset']['website']['sample_f1']}", flush=True)
        (EVAL / f"med_lr_preds__{name}.json").write_text(json.dumps(preds, ensure_ascii=False), encoding="utf-8")
        (EVAL / "med_lr_scaling.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
