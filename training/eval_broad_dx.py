"""Evaluate the diagnosis for danger signs / findings beyond the 10 common diseases (agents/broad_dx.py).

    python training/eval_broad_dx.py [--workers 3]

Two checks (the cloud LLM is called; about 300 calls):

1. IMCS-21 test consultations that take this path on the website (after 5 knowledge-base follow-ups, the findings
   trigger a guideline condition or a danger sign). The doctor's diagnosis is one of the 10 common diseases, so the
   question is whether adding the serious conditions pushes the right common diagnosis off the list:
   listed = the doctor's diagnosis (clinical entity) is among the diagnoses shown with a probability;
   compared with the common-disease diagnosis (inquiry.clinical) on the same consultations.
2. Pediatric "最可能的诊断" exam cases (CMExam test + CMB-val, children <= 14 years; data/derived/inquiry_eval/
   peds_dx_vignettes.json): the stem is the parent's text, findings come from the rule extractor. Arms:
   llm_alone   = the LLM gives its 3 most likely diagnoses with probabilities from the same facts, no candidates;
   website     = guideline candidates + calibrated common-disease probabilities (broad_dx.estimate).
   A separate LLM call maps each predicted name to the exam's options (or none); top-1 / top-3 = the right option.
   The llm_alone answers (and their judgement) of an earlier run are reused when present (--fresh-alone re-asks).
--retry-failed: keep the earlier run's answers and ask again only where the estimate failed (busy / slow provider).
The page also keeps the diagnosis model's most likely common disease (no number) if the estimate named it otherwise:
'website_listed' counts it, 'estimate_listed' does not.
Output: data/derived/inquiry_eval/broad_dx_eval.json (+ broad_dx_cases.jsonl with every answer).
The first version only let the model weigh the candidates (+ one extra name): broad_dx_eval_closed_list.json.
"""
import argparse
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "training"))
from app import llm  # noqa: E402
from app.agents import broad_dx  # noqa: E402
from app.agents.extract import extract  # noqa: E402
from app.knowledge import critical_dx, inquiry  # noqa: E402
from app.knowledge.triage_rules import triage  # noqa: E402
from eval_inquiry import EVAL, boot, episodes  # noqa: E402
from train_diagnosis import settings  # noqa: E402

IMCS_TO_FEATURE = {**{s: f for f, (s, l) in inquiry.FEATURE_IMCS.items() if l == "1"}, **inquiry.IMCS_FEATURE}
ALONE = ("你是经验丰富的儿科医生。根据下面的病情，给出最可能的 3 个诊断及其概率（三个概率加“其他”合计为 1）。只做诊断，不写治疗。"
         "只输出 JSON：{\"诊断\": [{\"名称\": \"诊断名称\", \"概率\": 数}], \"其他\": 数}")
JUDGE = ("你是医学考试阅卷人。给你一道题的选项和若干个预测诊断，判断每个预测诊断与哪个选项是同一诊断（意思相同即可，"
         "例如“化脓性脑膜炎”与“细菌性脑膜炎”相同；更笼统或只对一半不算），都不相同则写 \"-\"。"
         "只输出 JSON：{\"对应\": [\"A\"/\"B\"/.../\"-\", ...]}，顺序与预测诊断相同。")


def call(msgs, tries=4):
    import time
    for a in range(tries):
        try:
            return llm.chat_json(msgs, max_tokens=3000)
        except Exception as e:
            if a == tries - 1:
                return {"error": f"{type(e).__name__}: {str(e)[:120]}"}
            time.sleep(4 * (a + 1))


def features_from_known(known):
    f = {}
    for s, l in known.items():
        k = IMCS_TO_FEATURE.get(inquiry.canon(s))
        if l == "1" and k:
            f[k] = True
    return f


def previous():
    if not (EVAL / "broad_dx_cases.jsonl").exists():
        return {}
    rows = [json.loads(line) for line in open(EVAL / "broad_dx_cases.jsonl", encoding="utf-8")]
    return {r.get("id") or r["q"]: r for r in rows}


def part_imcs(workers, prev=None):
    prev = prev or {}
    eps = episodes("test")
    fn = settings(eps, "test")["知识库每答一题重算，问 5 个后"]
    todo = []
    for e in eps:
        known = fn(e)
        f = features_from_known(known)
        conds = critical_dx.match(f, None)
        emergency = triage(f, None)["level"] == 1
        if conds or emergency or not inquiry.covered(known):
            todo.append((e, known, f, conds))
    print(f"IMCS-21 test: {len(todo)} of {len(eps)} consultations take the broad path", flush=True)

    def one(x):
        e, known, f, conds = x
        probs = inquiry.classify(known, e["self_report"])
        ent = inquiry.shown_probs(inquiry.calibrated(probs), None)
        c = inquiry.clinical(probs, known)
        common_names = [c["primary"]["entity"]] + [y["entity"] for y in c["others"] + c["differential"]]
        state = {"features": f, "free_text": e["self_report"], "age_months": None}
        gold = inquiry.CLINICAL[e["diagnosis"]]
        best = max(ent, key=ent.get)
        old = prev.get(e["id"])
        if old and old["broad_ok"]:
            names, p_gold = old["broad"], old["p_gold"]
        else:
            est = broad_dx.estimate(state, known, ent, conds)
            if est is None:
                return {"id": e["id"], "gold": gold, "broad_ok": False}
            # a more specific name for a common disease (急性上呼吸道感染（普通感冒）) counts as that disease
            items = [{**x, "name": x["link"] if x["kind"] == "llm" and x.get("link") in ent else x["name"]} for x in est["items"]]
            names = [x["name"] for x in items][:5]
            p_gold = sum(x["p"] for x in items if x["name"] == gold)
        return {"id": e["id"], "gold": gold, "conds": [c["name"] for c in conds], "common_listed": gold in common_names,
                "common_primary": common_names[0] == gold, "broad": names, "broad_ok": True, "model_top": best,
                "broad_listed": gold in names or gold == best, "estimate_listed": gold in names,
                "broad_primary": bool(names) and names[0] == gold, "p_gold": p_gold}

    with ThreadPoolExecutor(workers) as ex:
        rows = list(ex.map(one, todo))
    ok = [r for r in rows if r["broad_ok"]]
    m = lambda k, R: round(100 * sum(r[k] for r in R) / max(1, len(R)), 1)  # noqa: E731
    return rows, {"n": len(rows), "n_answered": len(ok),
                  "common_primary": m("common_primary", ok), "common_listed": m("common_listed", ok),
                  "website_primary": m("broad_primary", ok), "website_listed": m("broad_listed", ok),
                  "estimate_listed": m("estimate_listed", ok),
                  "website_listed_ci": boot([float(r["broad_listed"]) for r in ok]) if ok else None,
                  "mean_p_gold": round(100 * sum(r["p_gold"] for r in ok) / max(1, len(ok)), 1)}


def age_months(q):
    m = re.search(r"(\d+(?:\.\d+)?)\s*岁", q)
    if m:
        return float(m.group(1)) * 12
    m = re.search(r"(\d+)\s*(个月|月龄)", q)
    if m:
        return float(m.group(1))
    m = re.search(r"(\d+)\s*天", q)
    return round(int(m.group(1)) / 30, 2) if m else None


def stem(q):
    return re.sub(r"[，,。]?[^，,。]*(最可能|最大可能|首先考虑|初步诊断|可能的诊断|诊断(应|最)?(是|为|考虑))[^。]*$", "。", q).strip()


def part_vignettes(workers, fresh_alone=False, prev=None):
    prev = prev or {}
    old = {}
    if not fresh_alone and (EVAL / "broad_dx_cases.jsonl").exists():
        for line in open(EVAL / "broad_dx_cases.jsonl", encoding="utf-8"):
            r = json.loads(line)
            if "alone" in r:
                old[r["q"]] = r
    V = [v for v in json.loads((EVAL / "peds_dx_vignettes.json").read_text(encoding="utf-8"))
         if v["dept"] not in ("口腔科", "精神科", "中医科")]
    print(f"exam cases: {len(V)}", flush=True)

    def judge(v, names):
        if not names:
            return []
        opts = "\n".join(f"{k}. {t}" for k, t in v["options"].items())
        out = call([{"role": "system", "content": JUDGE},
                    {"role": "user", "content": f"选项：\n{opts}\n\n预测诊断：\n" + "\n".join(f"{i + 1}. {n}" for i, n in enumerate(names))}])
        m = [str(x).strip()[:1].upper() for x in (out.get("对应") or [])]
        gold = next(k for k, t in v["options"].items() if t == v["answer"])
        return [x == gold for x in m[:len(names)]]

    def one(v):
        text = stem(v["q"])
        a = age_months(v["q"])
        ex = extract(text)
        f = ex["features"]
        state = {"features": f, "free_text": text, "age_months": a}
        known = inquiry.known_from_features(f)
        probs = inquiry.classify(known, text)
        ent = inquiry.shown_probs(inquiry.calibrated(probs), None)
        conds = critical_dx.match(f, a)
        done = prev.get(v["q"][:120])
        if done and done.get("website"):
            return done
        est = broad_dx.estimate(state, known, ent, conds)
        web = [x["name"] for x in (est or {}).get("items", [])][:3]
        kinds = [x["kind"] for x in (est or {}).get("items", [])][:3]
        prev_alone = old.get(v["q"][:120])
        if prev_alone:
            al, ja = prev_alone["alone"], prev_alone["alone_hit"]
        else:
            alone = call([{"role": "system", "content": ALONE}, {"role": "user", "content": broad_dx.facts(state, known)}])
            al = [str(x.get("名称", "")) for x in (alone.get("诊断") or [])][:3]
            ja = judge(v, al)
        jw = judge(v, web)
        return {"q": v["q"][:120], "answer": v["answer"], "conds": [c["name"] for c in conds], "website": web,
                "website_kinds": kinds, "alone": al, "website_hit": jw, "alone_hit": ja}

    with ThreadPoolExecutor(workers) as ex:
        rows = list(ex.map(one, V))
    res = {"n": len(rows)}
    for arm in ("website", "alone"):
        t1 = [float(bool(r[arm + "_hit"][:1] and r[arm + "_hit"][0])) for r in rows]
        t3 = [float(any(r[arm + "_hit"])) for r in rows]
        res[arm] = {"top1": round(100 * sum(t1) / len(t1), 1), "top1_ci": boot(t1), "top3": round(100 * sum(t3) / len(t3), 1)}
    res["with_guideline_condition"] = sum(bool(r["conds"]) for r in rows)
    res["website_answered"] = sum(bool(r["website"]) for r in rows)
    res["website_primary_own_name"] = sum(r["website_kinds"][:1] == ["llm"] for r in rows)
    return rows, res


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--fresh-alone", action="store_true")
    ap.add_argument("--retry-failed", action="store_true")
    a = ap.parse_args()
    prev = previous() if a.retry_failed else {}
    rows1, r1 = part_imcs(a.workers, prev)
    print("IMCS-21:", r1, flush=True)
    rows2, r2 = part_vignettes(a.workers, a.fresh_alone, prev)
    print("exam cases:", r2, flush=True)
    (EVAL / "broad_dx_eval.json").write_text(json.dumps({"imcs_test": r1, "exam_cases": r2}, ensure_ascii=False, indent=1),
                                            encoding="utf-8")
    with open(EVAL / "broad_dx_cases.jsonl", "w", encoding="utf-8") as fo:
        for r in rows1 + rows2:
            fo.write(json.dumps(r, ensure_ascii=False) + "\n")
    print("wrote", EVAL / "broad_dx_eval.json")


if __name__ == "__main__":
    main()
