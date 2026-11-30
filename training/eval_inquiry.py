"""Measure inquiry ability with simulated parents built from IMCS-21 (statistical policies; no GPU, no API).

    python training/eval_inquiry.py tune            # grid-search the similar-consultations policy on DEV
    python training/eval_inquiry.py run [--split test]   # all statistical arms, write results_<split>.json
    python training/eval_inquiry.py nextq [--split test] # offline next-question hit rate of the KB policy

Simulated parent (one per consultation): at the start the agent knows only what the parent stated
(explicit symptoms + the parent's own text). Each turn the agent asks about ONE symptom; the parent answers
with the status the real consultation established (有 / 没有 / 不确定). A symptom that never came up in the
real consultation is answered "没有". The episode's target is every askable symptom the real doctor
uncovered beyond what the parent stated (prepare_inquiry.py).

Metrics after k questions (k = 1..10):
  recall     share of the target symptoms the agent has asked about (mean over consultations with a target)
  pos_recall same, counting only symptoms the child HAS (mean over consultations with at least one)
  precision  share of questions that hit a target symptom
95 % bootstrap intervals (1,000 resamples of consultations) for recall@3/5/10.

The same simulator core (simulate) is used by eval_inquiry_llm.py for the model arms.
"""
import argparse
import itertools
import json
import random
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.knowledge import inquiry, question_checklist as qc  # noqa: E402
from app.knowledge.inquiry import ASKABLE, PARAMS, canon  # noqa: E402

EVAL = ROOT / "data" / "derived" / "inquiry_eval"
KMAX = 10


def episodes(split):
    return [json.loads(l) for l in (EVAL / f"episodes_{split}.jsonl").read_text(encoding="utf-8").splitlines()]


# ------------------------------------------------------------------ simulator core
STOP = "__stop__"


def simulate(eps, choose_batch, k=KMAX, log=None, init_known=None):
    """Run all episodes in lock-step (so model arms can batch). choose_batch(states) -> [symptom, None or STOP]
    where each state is {"ep", "known", "asked"}. Returns per-episode lists of asked symptoms.

    init_known  {episode id: known dict} to start from what an extractor understood of the parent's words
                instead of the gold explicit symptoms; asking about a symptom the parent already stated is
                then answered truthfully but counted as a repeat.
    STOP        the policy decides it has asked enough; the episode asks nothing more."""
    states = [{"ep": e, "known": dict(init_known[e["id"]] if init_known is not None else e["explicit"]),
               "asked": [], "repeats": 0, "stopped": False} for e in eps]
    for _ in range(k):
        live = [st for st in states if not st["stopped"]]
        if not live:
            break
        picks = choose_batch(live)
        for st, s in zip(live, picks):
            if s == STOP:
                st["stopped"] = True
                continue
            s = canon(s) if s else None
            if not s or s in st["asked"] or s in st["known"]:
                st["asked"].append(None)                 # wasted question (invalid or repeated)
                continue
            st["asked"].append(s)
            ep = st["ep"]
            if s in ep["explicit"] and s not in ep["target"]:
                st["repeats"] += 1
            st["known"][s] = ep["target"].get(s) or ep["explicit"].get(s) or "0"
    for st in states:
        st["ep"]["_repeats"] = st["repeats"]
    if log:
        with open(log, "w", encoding="utf-8") as f:
            for st in states:
                f.write(json.dumps({"id": st["ep"]["id"], "asked": st["asked"], "repeats": st["repeats"],
                                    "hits": [s in st["ep"]["target"] for s in st["asked"]]}, ensure_ascii=False) + "\n")
    return [st["asked"] for st in states]


def final_metrics(eps, asked_lists):
    """For arms that may stop early: recall at the end, questions asked, hit rate per question."""
    rec, pos, n_q, hits_all = [], [], [], 0
    for e, asked in zip(eps, asked_lists):
        a = [s for s in asked if s]
        tgt = e["target"]
        hits = [s for s in a if s in tgt]
        hits_all += len(hits)
        n_q.append(len(asked))
        if tgt:
            rec.append(len(hits) / len(tgt))
        p = [s for s, l in tgt.items() if l == "1"]
        if p:
            pos.append(sum(1 for s in a if s in p) / len(p))
    return {"recall": round(100 * sum(rec) / len(rec), 1), "recall_ci": boot(rec),
            "pos_recall": round(100 * sum(pos) / len(pos), 1),
            "questions_mean": round(sum(n_q) / len(n_q), 2),
            "hit_per_question": round(100 * hits_all / max(1, sum(n_q)), 1),
            "repeats": sum(e.get("_repeats", 0) for e in eps)}


def per_episode(eps, asked_lists, k):
    rec, pos, prec = [], [], []
    for e, asked in zip(eps, asked_lists):
        a = [s for s in asked[:k] if s]
        tgt = e["target"]
        hits = [s for s in a if s in tgt]
        prec.append(len(hits) / k)
        if tgt:
            rec.append(len(hits) / len(tgt))
        p = [s for s, l in tgt.items() if l == "1"]
        if p:
            pos.append(sum(1 for s in a if s in p) / len(p))
    return rec, pos, prec


def boot(xs, n=1000, seed=2026):
    rng = random.Random(seed)
    m = [sum(rng.choice(xs) for _ in xs) / len(xs) for _ in range(n)]
    m.sort()
    return [round(100 * m[int(0.025 * n)], 1), round(100 * m[int(0.975 * n) - 1], 1)]


def metrics(eps, asked_lists, ci=True):
    out = {"n_episodes": len(eps), "with_target": sum(1 for e in eps if e["target"]),
           "wasted": sum(1 for a in asked_lists for s in a if s is None)}
    for k in range(1, KMAX + 1):
        rec, pos, prec = per_episode(eps, asked_lists, k)
        out[f"recall@{k}"] = round(100 * sum(rec) / len(rec), 1)
        out[f"pos_recall@{k}"] = round(100 * sum(pos) / len(pos), 1)
        out[f"precision@{k}"] = round(100 * sum(prec) / len(prec), 1)
        if ci and k in (3, 5, 10):
            out[f"recall@{k}_ci"] = boot(rec)
    return out


# ------------------------------------------------------------------ statistical policies
class KB:
    """Vectorised version of inquiry.rank (same semantics; checked against it in self_check)."""

    def __init__(self, cases):
        self.vocab = sorted({s for c in cases for s in c})
        self.idx = {s: i for i, s in enumerate(self.vocab)}
        code = {"1": 1, "0": 2, "2": 3}
        self.L = np.zeros((len(cases), len(self.vocab)), dtype=np.int8)       # 0 = not discussed
        for r, c in enumerate(cases):
            for s, l in c.items():
                self.L[r, self.idx[s]] = code[l]
        self.ask_mask = np.array([s in ASKABLE for s in self.vocab])
        self.D = (self.L > 0).astype(np.float64)

    def weights(self, known, p):
        w = np.ones(self.L.shape[0])
        for s, lab in known.items():
            j = self.idx.get(canon(s))
            if j is None:
                if lab == "1":
                    w *= p["pos_miss"]      # nobody in the KB had it: every case "lacks" it equally
                continue
            col = self.L[:, j]
            if lab == "1":
                w *= np.where(col == 1, p["pos_match"], np.where(col > 0, 1.0, p["pos_miss"]))
            elif lab == "0":
                w *= np.where(col == 1, p["neg_conflict"], np.where(col == 2, p["neg_match"], 1.0))
            elif lab == "2":
                w *= np.where(col > 0, p["unsure_match"], 1.0)
        return w

    def rank(self, known, asked, k, p):
        w = self.weights(known, p)
        score = w @ self.D
        score[~self.ask_mask] = -1
        for s in list(known) + list(asked):
            j = self.idx.get(canon(s or ""))
            if j is not None:
                score[j] = -1
        order = np.argsort(-score, kind="stable")[:k]
        tot = w.sum()
        return [(self.vocab[j], score[j] / tot) for j in order if score[j] > 0]


def arm_knn(kb, p, dynamic=True):
    def choose(states):
        out = []
        for st in states:
            known = st["known"] if dynamic else st["ep"]["explicit"]
            asked = [s for s in st["asked"] if s]
            r = kb.rank(known, asked, 1, p)
            out.append(r[0][0] if r else None)
        return out
    return choose


def arm_knn_stop(kb, p, threshold):
    """Dynamic policy that stops when the best remaining candidate was discussed in < threshold of similar cases."""
    def choose(states):
        out = []
        for st in states:
            r = kb.rank(st["known"], [s for s in st["asked"] if s], 1, p)
            out.append(r[0][0] if r and r[0][1] >= threshold else STOP)
        return out
    return choose


def arm_static_list(order_fn):
    """A fixed question order decided at the start (order_fn(ep) -> list), skipping known/asked."""
    cache = {}

    def choose(states):
        out = []
        for st in states:
            lst = cache.setdefault(st["ep"]["id"], order_fn(st["ep"]))
            nxt = next((s for s in lst if s not in st["known"] and s not in st["asked"]), None)
            out.append(nxt)
        return out
    return choose


def global_order(cases):
    cnt = {}
    for c in cases:
        for s in c:
            if s in ASKABLE:
                cnt[s] = cnt.get(s, 0) + 1
    return [s for s, _ in sorted(cnt.items(), key=lambda kv: -kv[1])]


def checklist_order(ep):
    """The A1 follow-ups before this work: doctors' ask rates for the stated complaints (static, 42 symptoms)."""
    chiefs = [s for s, l in ep["explicit"].items() if l == "1"]
    if not chiefs:
        chiefs = ["__none__"]
    return [canon(s) for s, _, _ in qc.rank(chiefs, exclude=(), k=50, min_rate=0.0)]


def random_order(seed):
    pool = sorted(ASKABLE)

    def f(ep):
        r = random.Random(f"{seed}-{ep['id']}")
        x = pool[:]
        r.shuffle(x)
        return x
    return f


# ------------------------------------------------------------------ commands
def self_check(kb, eps):
    """The app's pure-Python inquiry.rank must give the same top-5 as the vectorised KB.rank."""
    bad = 0
    for e in eps[:50]:
        a = [s for s, _, _ in inquiry.rank(e["explicit"], k=5)]
        b = [s for s, _ in kb.rank(e["explicit"], [], 5, PARAMS)]
        bad += a != b
    print(f"self-check: app rank == eval rank on {50 - bad}/50 states")


def tune():
    cases = inquiry.kb()["cases"]
    kb = KB(cases)
    eps = episodes("dev")
    grid = {"pos_match": [2, 4, 6, 10], "pos_miss": [0.05, 0.15, 0.3, 0.6], "neg_conflict": [0.3, 1.0],
            "neg_match": [1.0, 1.5], "unsure_match": [1.0, 1.5]}
    rows = []
    for vals in itertools.product(*grid.values()):
        p = dict(zip(grid, vals))
        asked = simulate(eps, arm_knn(kb, p), k=5)
        m = metrics(eps, asked, ci=False)
        rows.append((m["recall@5"], m["pos_recall@5"], p))
    rows.sort(key=lambda r: (-r[0], -r[1]))
    for r in rows[:8]:
        print(r)
    (EVAL / "tuning_dev.json").write_text(json.dumps([{"recall@5": a, "pos_recall@5": b, "params": p} for a, b, p in rows],
                                                     ensure_ascii=False, indent=1), encoding="utf-8")


def run(split):
    cases = inquiry.kb()["cases"]
    kb = KB(cases)
    eps = episodes(split)
    self_check(kb, eps)
    arms = {
        "random": arm_static_list(random_order(2026)),
        "global_frequency": arm_static_list(lambda ep, g=global_order(cases): g),
        "checklist_A1_before": arm_static_list(checklist_order),
        "kb_similar_static": arm_knn(kb, PARAMS, dynamic=False),
        "kb_similar_dynamic": arm_knn(kb, PARAMS, dynamic=True),
        # what the website uses: same policy, but a danger sign seen in >= 10 % of similar cases goes first
        "kb_similar_dynamic_danger_first": lambda states: [
            (inquiry.candidates(st["known"], asked=[s for s in st["asked"] if s], k=1) or [(None,)])[0][0]
            for st in states],
    }
    res = {"split": split, "params": PARAMS, "arms": {}}
    for name, choose in arms.items():
        asked = simulate(eps, choose, log=EVAL / f"traj_{split}__{name}.jsonl")
        res["arms"][name] = metrics(eps, asked)
        m = res["arms"][name]
        print(f"{name:24s} recall@3 {m['recall@3']:5.1f}  @5 {m['recall@5']:5.1f} {m['recall@5_ci']}  "
              f"@10 {m['recall@10']:5.1f}  pos@5 {m['pos_recall@5']:5.1f}  prec@5 {m['precision@5']:5.1f}")
    res["stopping"] = {}
    for th in (0.10, 0.15, 0.20, 0.25, 0.30):
        asked = simulate(eps, arm_knn_stop(kb, PARAMS, th), k=KMAX)
        m = final_metrics(eps, asked)
        res["stopping"][f"{th:.2f}"] = m
        print(f"stop below {th:.0%}: recall {m['recall']:5.1f} pos {m['pos_recall']:5.1f} "
              f"questions {m['questions_mean']:.2f} hit/question {m['hit_per_question']}")
    (EVAL / f"results_{split}__stats.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")


def nextq(split):
    """Offline: before each real doctor question, does the policy's top-1 / top-5 contain what the doctor asked?"""
    kb = KB(inquiry.kb()["cases"])
    rows = [json.loads(l) for l in (EVAL / f"nextq_{split}.jsonl").read_text(encoding="utf-8").splitlines()]
    h1 = h5 = 0
    for r in rows:
        top = [s for s, _ in kb.rank(r["known"], [], 5, PARAMS)]
        h1 += bool(top[:1] and top[0] in r["gold"])
        h5 += any(s in r["gold"] for s in top)
    out = {"split": split, "n": len(rows), "kb_hit@1": round(100 * h1 / len(rows), 1), "kb_hit@5": round(100 * h5 / len(rows), 1)}
    print(out)
    (EVAL / f"nextq_{split}__kb.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["tune", "run", "nextq"])
    ap.add_argument("--split", default="test")
    a = ap.parse_args()
    {"tune": lambda: tune(), "run": lambda: run(a.split), "nextq": lambda: nextq(a.split)}[a.cmd]()
