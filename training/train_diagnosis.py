"""Train the diagnosis classifier used after A1's follow-ups (10 IMCS-21 pediatric diagnoses).

    python training/train_diagnosis.py

Input  = what a pre-consultation knows: symptom statuses (有 / 没有 / 不确定, standard names) + the parent's own
         words (character 1-2-grams; e.g. "个月", "黄", "干"). Training uses only the 2,472 TRAINING consultations; every
         one is shown several times with a different random part of its symptoms known, so the model works with the
         partial information of a real pre-consultation (only the opening words, or the opening + some answers).
Model  = multinomial logistic regression (numpy, Adam, L2); the strength of L2 is chosen on the dev split.
Output = app/knowledge/diagnosis_model.json (only non-zero weights; the app scores it in pure Python).
Prints top-1 / top-3 accuracy on dev and test in the same settings as training/eval_diagnosis.py.
"""
import json
import random
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "training"))
from app import jsonfmt  # noqa: E402
from app.knowledge import inquiry  # noqa: E402
from app.knowledge.inquiry import ASKABLE, DISEASES, canon, text_features  # noqa: E402
from eval_inquiry import EVAL, boot, episodes  # noqa: E402
from eval_diagnosis import known_after, traj  # noqa: E402
from prepare_inquiry import episode, load  # noqa: E402

OUT = ROOT / "app" / "knowledge" / "diagnosis_model.json"
SUBSET = ROOT / "data" / "derived" / "imcs21_sft" / "test_subset200.txt"


def feats(known: dict, text: str) -> list:
    return [f"s:{canon(s)}={l}" for s, l in known.items()] + text_features(text)


def train_samples(train):
    rng = random.Random(2026)
    X, y = [], []
    for did, dv in train.items():
        e = episode(did, dv)
        hidden = list(e["target"].items())
        states = [dict(e["explicit"]), {**e["explicit"], **e["target"]}]
        for _ in range(4):                                   # partial knowledge, as after a few follow-ups
            k = rng.randint(1, max(1, len(hidden)))
            states.append({**e["explicit"], **dict(rng.sample(hidden, min(k, len(hidden))))})
        for st in states:
            # unknown symptoms a parent would deny also appear: random "没有" answers to common symptoms
            for s in rng.sample(sorted(ASKABLE), 2):
                st.setdefault(s, "0")
            X.append(feats(st, e["self_report"]))
            y.append(DISEASES.index(e["diagnosis"]))
    return X, y


class LogReg:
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

    def fit(self, X, y, l2, epochs=300, lr=0.05):
        M, Y = self.mat(X), np.eye(len(DISEASES), dtype=np.float32)[y]
        self.W = np.zeros((M.shape[1], len(DISEASES)), dtype=np.float32)
        self.b = np.zeros(len(DISEASES), dtype=np.float32)
        mW, vW, mb, vb = 0 * self.W, 0 * self.W, 0 * self.b, 0 * self.b
        for t in range(1, epochs + 1):
            Z = M @ self.W + self.b
            Z -= Z.max(1, keepdims=True)
            P = np.exp(Z)
            P /= P.sum(1, keepdims=True)
            G = (P - Y) / len(y)
            gW, gb = M.T @ G + l2 * self.W, G.sum(0)
            for g, m, v, par in ((gW, mW, vW, self.W), (gb, mb, vb, self.b)):
                m[:] = 0.9 * m + 0.1 * g
                v[:] = 0.999 * v + 0.001 * g * g
                par -= lr * (m / (1 - 0.9 ** t)) / (np.sqrt(v / (1 - 0.999 ** t)) + 1e-8)
        return self

    def rank(self, fs):
        z = self.b.copy()
        for f in fs:
            j = self.vocab.get(f)
            if j is not None:
                z += self.W[j]
        return [DISEASES[i] for i in np.argsort(-z, kind="stable")]


def settings(eps, split):
    T = {k: traj(f"traj_{split}__{a}.jsonl") for k, a in (("old", "checklist_A1_before"), ("kb", "kb_similar_dynamic"))}
    s = {"只听家长开头的话": lambda e: dict(e["explicit"]),
         "改进前清单问 5 个后": lambda e: known_after(e, T["old"][e["id"]], 5),
         "知识库每答一题重算，问 5 个后": lambda e: known_after(e, T["kb"][e["id"]], 5),
         "知识库每答一题重算，问 10 个后": lambda e: known_after(e, T["kb"][e["id"]], 10),
         "完美问诊（全部可问的症状，上限）": lambda e: {**e["explicit"], **e["target"]}}
    if split == "test":
        W = traj("traj_local_200__ask_kb.jsonl")
        s["网站做法问 5 个后（200 段）"] = lambda e: known_after(e, W[e["id"]], 5) if e["id"] in W else None
        s["网站做法问 10 个后（200 段）"] = lambda e: known_after(e, W[e["id"]], 10) if e["id"] in W else None
    return s


def evaluate(model, eps, split):
    out = {}
    for name, fn in settings(eps, split).items():
        t1, t3 = [], []
        for e in eps:
            st = fn(e)
            if st is None:
                continue
            r = model.rank(feats(st, e["self_report"]))
            t1.append(1.0 if r[0] == e["diagnosis"] else 0.0)
            t3.append(1.0 if e["diagnosis"] in r[:3] else 0.0)
        out[name] = {"n": len(t1), "top1": round(100 * sum(t1) / len(t1), 1), "top1_ci": boot(t1),
                     "top3": round(100 * sum(t3) / len(t3), 1)}
    return out


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    train = load("train")
    X, y = train_samples(train)
    cnt = {}
    for fs in X:
        for f in set(fs):
            cnt[f] = cnt.get(f, 0) + 1
    vocab = sorted(f for f, c in cnt.items() if c >= 12)      # seen in at least 2 consultations
    print(f"{len(X)} training samples from {len(train)} consultations, {len(vocab)} features", flush=True)
    dev, test = episodes("dev"), episodes("test")
    best = None
    for l2 in (3e-3, 1e-2, 3e-2):
        m = LogReg(vocab).fit(X, y, l2)
        r = evaluate(m, dev, "dev")
        mean = sum(v["top1"] for v in r.values()) / len(r)
        print(f"l2={l2:g}: dev mean top-1 {mean:.1f}  " + "  ".join(f"{k[:6]} {v['top1']}" for k, v in r.items()), flush=True)
        if best is None or mean > best[0]:
            best = (mean, l2, m)
    _, l2, m = best
    res = {"l2": l2, "features": len(vocab), "samples": len(X), "dev": evaluate(m, dev, "dev"), "test": evaluate(m, test, "test")}
    (EVAL / "diagnosis_model_eval.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    for k, v in res["test"].items():
        print(f"  test {k:28s} top1 {v['top1']:5.1f} {v['top1_ci']}  top3 {v['top3']:5.1f}  n={v['n']}")
    keep = {f: [round(float(x), 4) for x in m.W[j]] for f, j in m.vocab.items() if np.abs(m.W[j]).max() >= 5e-3}
    OUT.write_text(jsonfmt.dumps({"meta": {"source": "IMCS-21 train split; training/train_diagnosis.py", "l2": l2,
                                           "classes": DISEASES}, "bias": [round(float(x), 4) for x in m.b], "w": keep}),
                   encoding="utf-8")                                       # one feature per line (app/jsonfmt.py)
    print("wrote", OUT, f"({OUT.stat().st_size // 1024} KB, {len(keep)} features)")


if __name__ == "__main__":
    main()
