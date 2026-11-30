"""Summarise the data-scaling check of the question model (training/run_scaling.cmd).

    python training/summarize_scaling.py

For each training-data size: the doctor questions it was trained on, the validation loss on 300 IMCS-21 dev
questions, and the original test metrics on IMCS-21 test: next-question hit@1 / hit@5 (840 real doctor questions)
and simulated-parent recall after 5 and 10 questions (200 consultations; model alone = "ask", website harness =
"ask_kb"), with 95 % CIs. Paired bootstrap of each step's gain (same 200 consultations).
Output: data/derived/inquiry_eval/scaling_eval.json
"""
import json
import math
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "training"))
from eval_inquiry import EVAL, episodes, per_episode  # noqa: E402

MODELS = ROOT.parent / "tools" / "models"
POINTS = [("conv_imcs25", "IMCS-21 训练集 25%", MODELS / "scaling" / "ask-conv-imcs25", "imcs25"),
          ("conv_imcs50", "IMCS-21 训练集 50%", MODELS / "scaling" / "ask-conv-imcs50", "imcs50"),
          ("conv_imcs100", "IMCS-21 训练集 100%", MODELS / "scaling" / "ask-conv-imcs100", "imcs100"),
          ("conv_imcs100_meddg", "IMCS-21 100% + MedDG", MODELS / "scaling" / "ask-conv-imcs100_meddg", "imcs100_meddg")]
# for comparison: the same recipe stopped after a fixed 2 epochs (100 % = the website's question model)
FIXED = [("fixed2ep_imcs25", "25%，固定 2 轮", MODELS / "scaling" / "ask-imcs25", "imcs25"),
         ("fixed2ep_imcs50", "50%，固定 2 轮", MODELS / "scaling" / "ask-imcs50", "imcs50"),
         ("imcs100", "100%，固定 2 轮（网站现用）", MODELS / "pediamind-ask-lora", "imcs100")]


def wilson(p, n, z=1.96):
    if not n:
        return None
    c = (p + z * z / (2 * n)) / (1 + z * z / n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return [round(100 * (c - h), 1), round(100 * (c + h), 1)]


def best_step(folder):
    """(best step, epochs trained) from the trainer state of an early-stopped run."""
    for f in [folder / "trainer_state.json"] + sorted(folder.glob("checkpoint-*/trainer_state.json"), reverse=True):
        if f.exists():
            s = json.loads(f.read_text(encoding="utf-8"))
            ck = s.get("best_model_checkpoint") or ""
            last = max((x.get("epoch", 0) for x in s.get("log_history", [])), default=None)
            return (int(ck.rsplit("-", 1)[-1]) if ck else None), (round(last, 2) if last else None)
    return None, None


def final_eval_loss(folder):
    if (folder / "eval_results.json").exists():
        v = json.loads((folder / "eval_results.json").read_text(encoding="utf-8")).get("eval_loss")
        if v is not None:
            return round(v, 4)
    for f in [folder / "trainer_state.json"] + sorted(folder.glob("checkpoint-*/trainer_state.json"), reverse=True):
        if f.exists():
            logs = json.loads(f.read_text(encoding="utf-8")).get("log_history", [])
            ev = [x["eval_loss"] for x in logs if "eval_loss" in x]
            if ev:
                return round(ev[-1], 4)
    return None


def traj(tag, arm):
    p = EVAL / f"traj_local_200__{arm}__{tag}.jsonl"
    if not p.exists():
        return None
    return {json.loads(l)["id"]: json.loads(l)["asked"] for l in p.read_text(encoding="utf-8").splitlines() if l.strip()}


def paired_gain(eps, a, b, k, n=2000, seed=2026):
    ra, _, _ = per_episode(eps, [a[e["id"]] for e in eps], k)
    rb, _, _ = per_episode(eps, [b[e["id"]] for e in eps], k)
    d = [y - x for x, y in zip(ra, rb)]
    rng = random.Random(seed)
    m = sorted(sum(rng.choice(d) for _ in d) / len(d) for _ in range(n))
    return {"gain": round(100 * sum(d) / len(d), 1), "ci": [round(100 * m[int(0.025 * n)], 1), round(100 * m[int(0.975 * n) - 1], 1)]}


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    stats = json.loads((ROOT / "data" / "derived" / "inquiry_sft_scaling" / "stats.json").read_text(encoding="utf-8"))
    ids = [l.strip() for l in (ROOT / "data" / "derived" / "imcs21_sft" / "test_subset200.txt").read_text().splitlines() if l.strip()]
    byid = {e["id"]: e for e in episodes("test")}
    eps = [byid[i] for i in ids if i in byid]
    rows, prev = [], None
    for tag, name, folder, data in POINTS + FIXED:
        if tag == FIXED[0][0]:
            prev = None                                  # gains are only computed along the converged curve
        bs, ep = best_step(folder)
        r = {"tag": tag, "name": name, "questions": stats.get(data), "val_loss": final_eval_loss(folder),
             "best_step": bs, "epochs_run": ep, "converged": tag.startswith("conv_")}
        nq = EVAL / f"nextq_test__ask__{tag}.json"
        if nq.exists():
            q = json.loads(nq.read_text(encoding="utf-8"))
            r.update({"hit1": q["ask_hit@1"], "hit1_ci": wilson(q["ask_hit@1"] / 100, q["n"]),
                      "hit5": q["ask_hit@5"], "nextq_n": q["n"], "kb_hit1": q.get("kb_hit@1")})
        res = EVAL / f"results_local_200__{tag}.json"
        if res.exists():
            arms = json.loads(res.read_text(encoding="utf-8"))["arms"]
            for arm in ("ask", "ask_kb"):
                if arm in arms:
                    a = arms[arm]
                    r[arm] = {k: a.get(k) for k in ("recall@5", "recall@5_ci", "recall@10", "recall@10_ci", "pos_recall@5", "wasted")}
        cur = {arm: traj(tag, arm) for arm in ("ask", "ask_kb")}
        if prev:
            r["gain_vs_previous"] = {f"{arm}@{k}": paired_gain(eps, prev[arm], cur[arm], k)
                                     for arm in ("ask", "ask_kb") for k in (5, 10) if prev[arm] and cur[arm]}
        prev = cur
        rows.append(r)
    out = {"points": rows, "meddg_samples": stats.get("meddg_samples"),
           "meddg_consultations": stats.get("meddg_consultations_with_samples")}
    (EVAL / "scaling_eval.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("| 训练数据 | 医生提问条数 | 验证损失 | 下一问 hit@1 | hit@5 | 模型单独 recall@5 | recall@10 | 网站做法 recall@5 | recall@10 |")
    print("|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        a, b = r.get("ask", {}), r.get("ask_kb", {})
        print(f"| {r['name']} | {r['questions']} | {r['val_loss']} | {r.get('hit1')} {r.get('hit1_ci')} | {r.get('hit5')} | "
              f"{a.get('recall@5')} | {a.get('recall@10')} | {b.get('recall@5')} | {b.get('recall@10')} |")
    for r in rows:
        if r.get("gain_vs_previous"):
            print(r["tag"], r["gain_vs_previous"])


if __name__ == "__main__":
    main()
