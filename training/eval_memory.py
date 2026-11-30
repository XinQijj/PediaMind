"""With vs without child memory (app/agents/memory.py), on simulated return visits.

    python training/eval_memory.py kb    [--n 200]   # knowledge-base questioner (the website's fallback), CPU
    python training/eval_memory.py local [--n 200]   # + the question model with harness (the website's way), GPU

There is no public paediatric data with two consultations of the same illness (IMCS-21 and MedDG are single
consultations), so a return visit is simulated from the same 200 IMCS-21 test consultations and simulated parents
as the question-model test (eval_inquiry.py: the parent answers from what the real consultation established).

  visit 1   the parent's opening words, read the way the website reads them (rules; with "local" also the record
            model), then the questioner asks 5 questions. Memory = what visit 1 learned (reading errors included)
            + the parent's words.
  visit 2   the next day, same illness. The parent opens with the main complaint only ("复诊：孩子还是咳嗽").
            The truth is everything the real doctor established (stated + uncovered symptoms).
  worlds    same     nothing has changed since visit 1
            better   each symptom the child had at visit 1 (except the main complaint) has gone away with
                     probability 30 % (seeded)
Arms (visit 2, k questions in total):
  none_retell   no memory, the parent tells the whole story again (their first words, read again, without what has
                gone away); the fair baseline: what happens today
  none_short    no memory, the parent only says the main complaint
  memory        the website's policy (memory.carry): starts from memory; the remembered symptoms the child had are
                re-checked in ONE question (counted as one of the k); then the questioner asks
  memory_trust  starts from memory and trusts it (no re-check)
  perfect       memory without reading errors (the same visit-1 symptoms with their true status + every stated
                symptom), website policy: the upper bound of what memory can give (world "same" only)
Measured after k = 3 / 5 (and up to 10 for none_retell):
  picture      share of the true symptoms (except the main complaint) known with the right status
  pos_picture  same, only symptoms the child has
  wrong        known symptoms with a wrong status (mean per consultation)
  repeats      questions about symptoms visit 1 had already answered (wasted for the parent)
  dx_top1      the website's diagnosis classifier (inquiry.classify) on what is known + the parent's words
  med_f1       the website's prescribing model (medication.predict + suggest): sample F1 against the doctor's drugs
  questions_to_match   questions none_retell needs to reach the memory arm's picture after 5
Paired bootstrap (2,000 resamples of consultations) of memory - none_retell / none_short / memory_trust.
Output: data/derived/inquiry_eval/memory_eval__<questioner>.json, memory_cases__<questioner>.jsonl
"""
import argparse
import json
import random
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "training"))
from app.agents import memory  # noqa: E402
from app.agents.extract import extract as rule_extract  # noqa: E402
from app.knowledge import inquiry, medication  # noqa: E402
from app.knowledge.inquiry import canon  # noqa: E402
from eval_inquiry import EVAL, KB  # noqa: E402
from eval_inquiry_llm import subset_episodes  # noqa: E402
from prepare_inquiry import load  # noqa: E402
from train_medication import labels  # noqa: E402

K1, KS, KMAX = 5, (3, 5), 10
ARMS = ("none_short", "none_retell", "memory", "memory_trust", "perfect")
P_GONE = 0.30


# ---------------------------------------------------------------- questioners
def kb_choose(states):
    """The website's knowledge-base policy (danger signs first), as eval_inquiry.py's website arm."""
    return [(inquiry.candidates(st["known"], asked=list(st["asked"]), k=1) or [(None,)])[0][0] for st in states]


def local_choose(a):
    from eval_inquiry_llm import ASK_STOP, Counter, Local, make_arm, watchdog
    watchdog()
    loc = Local(a.mem_gb)

    def backend(kind, prompts):
        return loc.gen(prompts, 16, beams=5, adapter="ask", batch=4, stop=ASK_STOP)
    stats = Counter()
    arm = make_arm("ask_kb", backend, KB(inquiry.kb()["cases"]), stats)

    def choose(states):                      # make_arm expects asked lists that may contain None
        return arm([{**st, "asked": list(st["asked"])} for st in states])
    return loc, choose, stats


# ---------------------------------------------------------------- reading the parent's opening words
def read_rules(text):
    return inquiry.known_from_features(rule_extract(text)["features"])


def read_with_model(loc, eps):
    """The website's reading: rules + the record model's symptom part (rules win), as eval_inquiry_llm.eval_extract."""
    from app.knowledge.imcs_task import INSTRUCTION, WORD2LABEL, format_dialogue
    outs = loc.gen([INSTRUCTION + "\n" + format_dialogue(e["self_report"], []) for e in eps], 200, adapter="imcs21",
                   batch=8, stop=['"病历"'])
    res = {}
    for e, out in zip(eps, outs):
        m = re.search(r'"症状"\s*:\s*(\{[^{}]*\})', out)
        try:
            raw = json.loads(m.group(1)) if m else {}
        except json.JSONDecodeError:
            raw = {}
        known = read_rules(e["self_report"])
        for k, v in raw.items():
            if str(v).strip() in WORD2LABEL:
                known.setdefault(canon(k), WORD2LABEL[str(v).strip()])
        res[e["id"]] = known
    return res


# ---------------------------------------------------------------- one visit (all consultations in lock-step)
def run_visit(states, choose, k):
    """Each state: {"ep": {"id", "self_report"}, "known", "asked", "n" (questions used), "truth", "snap"}.
    The parent answers from truth (a symptom never discussed: 没有). Snapshots of known after every question."""
    for st in states:
        st["snap"] = {st["n"]: dict(st["known"])}
    while True:
        live = [st for st in states if st["n"] < k]
        if not live:
            break
        picks = choose(live)
        for st, s in zip(live, picks):
            st["n"] += 1
            s = canon(s) if s else None
            if not s or s in st["asked"] or s in st["known"]:
                st["wasted"] = st.get("wasted", 0) + 1
            else:
                st["asked"].append(s)
                st["known"][s] = st["truth"].get(s, "0")
            st["snap"][st["n"]] = dict(st["known"])
    return states


def state(eid, text, known, truth, n=0):
    return {"ep": {"id": eid, "self_report": text}, "known": dict(known), "asked": [], "n": n, "truth": truth}


# ---------------------------------------------------------------- scoring
def picture(known, truth, main):
    u = [s for s in truth if s != main]
    pos = [s for s in u if truth[s] == "1"]
    ok = lambda s: known.get(s) == truth[s]  # noqa: E731
    wrong = sum(1 for s, lab in known.items() if (s in truth and lab != truth[s]) or (s not in truth and lab == "1"))
    return (sum(map(ok, u)) / len(u) if u else None, sum(map(ok, pos)) / len(pos) if pos else None, wrong)


def sample_f1(p, g):
    return 2 * len(set(p) & set(g)) / (len(p) + len(g)) if (p or g) else 1.0


def case_scores(known, truth, main, text, dx, gold_drugs):
    pic, pos, wrong = picture(known, truth, main)
    probs = inquiry.classify(known, text) or {}
    top = max(probs, key=probs.get) if probs else None
    meds = medication.suggest(medication.predict(known, text))
    return {"picture": pic, "pos_picture": pos, "wrong": wrong, "dx_top1": float(top == dx),
            "med_f1": sample_f1(meds, gold_drugs) if gold_drugs else None}


def mean(xs):
    xs = [x for x in xs if x is not None]
    return round(100 * sum(xs) / len(xs), 1) if xs else None


def paired(a, b, seed=2026, n=2000):
    d = [x - y for x, y in zip(a, b) if x is not None and y is not None]
    rng = random.Random(seed)
    m = sorted(sum(rng.choice(d) for _ in d) / len(d) for _ in range(n))
    return {"gain": round(100 * sum(d) / len(d), 1), "ci": [round(100 * m[int(0.025 * n)], 1),
                                                           round(100 * m[int(0.975 * n) - 1], 1)], "n": len(d)}


# ---------------------------------------------------------------- the test
def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("questioner", choices=["kb", "local"])
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--mem-gb", type=float, default=5.0)
    a = ap.parse_args()
    t0 = time.time()
    eps = subset_episodes(a.n)
    raw = load("test")
    gold_drugs = {e["id"]: labels(raw[e["id"]]) for e in eps}
    stats = None
    if a.questioner == "local":
        loc, choose, stats = local_choose(a)
        reading = read_with_model(loc, eps)
        reader = "规则 + 病历模型（网站做法）"
    else:
        choose = kb_choose
        reading = {e["id"]: read_rules(e["self_report"]) for e in eps}
        reader = "规则"

    # visit 1
    truth1 = {e["id"]: {**e["explicit"], **e["target"]} for e in eps}
    v1 = run_visit([state(e["id"], e["self_report"], reading[e["id"]], truth1[e["id"]]) for e in eps], choose, K1)
    mem = {st["ep"]["id"]: st["known"] for st in v1}
    asked1 = {st["ep"]["id"]: st["asked"] for st in v1}
    perfect = {e["id"]: {**{s: truth1[e["id"]].get(s, "0") for s in mem[e["id"]]}, **e["explicit"]} for e in eps}
    mem_err = sum(1 for e in eps for s, lab in mem[e["id"]].items() if truth1[e["id"]].get(s, "0") != lab)
    print(f"visit 1 done ({time.time() - t0:.0f}s); memory items {sum(len(m) for m in mem.values())}, "
          f"wrong in memory {mem_err}", flush=True)

    mains, cases = {}, []
    for e in eps:
        pos = [s for s, lab in e["explicit"].items() if lab == "1"] or [s for s, lab in e["target"].items() if lab == "1"]
        if pos:
            mains[e["id"]] = canon(pos[0])
    eps2 = [e for e in eps if e["id"] in mains]

    out = {"questioner": a.questioner, "reader": reader, "n": len(eps2), "k1": K1, "p_gone": P_GONE,
           "memory_items": sum(len(mem[e["id"]]) for e in eps2),
           "memory_wrong_items": sum(1 for e in eps2 for s, lab in mem[e["id"]].items()
                                     if truth1[e["id"]].get(s, "0") != lab), "worlds": {}}
    per_case = {}
    for world in ("same", "better"):
        truth2, gone = {}, {}
        for e in eps2:
            t = dict(truth1[e["id"]])
            rng = random.Random(f"2026-{e['id']}")
            g = [s for s in mem[e["id"]] if mem[e["id"]][s] == "1" and t.get(s) == "1" and s != mains[e["id"]]
                 and rng.random() < P_GONE] if world == "better" else []
            for s in g:
                t[s] = "0"
            truth2[e["id"]], gone[e["id"]] = t, g
        arms = {}
        for arm in ARMS:
            if world == "better" and arm == "perfect":
                continue
            sts = []
            for e in eps2:
                m = mains[e["id"]]
                opening = f"复诊：孩子还是{inquiry.show(m)}。"
                if arm == "none_short":
                    sts.append(state(e["id"], opening, {m: "1"}, truth2[e["id"]]))
                    continue
                if arm == "none_retell":                   # the parent tells the story again (what has gone away left out)
                    kn = {s: lab for s, lab in reading[e["id"]].items() if s not in gone[e["id"]]}
                    sts.append(state(e["id"], opening + e["self_report"], {**kn, m: "1"}, truth2[e["id"]]))
                    continue
                prev = perfect[e["id"]] if arm == "perfect" else mem[e["id"]]
                known, recheck = memory.carry(prev, main=[m])
                text = opening + "上次：" + e["self_report"]
                n = 0
                if arm != "memory_trust" and recheck:
                    still = {s: truth2[e["id"]].get(s, "0") for s in recheck}   # the parent answers the re-check
                    known = memory.apply_recheck(known, recheck, still)
                    n = 1
                sts.append({**state(e["id"], text, known, truth2[e["id"]], n=n), "rechecked": n})
            t1 = time.time()
            run_visit(sts, choose, KMAX if arm == "none_retell" else max(KS))
            res = {"seconds": round(time.time() - t1)}
            for k in (range(1, KMAX + 1) if arm == "none_retell" else KS):
                sc = []
                for st, e in zip(sts, eps2):
                    kn = st["snap"].get(k) or st["snap"][max(st["snap"])]
                    sc.append(case_scores(kn, truth2[e["id"]], mains[e["id"]], st["ep"]["self_report"],
                                          e["diagnosis"], gold_drugs[e["id"]]))
                per_case[(world, arm, k)] = sc
                res[f"@{k}"] = {m: (round(sum(x[m] for x in sc) / len(sc), 2) if m == "wrong" else mean([x[m] for x in sc]))
                                for m in ("picture", "pos_picture", "wrong", "dx_top1", "med_f1")}
            res["repeats"] = round(sum(sum(1 for s in st["asked"] if s in asked1[st["ep"]["id"]] or s in reading[st["ep"]["id"]])
                                       for st in sts) / len(sts), 2)
            res["re_check_asked"] = mean([st.get("rechecked", 0) for st in sts])   # % of visits with the re-check question
            res["wasted"] = sum(st.get("wasted", 0) for st in sts)
            arms[arm] = res
            print(f"[{world}] {arm:12s} " + "  ".join(
                f"@{k} picture {res[f'@{k}']['picture']} pos {res[f'@{k}']['pos_picture']} wrong {res[f'@{k}']['wrong']} "
                f"dx {res[f'@{k}']['dx_top1']} med {res[f'@{k}']['med_f1']}" for k in KS) +
                f"  repeats {res['repeats']}  {res['seconds']}s", flush=True)
        target = arms["memory"]["@5"]["picture"]
        match = next((k for k in range(1, KMAX + 1) if arms["none_retell"][f"@{k}"]["picture"] >= target), None)
        cmp = {}
        for other in ("none_retell", "none_short", "memory_trust"):
            cmp[f"memory_vs_{other}"] = {m: paired([x[m] for x in per_case[(world, "memory", 5)]],
                                                    [x[m] for x in per_case[(world, other, 5)]])
                                         for m in ("picture", "pos_picture", "dx_top1", "med_f1")}
            cmp[f"memory_vs_{other}"]["wrong"] = paired([x["wrong"] / 100 for x in per_case[(world, "memory", 5)]],
                                                        [x["wrong"] / 100 for x in per_case[(world, other, 5)]])
        out["worlds"][world] = {"arms": arms, "gone_symptoms": sum(len(g) for g in gone.values()),
                                "questions_to_match": match if match else f">{KMAX}", "paired@5": cmp}
        print(f"[{world}] no memory needs {out['worlds'][world]['questions_to_match']} questions to match memory@5; "
              f"memory vs retell @5 {cmp['memory_vs_none_retell']['picture']}  dx {cmp['memory_vs_none_retell']['dx_top1']}  "
              f"med {cmp['memory_vs_none_retell']['med_f1']}", flush=True)
    if stats:
        out["counters"] = stats.c
    out["seconds"] = round(time.time() - t0)
    (EVAL / f"memory_eval__{a.questioner}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    with open(EVAL / f"memory_cases__{a.questioner}.jsonl", "w", encoding="utf-8") as f:
        for e in eps2:
            f.write(json.dumps({"id": e["id"], "main": mains[e["id"]], "reading": reading[e["id"]],
                                "visit1_asked": asked1[e["id"]], "memory": mem[e["id"]]}, ensure_ascii=False) + "\n")
    print("written", f"memory_eval__{a.questioner}.json", flush=True)


if __name__ == "__main__":
    main()
