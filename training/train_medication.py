"""Train the medication model: which drug classes a doctor recommends for this child (IMCS-21, 19 classes).

    python training/train_medication.py

Labels  = the drug classes the doctor recommended in the consultation: the doctor's sentences annotated as
          Inform-Drug_Recommendation plus the 建议 of the two medical reports, mapped to classes with
          app/knowledge/medication_classes.py (negated mentions such as 不用吃抗生素 are skipped).
Input   = the same as the diagnosis model: symptom statuses + the parent's own words (character 1-2-grams); trained on
          the 2,472 TRAINING consultations, each shown with different parts of its symptoms known.
Model   = one logistic regression per class (numpy, Adam, L2). L2 and the probability threshold for listing a class
          are chosen on the DEV split (mean micro-F1 over the information settings); test is only reported.
Website rule: prescription-only classes (antibiotics, antivirals, nebulised drugs ...) are listed only when the model
          is at least RX_MIN sure (a fixed safety rule, not tuned: the model alone suggested antibiotics twice as often as
          the doctors did); reported next to the model without it.
Compared with: the 2 most common classes overall; the most common classes of the predicted diagnosis (diagnosis model
          -> classes doctors use for it most often in train); the same with the doctor's own diagnosis (reference).
Also reported: how often antibiotics are suggested, by the doctors and by the model, and calibration of the shown
          probability ("类似情况下约 xx% 的医生会用").
Output  = app/knowledge/medication_model.json, data/derived/inquiry_eval/medication_eval.json
"""
import json
import random
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "training"))
from app.knowledge import inquiry  # noqa: E402
from app.knowledge.inquiry import ASKABLE, canon, text_features  # noqa: E402
from app.knowledge.medication import INFO  # noqa: E402
from app.knowledge.medication_classes import NAMES, classes_in  # noqa: E402
from eval_inquiry import EVAL, boot, episodes  # noqa: E402
from eval_diagnosis import known_after, traj  # noqa: E402
from prepare_inquiry import episode, load  # noqa: E402

OUT = ROOT / "app" / "knowledge" / "medication_model.json"
K = len(NAMES)
RX = {c for c, v in INFO.items() if v["rx"]}
RX_MIN = 0.5


def labels(dv) -> list:
    s = set()
    for u in dv["dialogue"]:
        if u["speaker"] == "医生" and u.get("dialogue_act") == "Inform-Drug_Recommendation":
            s.update(classes_in(u["sentence"]))
    for r in dv.get("report") or []:
        s.update(classes_in(r.get("建议", "")))
    return [c for c in NAMES if c in s]


def feats(known: dict, text: str) -> list:
    return [f"s:{canon(s)}={l}" for s, l in known.items()] + text_features(text)


def train_samples(train):
    rng = random.Random(2026)
    X, Y = [], []
    for did, dv in train.items():
        e, y = episode(did, dv), labels(dv)
        hidden = list(e["target"].items())
        states = [dict(e["explicit"]), {**e["explicit"], **e["target"]}]
        for _ in range(4):
            k = rng.randint(1, max(1, len(hidden)))
            states.append({**e["explicit"], **dict(rng.sample(hidden, min(k, len(hidden))))})
        for st in states:
            for s in rng.sample(sorted(ASKABLE), 2):
                st.setdefault(s, "0")
            X.append(feats(st, e["self_report"]))
            Y.append(y)
    return X, Y


class MultiLR:
    def __init__(self, vocab):
        self.vocab = {f: i for i, f in enumerate(vocab)}

    def mat(self, X):
        M = np.zeros((len(X), len(self.vocab)), dtype=np.float32)
        for r, fs in enumerate(X):
            for f in fs:
                j = self.vocab.get(f)
                if j is not None:
                    M[r, j] = 1.0
        return M

    def fit(self, X, Y, l2, epochs=300, lr=0.05):
        M = self.mat(X)
        T = np.array([[c in y for c in NAMES] for y in Y], dtype=np.float32)
        self.W = np.zeros((M.shape[1], K), dtype=np.float32)
        self.b = np.log((T.mean(0) + 1e-3) / (1 - T.mean(0) + 1e-3)).astype(np.float32)
        mW, vW, mb, vb = 0 * self.W, 0 * self.W, 0 * self.b, 0 * self.b
        for t in range(1, epochs + 1):
            P = 1 / (1 + np.exp(-(M @ self.W + self.b)))
            G = (P - T) / len(Y)
            gW, gb = M.T @ G + l2 * self.W, G.sum(0)
            for g, m, v, par in ((gW, mW, vW, self.W), (gb, mb, vb, self.b)):
                m[:] = 0.9 * m + 0.1 * g
                v[:] = 0.999 * v + 0.001 * g * g
                par -= lr * (m / (1 - 0.9 ** t)) / (np.sqrt(v / (1 - 0.999 ** t)) + 1e-8)
        return self

    def probs(self, fs):
        z = self.b.copy()
        for f in fs:
            j = self.vocab.get(f)
            if j is not None:
                z += self.W[j]
        return dict(zip(NAMES, (1 / (1 + np.exp(-z))).tolist()))


def settings(split):
    T = traj(f"traj_{split}__kb_similar_dynamic.jsonl")
    return {"只听家长开头的话": lambda e: dict(e["explicit"]),
            "知识库每答一题重算，问 5 个后": lambda e: known_after(e, T[e["id"]], 5),
            "知识库每答一题重算，问 10 个后": lambda e: known_after(e, T[e["id"]], 10),
            "完美问诊（全部可问的症状，上限）": lambda e: {**e["explicit"], **e["target"]}}


def pick(p: dict, thr: float, kmax=4, rx_min=None) -> list:
    return [c for c, v in sorted(p.items(), key=lambda kv: -kv[1])
            if v >= thr and (rx_min is None or c not in RX or v >= rx_min)][:kmax]


def score(pred_gold):
    """pred_gold: [(pred list, gold list)] -> micro P/R/F1, sample F1 and 'first one right' over cases with a gold."""
    tp = sum(len(set(p) & set(g)) for p, g in pred_gold)
    npred, ngold = sum(len(p) for p, _ in pred_gold), sum(len(g) for _, g in pred_gold)
    P, R = tp / max(1, npred), tp / max(1, ngold)
    withg = [(p, g) for p, g in pred_gold if g]
    sf = [2 * len(set(p) & set(g)) / (len(p) + len(g)) for p, g in withg]
    first = [1.0 if p and p[0] in g else 0.0 for p, g in withg]
    none_ok = [1.0 if not p else 0.0 for p, g in pred_gold if not g]
    return {"precision": round(100 * P, 1), "recall": round(100 * R, 1), "f1": round(100 * 2 * P * R / max(1e-9, P + R), 1),
            "sample_f1": round(100 * sum(sf) / max(1, len(sf)), 1), "sample_f1_ci": boot(sf) if sf else None,
            "first_right": round(100 * sum(first) / max(1, len(first)), 1),
            "no_drug_when_doctor_gave_none": round(100 * sum(none_ok) / max(1, len(none_ok)), 1),
            "per_case": round(npred / max(1, len(pred_gold)), 2), "n": len(pred_gold), "n_with_drug": len(withg)}


def by_diagnosis(train):
    """For each diagnosis, how often doctors used each class in train."""
    cnt, n = {}, {}
    for dv in train.values():
        d = dv["diagnosis"]
        n[d] = n.get(d, 0) + 1
        for c in labels(dv):
            cnt.setdefault(d, {}).setdefault(c, 0)
            cnt[d][c] += 1
    return {d: {c: cnt.get(d, {}).get(c, 0) / n[d] for c in NAMES} for d in n}


def evaluate(model, thr, eps, gold, split, freq, prior, base_thr):
    out = {}
    for name, fn in settings(split).items():
        rows = {"website": [], "model": [], "prior": [], "dx_pred": [], "dx_gold": []}
        top2 = sorted(prior, key=prior.get, reverse=True)[:2]
        for e in eps:
            st, g = fn(e), gold[e["id"]]
            p = model.probs(feats(st, e["self_report"]))
            rows["website"].append((pick(p, thr, rx_min=RX_MIN), g))
            rows["model"].append((pick(p, thr), g))
            rows["prior"].append((top2, g))
            probs = inquiry.classify(st, e["self_report"])
            d = max(probs, key=probs.get)
            rows["dx_pred"].append((pick(freq[d], base_thr), g))
            rows["dx_gold"].append((pick(freq[e["diagnosis"]], base_thr), g))
        out[name] = {k: score(v) for k, v in rows.items()}
    return out


def antibiotics(model, thr, eps, gold, split):
    fn = settings(split)["知识库每答一题重算，问 5 个后"]
    viral = {"上呼吸道感染", "小儿感冒", "小儿支气管炎", "小儿腹泻", "小儿发热", "小儿咳嗽"}
    doc = [("抗生素" in gold[e["id"]]) for e in eps]
    P = [model.probs(feats(fn(e), e["self_report"])) for e in eps]
    mod = [("抗生素" in pick(p, thr)) for p in P]
    web = [("抗生素" in pick(p, thr, rx_min=RX_MIN)) for p in P]
    vi = [i for i, e in enumerate(eps) if e["diagnosis"] in viral]
    pct = lambda xs: round(100 * sum(xs) / max(1, len(xs)), 1)  # noqa: E731
    return {"doctors": pct(doc), "model": pct(mod), "website": pct(web), "doctors_common_viral": pct([doc[i] for i in vi]),
            "model_common_viral": pct([mod[i] for i in vi]), "website_common_viral": pct([web[i] for i in vi]),
            "n": len(eps), "n_common_viral": len(vi)}


def reliability(model, eps, gold, split, bins=10):
    fn = settings(split)["知识库每答一题重算，问 5 个后"]
    pts = []
    for e in eps:
        p = model.probs(feats(fn(e), e["self_report"]))
        for c, v in p.items():
            pts.append((v, c in gold[e["id"]]))
    out, ece = [], 0.0
    for b in range(bins):
        lo, hi = b / bins, (b + 1) / bins
        sel = [(v, y) for v, y in pts if lo <= v < hi or (b == bins - 1 and v == 1)]
        if sel:
            sp, rt = sum(v for v, _ in sel) / len(sel), sum(y for _, y in sel) / len(sel)
            ece += len(sel) / len(pts) * abs(sp - rt)
            out.append({"bin": f"{lo:.1f}-{hi:.1f}", "n": len(sel), "shown": round(100 * sp, 1), "right": round(100 * rt, 1)})
    return {"ece": round(100 * ece, 2), "bins": out}


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    train, dev_raw, test_raw = load("train"), load("dev"), load("test")
    gold = {**{k: labels(v) for k, v in dev_raw.items()}, **{k: labels(v) for k, v in test_raw.items()}}
    X, Y = train_samples(train)
    cnt = {}
    for fs in X:
        for f in set(fs):
            cnt[f] = cnt.get(f, 0) + 1
    vocab = sorted(f for f, c in cnt.items() if c >= 12)
    print(f"{len(X)} samples from {len(train)} consultations, {len(vocab)} features, {K} classes", flush=True)
    freq = by_diagnosis(train)
    ntr = len(train)
    prior = {c: sum(c in labels(dv) for dv in train.values()) / ntr for c in NAMES}
    dev, test = episodes("dev"), episodes("test")
    fdev = {k: v for k, v in settings("dev").items()}
    best = None
    for l2 in (3e-3, 1e-2, 3e-2):
        m = MultiLR(vocab).fit(X, Y, l2)
        P = {name: [(m.probs(feats(fn(e), e["self_report"])), gold[e["id"]]) for e in dev] for name, fn in fdev.items()}
        for thr in (0.2, 0.25, 0.3, 0.35, 0.4, 0.45, 0.5):
            f1 = sum(score([(pick(p, thr), g) for p, g in rows])["f1"] for rows in P.values()) / len(P)
            if best is None or f1 > best[0]:
                best = (f1, l2, thr, m)
        print(f"l2={l2:g}: best dev micro-F1 so far {best[0]:.1f} (l2={best[1]:g}, thr={best[2]})", flush=True)
    _, l2, thr, m = best
    # the baselines' threshold (a class is listed when doctors used it in >= x of the cases), also chosen on dev
    bbest = None
    for bt in (0.1, 0.15, 0.2, 0.25, 0.3, 0.35, 0.4):
        rows = []
        for e in dev:
            probs = inquiry.classify(fdev["知识库每答一题重算，问 5 个后"](e), e["self_report"])
            rows.append((pick(freq[max(probs, key=probs.get)], bt), gold[e["id"]]))
        f1 = score(rows)["f1"]
        if bbest is None or f1 > bbest[0]:
            bbest = (f1, bt)
    base_thr = bbest[1]
    res = {"l2": l2, "threshold": thr, "rx_min": RX_MIN, "baseline_threshold": base_thr, "features": len(vocab), "samples": len(X),
           "classes": NAMES, "train_rate": {c: round(100 * prior[c], 1) for c in NAMES},
           "dev": evaluate(m, thr, dev, gold, "dev", freq, prior, base_thr),
           "test": evaluate(m, thr, test, gold, "test", freq, prior, base_thr),
           "antibiotics_test": antibiotics(m, thr, test, gold, "test"),
           "reliability_test": reliability(m, test, gold, "test"),
           "per_class_test": {}}
    fn = settings("test")["知识库每答一题重算，问 5 个后"]
    preds = [(pick(m.probs(feats(fn(e), e["self_report"])), thr, rx_min=RX_MIN), gold[e["id"]]) for e in test]
    for c in NAMES:
        tp = sum(c in p and c in g for p, g in preds)
        np_, ng = sum(c in p for p, _ in preds), sum(c in g for _, g in preds)
        res["per_class_test"][c] = {"doctor": ng, "model": np_, "precision": round(100 * tp / max(1, np_), 1),
                                    "recall": round(100 * tp / max(1, ng), 1)}
    (EVAL / "medication_eval.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    for k, v in res["test"].items():
        print(f"test {k}")
        for a, s in v.items():
            print(f"   {a:8s} P {s['precision']:5.1f} R {s['recall']:5.1f} F1 {s['f1']:5.1f}  sampleF1 {s['sample_f1']:5.1f} "
                  f"{s['sample_f1_ci']}  first {s['first_right']:5.1f}  none-ok {s['no_drug_when_doctor_gave_none']:5.1f} "
                  f"per-case {s['per_case']}")
    print("antibiotics", res["antibiotics_test"])
    print("reliability ECE", res["reliability_test"]["ece"])
    keep = {f: [round(float(x), 4) for x in m.W[j]] for f, j in m.vocab.items() if np.abs(m.W[j]).max() >= 5e-3}
    OUT.write_text(json.dumps({"meta": {"source": "IMCS-21 train split; training/train_medication.py", "l2": l2,
                                        "threshold": thr, "rx_min": RX_MIN, "classes": NAMES},
                               "bias": [round(float(x), 4) for x in m.b], "w": keep},
                              ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print("wrote", OUT, f"({OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
