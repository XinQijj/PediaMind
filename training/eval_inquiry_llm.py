"""Model arms of the inquiry evaluation: the same simulated parents as eval_inquiry.py, but a language model
decides what to ask.

    python training/eval_inquiry_llm.py kimi  --arms free,kb  --n 40 [--k 5] [--effort low]
    python training/eval_inquiry_llm.py local --arms base_free,base_kb,ask,ask_kb --n 200 [--k 10]

Arms (each turn the model sees the parent's own words and everything learned so far):
  free     the model chooses freely from the 124 askable standard symptom names (no knowledge base)
  kb       knowledge-base harness: the 8 best candidates of the similar-consultations policy are put into
           the prompt with their evidence ("x % of the most similar real consultations discussed it");
           the model must pick one; an answer outside the list falls back to candidate 1 (the guard)
  ask      the question model (Qwen3-4B + LoRA trained on 2,488 IMCS-21 doctor questions,
           training/qlora_inquiry.yaml); the first of its 5 beam-search symptoms not yet asked
  ask_kb   question model + harness, exactly as on the website: 5 KB candidates with danger signs first (a
           danger sign is asked without consulting the model), else its first beam symptom among them, else candidate 1
  web      (kimi) Kimi in the website's harness: the same 5 candidates and danger-first rule as ask_kb, Kimi picks
           among them with the kb prompt (shares shown); an answer outside the list falls back to candidate 1
base_* = the same arms with Qwen3-4B without any adapter. An invalid or repeated answer is a wasted question.

Episodes: the first --n consultations of the fixed 200-consultation test subset (data/derived/imcs21_sft/
test_subset200.txt, seed 2026, the subset used for Kimi before). Output: results_<backend>_<n>.json and
per-episode trajectories in data/derived/inquiry_eval/.

Data-scaling check (training/prepare_scaling.py): --ask-adapter <folder> --tag <name> evaluates another question
model the same way; results go to results_local_<n>__<tag>.json, nextq_test__ask__<tag>.json, traj_..__<tag>.jsonl.

GPU safety (local): memory capped (--mem-gb 5), batches halve on out-of-memory, and a watchdog thread ends
the process if the whole card goes above 7,200 MiB (an 8 GB OOM has crashed this laptop before).
"""
import argparse
import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "training"))
from app.knowledge import inquiry  # noqa: E402
from app.knowledge.inquiry import ASK_INSTRUCTION, ASKABLE, PARAMS, canon, parse_ask, state_text  # noqa: E402
from eval_inquiry import EVAL, KB, episodes, metrics, simulate  # noqa: E402

SUBSET = ROOT / "data" / "derived" / "imcs21_sft" / "test_subset200.txt"
ASK_ADAPTER = ROOT.parent / "tools" / "models" / "pediamind-ask-lora"
SR_ADAPTER = ROOT.parent / "tools" / "models" / "pediamind-imcs21-lora"
ASKABLE_LIST = "、".join(sorted(ASKABLE))
N_CAND = 8
ASK_STOP = ["\n"]       # stop each beam after the symptom line, so the 5 beams are 5 different symptoms


def subset_episodes(n):
    order = SUBSET.read_text().split()
    eps = {e["id"]: e for e in episodes("test")}
    return [eps[i] for i in order if i in eps][:n]


def prompt_free(st):
    return (ASK_INSTRUCTION + "\n标准症状名只能从下表中选：" + ASKABLE_LIST + "\n不要再问已经了解的症状。\n\n"
            + state_text(st["ep"]["self_report"], st["known"]))


def prompt_kb(st, cands):
    lines = [f"{i + 1}. {s}（相似问诊中 {share:.0%} 谈到）" for i, (s, share) in enumerate(cands)]
    return (ASK_INSTRUCTION + "\n\n" + state_text(st["ep"]["self_report"], st["known"]) +
            "\n候选症状（来自 IMCS-21 训练集里与这个孩子情况最相似的真实儿科问诊；百分比是这些问诊中谈到该症状的比例）：\n"
            + "\n".join(lines) + "\n要求：只能从候选中选一个。结合家长自述，选最可能问出新情况、对了解病情最有帮助的那个。")


def pick_free(text, st):
    sym, _ = parse_ask(text)
    if sym in ASKABLE:
        return sym
    line = text.split("\n")[0]
    hits = [s for s in ASKABLE if s in line and s not in st["known"]]
    return max(hits, key=len) if hits else None


class Counter:
    def __init__(self):
        self.lock = threading.Lock()
        self.c = {}

    def add(self, k, v=1):
        with self.lock:
            self.c[k] = self.c.get(k, 0) + v


# ------------------------------------------------------------------ Kimi
def kimi_backend(effort, workers, stats):
    import requests
    from app.config import settings

    def call(prompt):
        payload = {"model": settings.llm_model, "max_tokens": 3000,
                   "messages": [{"role": "user", "content": prompt}]}
        if effort:
            payload["reasoning_effort"] = effort
        err = None
        for attempt in range(5):
            try:
                r = requests.post(settings.llm_base_url.rstrip("/") + "/chat/completions", json=payload, timeout=180,
                                  headers={"Authorization": f"Bearer {settings.llm_api_key}"})
                if r.status_code == 429 or r.status_code >= 500:
                    err = f"HTTP {r.status_code}"
                    time.sleep(5 * (attempt + 1))
                    continue
                r.raise_for_status()
                d = r.json()
                u = d.get("usage", {})
                stats.add("calls")
                stats.add("prompt_tokens", u.get("prompt_tokens", 0))
                stats.add("completion_tokens", u.get("completion_tokens", 0))
                return d["choices"][0]["message"]["content"] or ""
            except requests.RequestException as e:
                err = e
                time.sleep(5 * (attempt + 1))
        stats.add("failed_calls")
        return f"(API failed: {err})"

    def run_batch(prompts):
        with ThreadPoolExecutor(workers) as ex:
            return list(ex.map(call, prompts))
    return run_batch


# ------------------------------------------------------------------ local transformers
class Local:
    """4-bit Qwen3-4B with both LoRA adapters: "ask" (question model) and "imcs21" (record model)."""

    def __init__(self, mem_gb, ask_adapter=ASK_ADAPTER):
        import torch
        from peft import PeftModel
        from infer_local import DEFAULT_BASE, cap_memory, load
        self.torch = torch
        cap_memory(mem_gb)
        self.tok, base = load(str(DEFAULT_BASE), None)
        self.model = PeftModel.from_pretrained(base, str(ask_adapter), adapter_name="ask")
        self.model.load_adapter(str(SR_ADAPTER), adapter_name="imcs21")
        self.model.eval()

    def _gen(self, prompts, max_new, beams, adapter, stop):
        torch = self.torch
        msgs = [self.tok.apply_chat_template([{"role": "user", "content": p}], tokenize=False, add_generation_prompt=True)
                for p in prompts]
        enc = self.tok(msgs, return_tensors="pt", padding=True, add_special_tokens=False).to(self.model.device)
        kw = dict(max_new_tokens=max_new, do_sample=False, temperature=None, top_p=None, top_k=None,
                  pad_token_id=self.tok.pad_token_id)
        if beams > 1:
            kw.update(num_beams=beams, num_return_sequences=beams, early_stopping=True)
        if stop:
            kw.update(stop_strings=stop, tokenizer=self.tok)
        with torch.inference_mode():
            if adapter is None:
                with self.model.disable_adapter():
                    out = self.model.generate(**enc, **kw)
            else:
                self.model.set_adapter(adapter)
                out = self.model.generate(**enc, **kw)
        texts = self.tok.batch_decode(out[:, enc["input_ids"].shape[1]:], skip_special_tokens=True)
        if beams > 1:
            texts = [texts[i * beams:(i + 1) * beams] for i in range(len(prompts))]
        return texts

    def gen(self, prompts, max_new, beams=1, adapter=None, batch=8, stop=None):
        out = []
        for i in range(0, len(prompts), batch):
            out += self._safe(prompts[i:i + batch], max_new, beams, adapter, stop)
            self.torch.cuda.empty_cache()
        return out

    def _safe(self, prompts, max_new, beams, adapter, stop):
        oom = False
        try:
            return self._gen(prompts, max_new, beams, adapter, stop)
        except self.torch.OutOfMemoryError:
            oom = True              # retry only after leaving the except block, so the failed attempt's
        if oom:                     # tensors (held by the traceback) are freed first
            import gc
            gc.collect()
            self.torch.cuda.empty_cache()
            if len(prompts) == 1:
                raise RuntimeError("out of GPU memory even for a single prompt")
            h = len(prompts) // 2
            print(f"  out of memory at batch {len(prompts)}, splitting", flush=True)
            return (self._safe(prompts[:h], max_new, beams, adapter, stop) +
                    self._safe(prompts[h:], max_new, beams, adapter, stop))


def watchdog(limit_mib=7200):
    def loop():
        while True:
            try:
                used = int(subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                                          capture_output=True, text=True, timeout=10).stdout.split()[0])
                if used > limit_mib:
                    print(f"WATCHDOG: GPU memory {used} MiB > {limit_mib}, stopping", flush=True)
                    os._exit(3)
            except Exception:
                pass
            time.sleep(2)
    threading.Thread(target=loop, daemon=True).start()


# ------------------------------------------------------------------ arms
def make_arm(arm, backend, kbv, stats):
    """Return choose_batch(states) for the simulator."""
    def cands(st):
        return kbv.rank(st["known"], [s for s in st["asked"] if s], N_CAND, PARAMS)

    def choose(states):
        if arm in ("free", "base_free"):
            texts = backend("free", [prompt_free(st) for st in states])
            picks = [pick_free(t, st) for t, st in zip(texts, states)]
        elif arm in ("kb", "base_kb"):
            cs = [cands(st) for st in states]
            texts = backend("kb", [prompt_kb(st, c) for st, c in zip(states, cs)])
            picks = []
            for t, c in zip(texts, cs):
                sym, _ = parse_ask(t)
                names = [s for s, _ in c]
                if sym in names:
                    picks.append(sym)
                else:
                    stats.add(f"{arm}_guard_fallback")
                    picks.append(names[0] if names else None)
        elif arm in ("ask", "ask_kb"):
            beams = backend("ask", [ASK_INSTRUCTION + "\n" + state_text(st["ep"]["self_report"], st["known"])
                                    for st in states])
            picks = []
            for bl, st in zip(beams, states):
                syms = [parse_ask(b)[0] for b in bl]
                syms = [s for s in syms if s in ASKABLE and s not in st["known"] and s not in st["asked"]]
                if arm == "ask":
                    picks.append(syms[0] if syms else None)
                else:                         # exactly the website's harness (consult._choose_followup)
                    names = [c[0] for c in inquiry.candidates(st["known"], asked=[s for s in st["asked"] if s], k=5)]
                    if names and names[0] in inquiry.DANGER:
                        stats.add("ask_kb_danger_first")
                        picks.append(names[0])
                        continue
                    inter = [s for s in syms if s in names]
                    if not inter:
                        stats.add("ask_kb_guard_fallback")
                    picks.append(inter[0] if inter else (names[0] if names else None))
        elif arm == "web":                    # ask_kb's harness with Kimi as the picker
            cs = [inquiry.candidates(st["known"], asked=[s for s in st["asked"] if s], k=5) for st in states]
            picks, todo = [None] * len(states), []
            for i, c in enumerate(cs):
                if c and c[0][0] in inquiry.DANGER:
                    stats.add("web_danger_first")
                    picks[i] = c[0][0]
                elif c:
                    todo.append(i)
            texts = backend("kb", [prompt_kb(states[i], [(s, sh) for s, sh, _ in cs[i]]) for i in todo]) if todo else []
            for i, t in zip(todo, texts):
                names = [s for s, _, _ in cs[i]]
                sym, _ = parse_ask(t)
                if sym not in names:
                    stats.add("web_guard_fallback")
                picks[i] = sym if sym in names else names[0]
        else:
            raise ValueError(arm)
        for t in picks:
            stats.add(f"{arm}_questions")
            if t is None:
                stats.add(f"{arm}_invalid")
        return picks
    return choose


def eval_nextq(loc, tag=""):
    """Offline: before each real doctor question in the test split, is the doctor's new symptom the question
    model's first beam (hit@1) or among its 5 beams (hit@5)? Compared with the knowledge base on the same states."""
    rows = [json.loads(l) for l in (EVAL / "nextq_test.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    beams = loc.gen([ASK_INSTRUCTION + "\n" + state_text(r["self_report"], r["known"]) for r in rows], 16, beams=5,
                    adapter="ask", batch=4, stop=ASK_STOP)
    h1 = h5 = 0
    for r, bl in zip(rows, beams):
        syms = [s for s in (parse_ask(b)[0] for b in bl) if s]
        h1 += bool(syms[:1] and syms[0] in r["gold"])
        h5 += any(s in r["gold"] for s in syms[:5])
    out = {"n": len(rows), "ask_hit@1": round(100 * h1 / len(rows), 1), "ask_hit@5": round(100 * h5 / len(rows), 1)}
    out.update(json.loads((EVAL / "nextq_test__kb.json").read_text(encoding="utf-8")))
    (EVAL / f"nextq_test__ask{'__' + tag if tag else ''}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("next question:", out, flush=True)


def eval_extract(loc, kbv):
    """'Understand first, then ask': read the parent's opening words with (a) the app's rule extractor,
    (b) the record model (stopped after its symptom part), (c) both as the website does; compare with the
    annotated explicit symptoms; then run the KB policy starting from each reading and count re-asked symptoms."""
    import re
    from app.agents.extract import extract as rule_extract
    from app.knowledge.imcs_task import INSTRUCTION, WORD2LABEL, format_dialogue
    from eval_inquiry import arm_knn, final_metrics
    eps = episodes("test")
    outs = loc.gen([INSTRUCTION + "\n" + format_dialogue(e["self_report"], []) for e in eps], 200, adapter="imcs21",
                   batch=8, stop=['"病历"'])
    readings = {"none": {}, "rules": {}, "model": {}, "rules+model": {}, "gold": {}}
    for e, out in zip(eps, outs):
        m = re.search(r'"症状"\s*:\s*(\{[^{}]*\})', out)
        try:
            raw = json.loads(m.group(1)) if m else {}
        except json.JSONDecodeError:
            raw = {}
        model = {canon(k): WORD2LABEL[str(v).strip()] for k, v in raw.items() if str(v).strip() in WORD2LABEL}
        rules = inquiry.known_from_features(rule_extract(e["self_report"])["features"])
        both = dict(rules)
        for s, l in model.items():
            both.setdefault(s, l)
        readings["none"][e["id"]] = {}
        readings["rules"][e["id"]] = rules
        readings["model"][e["id"]] = model
        readings["rules+model"][e["id"]] = both
        readings["gold"][e["id"]] = dict(e["explicit"])
    res = {}
    for name, rd in readings.items():
        tp = fp = fn = 0
        for e in eps:
            got, gold = set(rd[e["id"]]), set(e["explicit"])
            tp, fp, fn = tp + len(got & gold), fp + len(got - gold), fn + len(gold - got)
        asked = simulate(eps, arm_knn(kbv, PARAMS), k=5, init_known=rd)
        fm = final_metrics(eps, asked)
        res[name] = {"precision": round(100 * tp / max(1, tp + fp), 1), "recall": round(100 * tp / max(1, tp + fn), 1),
                     "recall@5_of_hidden": fm["recall"], "pos_recall@5": fm["pos_recall"],
                     "re_asked_stated_symptoms": fm["repeats"]}
        print(f"reading {name:12s} {res[name]}", flush=True)
    (EVAL / "extract_test.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("backend", choices=["kimi", "local"])
    ap.add_argument("--arms", required=True)
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--k", type=int, default=10)
    ap.add_argument("--effort", default="low", help="Kimi reasoning_effort (low keeps the cost down)")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--mem-gb", type=float, default=5.0)
    ap.add_argument("--ask-adapter", default=str(ASK_ADAPTER))
    ap.add_argument("--tag", default="")
    a = ap.parse_args()
    sfx = f"__{a.tag}" if a.tag else ""
    arms = a.arms.split(",")
    eps = subset_episodes(a.n)
    kbv = KB(inquiry.kb()["cases"])
    stats = Counter()

    if a.backend == "kimi":
        run = kimi_backend(a.effort, a.workers, stats)
        backend = lambda kind, prompts: run(prompts)  # noqa: E731
    else:
        watchdog()
        loc = Local(a.mem_gb, a.ask_adapter)

        def backend(kind, prompts):
            if kind == "ask":
                return loc.gen(prompts, 16, beams=5, adapter="ask", batch=4, stop=ASK_STOP)
            return loc.gen(prompts, 48, beams=1, adapter=None, batch=8)

        if "nextq" in arms:
            arms.remove("nextq")
            eval_nextq(loc, a.tag)
        if "extract" in arms:
            arms.remove("extract")
            eval_extract(loc, kbv)

    out_path = EVAL / f"results_{a.backend}_{a.n}{sfx}.json"
    res = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else {"arms": {}}
    res.update({"backend": a.backend, "n": len(eps), "k": a.k, "ids": [e["id"] for e in eps]})
    for arm in arms:
        t0 = time.time()
        asked = simulate(eps, make_arm(arm, backend, kbv, stats), k=a.k,
                         log=EVAL / f"traj_{a.backend}_{a.n}__{arm}{sfx}.jsonl")
        m = metrics(eps, asked)
        m["seconds"] = round(time.time() - t0)
        m["counters"] = {k: v for k, v in stats.c.items() if k.startswith(arm + "_")}
        res["arms"][arm] = m
        ks = [k for k in (3, 5, 10) if k <= a.k]
        print(f"{arm:10s} " + "  ".join(f"recall@{k} {m[f'recall@{k}']:5.1f}" for k in ks) +
              f"  pos@{min(5, a.k)} {m[f'pos_recall@{min(5, a.k)}']:5.1f}  wasted {m['wasted']}  {m['seconds']}s "
              f"{m['counters']}", flush=True)
        out_path.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    if a.backend == "kimi":                   # usage of every run kept; "usage" = all Kimi runs together
        runs = res.setdefault("usage_by_run", {"free,kb": res["usage"]} if "usage" in res else {})
        runs[",".join(arms)] = {k: v for k, v in stats.c.items() if "tokens" in k or "calls" in k}
        res["usage"] = {k: sum(r.get(k, 0) for r in runs.values()) for k in {k for r in runs.values() for k in r}}
        out_path.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print("usage", runs[",".join(arms)], "all runs", res["usage"])


if __name__ == "__main__":
    main()
