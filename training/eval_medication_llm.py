"""Evaluate language models as the prescribing model, the same way as training/train_medication.py.

    python training/eval_medication_llm.py local --adapter <folder> --tag <name>     (Qwen3-4B + LoRA, GPU)
    python training/eval_medication_llm.py kimi --n 200                               (cloud LLM, no GPU)
    python training/eval_medication_llm.py compare                                    (table on the same cases)

Both see what the prescribing model sees (the parent's words + what the inquiry found out, in the four information
settings of train_medication.py) and the same instruction (prepare_med_sft.MED_INSTRUCTION: pick from the 19 drug
classes, most important first, or 无). Output parsed to classes; scored against the doctor's classes with
train_medication.score (per-consultation F1, first suggestion right, precision / recall, antibiotics).
The local model runs on all 811 test consultations; Kimi on the fixed 200-consultation subset
(data/derived/imcs21_sft/test_subset200.txt), setting "after 5 follow-ups" only (cost). 'compare' puts the logistic
regression, every Qwen model and Kimi side by side on those 200 cases, with a paired bootstrap against Kimi.
Two ways to turn the Qwen model's answers into a list (both reported):
  greedy    the single most likely answer (tends to say 无 or one class when unsure)
  sampled   8 sampled answers per case; a class's probability = the share of answers naming it; classes at or
            above a threshold are listed (most likely first, at most 4), the threshold chosen on the DEV split
            (micro-F1 after 5 follow-ups), exactly as the logistic regression's threshold was chosen.
Output: data/derived/inquiry_eval/med_llm_eval__<tag>.json (+ per-case predictions), med_compare.json
"""
import argparse
import json
import random
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "training"))
from app.knowledge.inquiry import state_text  # noqa: E402
from app.knowledge.medication_classes import NAMES  # noqa: E402
from eval_inquiry import EVAL, episodes  # noqa: E402
from prepare_inquiry import load  # noqa: E402
from prepare_med_sft import MED_INSTRUCTION  # noqa: E402
from train_medication import labels, score, settings  # noqa: E402

SUBSET = ROOT / "data" / "derived" / "imcs21_sft" / "test_subset200.txt"
MAIN = "知识库每答一题重算，问 5 个后"


def parse(text: str) -> list:
    t = str(text or "").split("药类：")[-1].split("\n")[0]
    out = []
    for part in re.split(r"[、，,；;/\s]+", t):
        part = part.strip("。.")
        if part in NAMES and part not in out:
            out.append(part)
    return out


def prompt(e, known):
    return MED_INSTRUCTION + "\n" + state_text(e["self_report"], known)


def gold_all():
    raw = load("test")
    return {k: labels(v) for k, v in raw.items()}


SAMPLES = 8
THRESHOLDS = [0.125, 0.25, 0.375, 0.5, 0.625]


def sample_probs(loc, prompts, n=SAMPLES, batch=4):
    """{class: share of n sampled answers naming it} for every prompt (temperature 1)."""
    torch, tok, model = loc.torch, loc.tok, loc.model
    model.set_adapter("ask")
    out = []

    def run(ps):
        msgs = [tok.apply_chat_template([{"role": "user", "content": q}], tokenize=False, add_generation_prompt=True)
                for q in ps]
        enc = tok(msgs, return_tensors="pt", padding=True, add_special_tokens=False).to(model.device)
        with torch.inference_mode():
            gen = model.generate(**enc, max_new_tokens=40, do_sample=True, temperature=1.0, top_p=1.0, top_k=0,
                                 num_return_sequences=n, pad_token_id=tok.pad_token_id)
        texts = tok.batch_decode(gen[:, enc["input_ids"].shape[1]:], skip_special_tokens=True)
        res = []
        for i in range(len(ps)):
            cnt = {}
            for x in texts[i * n:(i + 1) * n]:
                for c in parse(x):
                    cnt[c] = cnt.get(c, 0) + 1
            res.append({c: v / n for c, v in cnt.items()})
        return res

    def safe(ps):
        oom = False
        try:
            return run(ps)
        except torch.OutOfMemoryError:
            oom = True
        if oom:
            import gc
            gc.collect()
            torch.cuda.empty_cache()
            if len(ps) == 1:
                raise RuntimeError("out of GPU memory even for a single prompt")
            h = len(ps) // 2
            return safe(ps[:h]) + safe(ps[h:])

    for i in range(0, len(prompts), batch):
        out += safe(prompts[i:i + batch])
        torch.cuda.empty_cache()
    return out


def pick_sampled(pr: dict, thr: float, kmax=4) -> list:
    return [c for c, v in sorted(pr.items(), key=lambda kv: -kv[1]) if v >= thr][:kmax]


def run_sampled(loc, a, res):
    """Threshold on dev (micro-F1 after 5 follow-ups), then the test: after 5 follow-ups and opening words only."""
    import random as _r
    from train_medication import labels as _labels
    dev_raw = load("dev")
    dev_gold = {k: _labels(v) for k, v in dev_raw.items()}
    dev = episodes("dev")[:a.limit or None]
    fdev = settings("dev")[MAIN]
    t0 = time.time()
    pd = sample_probs(loc, [prompt(e, fdev(e)) for e in dev])
    best = max(THRESHOLDS, key=lambda th: score([(pick_sampled(p, th), dev_gold[e["id"]]) for e, p in zip(dev, pd)])["f1"])
    res["sampled"] = {"samples": SAMPLES, "threshold": best, "dev_seconds": round(time.time() - t0), "settings": {}}
    eps, gold = episodes("test")[:a.limit or None], gold_all()
    preds, probs = {}, {}
    for name in (MAIN, "只听家长开头的话"):
        fn = settings("test")[name]
        t0 = time.time()
        pt = sample_probs(loc, [prompt(e, fn(e)) for e in eps])
        probs[name] = {e["id"]: p for e, p in zip(eps, pt)}
        preds[name] = {e["id"]: pick_sampled(p, best) for e, p in zip(eps, pt)}
        res["sampled"]["settings"][name] = score([(preds[name][e["id"]], gold[e["id"]]) for e in eps])
        res["sampled"]["settings"][name]["seconds"] = round(time.time() - t0)
        print(a.tag, "sampled", name, res["sampled"]["settings"][name], flush=True)
    res["sampled"]["antibiotics"] = round(100 * sum("抗生素" in preds[MAIN][e["id"]] for e in eps) / len(eps), 1)
    (EVAL / f"med_llm_preds__{a.tag}__sampled.json").write_text(json.dumps({**preds, "probs": probs}, ensure_ascii=False),
                                                               encoding="utf-8")


def run_local(a):
    from eval_inquiry_llm import Local, watchdog
    watchdog()
    loc = Local(a.mem_gb, a.adapter)
    eps, gold = episodes("test")[:a.limit or None], gold_all()
    res, preds = {"tag": a.tag, "adapter": a.adapter, "settings": {}}, {}
    for name, fn in settings("test").items():
        t0 = time.time()
        states = [fn(e) for e in eps]
        outs = loc.gen([prompt(e, st) for e, st in zip(eps, states)], 40, beams=1, adapter="ask", batch=8)
        p = [parse(o[0] if isinstance(o, list) else o) for o in outs]
        preds[name] = {e["id"]: x for e, x in zip(eps, p)}
        res["settings"][name] = score([(x, gold[e["id"]]) for e, x in zip(eps, p)])
        res["settings"][name]["seconds"] = round(time.time() - t0)
        print(a.tag, name, res["settings"][name], flush=True)
    m = preds[MAIN]
    res["antibiotics"] = round(100 * sum("抗生素" in m[e["id"]] for e in eps) / len(eps), 1)
    (EVAL / f"med_llm_eval__{a.tag}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (EVAL / f"med_llm_preds__{a.tag}.json").write_text(json.dumps(preds, ensure_ascii=False), encoding="utf-8")
    try:                                              # the greedy results above are kept whatever happens here
        run_sampled(loc, a, res)
    except Exception as ex:
        res["sampled_error"] = f"{type(ex).__name__}: {ex}"
        print("sampled evaluation failed:", res["sampled_error"], flush=True)
    (EVAL / f"med_llm_eval__{a.tag}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")


def run_kimi(a):
    from app import llm
    ids = [l.strip() for l in SUBSET.read_text().splitlines() if l.strip()][:a.limit or a.n]
    byid = {e["id"]: e for e in episodes("test")}
    eps, gold = [byid[i] for i in ids if i in byid], gold_all()
    fn = settings("test")[MAIN]

    def one(e):
        for k in range(4):
            try:
                return llm.chat([{"role": "user", "content": prompt(e, fn(e))}], max_tokens=3000, timeout=90)
            except Exception as ex:
                if k == 3:
                    return f"ERROR {type(ex).__name__}"
                time.sleep(4 * (k + 1))

    old = {}
    if a.retry_errors and (EVAL / "med_llm_preds__kimi.json").exists():
        old = json.loads((EVAL / "med_llm_preds__kimi.json").read_text(encoding="utf-8")).get("raw", {})
    todo = [e for e in eps if not old.get(e["id"]) or old[e["id"]].startswith("ERROR")]
    with ThreadPoolExecutor(a.workers) as ex:
        new = dict(zip([e["id"] for e in todo], ex.map(one, todo)))
    outs = [new.get(e["id"], old.get(e["id"], "")) for e in eps]
    p = {e["id"]: parse(o) for e, o in zip(eps, outs)}
    res = {"tag": "kimi", "n": len(eps), "errors": sum(o.startswith("ERROR") for o in outs),
           "settings": {MAIN: score([(p[e["id"]], gold[e["id"]]) for e in eps])},
           "antibiotics": round(100 * sum("抗生素" in p[e["id"]] for e in eps) / len(eps), 1)}
    print(res, flush=True)
    (EVAL / "med_llm_eval__kimi.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (EVAL / "med_llm_preds__kimi.json").write_text(json.dumps({MAIN: p, "raw": dict(zip([e["id"] for e in eps], outs))},
                                                               ensure_ascii=False), encoding="utf-8")


def sample_f1(p, g):
    return 2 * len(set(p) & set(g)) / (len(p) + len(g)) if g else None


def run_compare(a):
    """Logistic regression (website rule and model alone), each Qwen model and Kimi on Kimi's 200 cases."""
    sys.path.insert(0, str(ROOT))
    from app.knowledge import medication as M
    from train_medication import feats
    kimi = json.loads((EVAL / "med_llm_preds__kimi.json").read_text(encoding="utf-8"))[MAIN]
    byid = {e["id"]: e for e in episodes("test")}
    ids = [i for i in kimi if i in byid]
    gold = gold_all()
    fn = settings("test")[MAIN]
    arms = {"Kimi（大模型 API）": kimi}
    lr_web, lr_model = {}, {}
    for i in ids:
        e = byid[i]
        pr = M.predict(fn(e), e["self_report"])
        lr_web[i] = M.suggest(pr)
        lr_model[i] = [c for c, v in sorted(pr.items(), key=lambda kv: -kv[1]) if v >= M.model()["meta"]["threshold"]][:4]
    arms["逻辑回归（网站上的模型，网站规则）"] = lr_web
    arms["逻辑回归（网站上的模型，模型单独）"] = lr_model
    sizes = ("imcs25", "imcs50", "imcs100", "imcs100_meddg")       # the data-scaling points, smallest first
    for size in sizes:                                             # training/scale_medication_lr.py
        f = EVAL / f"med_lr_preds__{size}.json"
        if f.exists():
            lr = json.loads(f.read_text(encoding="utf-8"))
            arms[f"逻辑回归（{size}，网站规则）"] = lr["website"]
            arms[f"逻辑回归（{size}，模型单独）"] = lr["model"]
    for size in sizes:                                             # Qwen3-4B prescribing models (run_med_scaling.cmd)
        for suffix, how in (("", "贪心"), ("__sampled", "采样 + 阈值")):
            f = EVAL / f"med_llm_preds__med_conv_{size}{suffix}.json"
            if f.exists():
                pq = json.loads(f.read_text(encoding="utf-8"))
                arms[f"Qwen3-4B 微调（{size}，{how}）"] = pq[MAIN]
                if suffix:                                         # same website rule as the logistic regression:
                    from train_medication import RX, RX_MIN        # prescription classes need >= RX_MIN of the samples
                    ev = json.loads((EVAL / f"med_llm_eval__med_conv_{size}.json").read_text(encoding="utf-8"))
                    thr = ev["sampled"]["threshold"]
                    arms[f"Qwen3-4B 微调（{size}，采样 + 网站规则）"] = {
                        i: [c for c in pick_sampled(p, thr) if c not in RX or p[c] >= RX_MIN]
                        for i, p in pq["probs"][MAIN].items()}
    out = {"n": len(ids), "setting": MAIN, "arms": {},
           "doctors_antibiotics": round(100 * sum("抗生素" in gold[i] for i in ids) / len(ids), 1)}
    print("doctors gave antibiotics in", out["doctors_antibiotics"], "% of these consultations")
    base = [sample_f1(kimi[i], gold[i]) for i in ids if gold[i]]
    for name, p in arms.items():
        s = score([(p.get(i, []), gold[i]) for i in ids])
        f1 = [sample_f1(p.get(i, []), gold[i]) for i in ids if gold[i]]
        d = [x - y for x, y in zip(f1, base)]
        rng = random.Random(2026)
        m = sorted(sum(rng.choice(d) for _ in d) / len(d) for _ in range(2000))
        s["vs_kimi"] = {"gain": round(100 * sum(d) / len(d), 1), "ci": [round(100 * m[50], 1), round(100 * m[1949], 1)]}
        s["antibiotics"] = round(100 * sum("抗生素" in p.get(i, []) for i in ids) / len(ids), 1)
        out["arms"][name] = s
        print(f"{name:30s} F1 {s['sample_f1']:5.1f}  first {s['first_right']:5.1f}  P/R {s['precision']}/{s['recall']}  "
              f"abx {s['antibiotics']:4.1f}%  vs Kimi {s['vs_kimi']}")
    (EVAL / "med_compare.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("backend", choices=["local", "kimi", "compare", "sampled"])
    ap.add_argument("--adapter")
    ap.add_argument("--tag", default="")
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--mem-gb", type=float, default=5.0)
    ap.add_argument("--retry-errors", action="store_true", help="kimi: ask again only where the last run failed")
    ap.add_argument("--limit", type=int, default=0, help="only the first N test consultations (a quick check)")
    a = ap.parse_args()
    {"local": run_local, "kimi": run_kimi, "compare": run_compare, "sampled": run_sampled_only}[a.backend](a)


def run_sampled_only(a):
    """Add the sampled evaluation to a model already evaluated greedily."""
    from eval_inquiry_llm import Local, watchdog
    watchdog()
    loc = Local(a.mem_gb, a.adapter)
    f = EVAL / f"med_llm_eval__{a.tag}.json"
    res = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {"tag": a.tag}
    run_sampled(loc, a, res)
    f.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
