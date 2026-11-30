"""Score predictions on the IMCS-21 test set with the official metrics (plus a few extra views).

    python training/eval_imcs21.py PRED.jsonl [--ids data/derived/imcs21_sft/test_subset200.txt] [--name NAME]

PRED.jsonl: one {"id": ..., "output": "<model text>"} per line.

Official metrics (re-implemented from lemuria-wchen/imcs21-cblue task2/eval_task2.py and task3/eval_task3.py):
  SR  dialogue-level micro F1 over (symptom, label) pairs, symptoms restricted to the 331-name
      vocabulary (out-of-vocabulary predictions are ignored, exactly like the official make_label)
  MRG mean of ROUGE-1/2/L F (character level, `rouge` package), each averaged over the two
      doctor-written reference reports; the report string is "字段：内容" joined in field order
Extra:
  SR-entity  micro F1 on symptom names only (ignoring has / has not / unsure)
  SR per-label F1 (有 / 没有 / 不确定)
  MRG-4      the same ROUGE on the four fields a pre-consultation may write (主诉/现病史/辅助检查/既往史)
  valid_json share of outputs that parsed as the expected JSON
95% confidence intervals: percentile bootstrap over dialogues (1,000 resamples, seed 0).
"""
import argparse
import json
import random
import sys
from pathlib import Path

from rouge import Rouge

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.knowledge.imcs_task import FIELDS, PRECONSULT_FIELDS, parse_output, vocab  # noqa: E402

GOLD = ROOT / "data" / "raw" / "imcs21" / "test.json"
OUTDIR = ROOT / "data" / "derived" / "imcs21_eval"
_rouge = Rouge()


def report_text(rep: dict, fields) -> str:
    return "".join(f + "：" + (rep.get(f) or "") for f in fields if f in rep)


def rouge3(hyp: str, refs) -> float:
    """Official compute_rouge for one dialogue: (R1 + R2 + RL) / 3, each averaged over the references."""
    tot = {"rouge-1": 0.0, "rouge-2": 0.0, "rouge-l": 0.0}
    for ref in refs:
        try:
            s = _rouge.get_scores(hyps=" ".join(hyp), refs=" ".join(ref))[0]
            for k in tot:
                tot[k] += s[k]["f"]
        except (ValueError, RecursionError):        # empty hypothesis: zero, as in the official script
            pass
    return {k: v / len(refs) for k, v in tot.items()}


def f1(tp, np_, ng):
    p = tp / np_ if np_ else 0.0
    r = tp / ng if ng else 0.0
    return (2 * p * r / (p + r) if p + r else 0.0), p, r


def score(rows, gold, voc):
    per = []
    for pid, text in rows:
        g = gold[pid]
        pr = parse_output(text)
        gs = {(s, str(l)) for s, l in g["implicit_info"]["Symptom"].items() if s in voc}
        ps = {(s, l) for s, l in pr["symptoms"].items() if s in voc}
        ge, pe = {s for s, _ in gs}, {s for s, _ in ps}
        rep = pr["report"]
        refs6 = [report_text(r, FIELDS) for r in g["report"]]
        refs4 = [report_text(r, PRECONSULT_FIELDS) for r in g["report"]]
        r6 = rouge3(report_text(rep, FIELDS), refs6)
        r4 = rouge3(report_text(rep, PRECONSULT_FIELDS), refs4)
        per.append({"id": pid, "ok": pr["ok"],
                    "tp": len(gs & ps), "np": len(ps), "ng": len(gs),
                    "tp_e": len(ge & pe), "np_e": len(pe), "ng_e": len(ge),
                    "lab": {l: (len({x for x in gs & ps if x[1] == l}), len({x for x in ps if x[1] == l}),
                                len({x for x in gs if x[1] == l})) for l in "102"},
                    "mrg": sum(r6.values()) / 3, "r1": r6["rouge-1"], "r2": r6["rouge-2"], "rl": r6["rouge-l"],
                    "mrg4": sum(r4.values()) / 3})
    return per


def aggregate(per):
    n = len(per)
    sr, p, r = f1(sum(x["tp"] for x in per), sum(x["np"] for x in per), sum(x["ng"] for x in per))
    sre, _, _ = f1(sum(x["tp_e"] for x in per), sum(x["np_e"] for x in per), sum(x["ng_e"] for x in per))
    lab = {}
    for l, name in (("1", "有"), ("0", "没有"), ("2", "不确定")):
        lab[name] = round(f1(*(sum(x["lab"][l][i] for x in per) for i in range(3)))[0], 4)
    return {"n": n, "sr_f1": round(sr, 4), "sr_precision": round(p, 4), "sr_recall": round(r, 4),
            "sr_entity_f1": round(sre, 4), "sr_label_f1": lab,
            "mrg": round(sum(x["mrg"] for x in per) / n, 4),
            "rouge1": round(sum(x["r1"] for x in per) / n, 4), "rouge2": round(sum(x["r2"] for x in per) / n, 4),
            "rougeL": round(sum(x["rl"] for x in per) / n, 4),
            "mrg4": round(sum(x["mrg4"] for x in per) / n, 4),
            "valid_json": round(sum(x["ok"] for x in per) / n, 4)}


def bootstrap(per, keys=("sr_f1", "mrg", "mrg4"), b=1000):
    rnd = random.Random(0)
    vals = {k: [] for k in keys}
    for _ in range(b):
        sample = [per[rnd.randrange(len(per))] for _ in per]
        a = aggregate(sample)
        for k in keys:
            vals[k].append(a[k])
    return {k: [round(sorted(v)[int(0.025 * b)], 4), round(sorted(v)[int(0.975 * b) - 1], 4)] for k, v in vals.items()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pred")
    ap.add_argument("--ids")
    ap.add_argument("--name")
    a = ap.parse_args()
    gold = json.loads(GOLD.read_text(encoding="utf-8"))
    voc = set(vocab())
    preds = {}
    for line in Path(a.pred).read_text(encoding="utf-8").splitlines():
        if line.strip():
            d = json.loads(line)
            preds[str(d["id"])] = d.get("output") or ""
    ids = [x.strip() for x in Path(a.ids).read_text().split()] if a.ids else sorted(gold)
    missing = [i for i in ids if i not in preds]
    rows = [(i, preds.get(i, "")) for i in ids]             # a missing prediction scores zero
    per = score(rows, gold, voc)
    res = aggregate(per)
    res["ci95"] = bootstrap(per)
    res["missing_predictions"] = len(missing)
    name = a.name or Path(a.pred).stem
    OUTDIR.mkdir(parents=True, exist_ok=True)
    tag = name + ("__" + Path(a.ids).stem if a.ids else "__full")
    (OUTDIR / f"{tag}.metrics.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (OUTDIR / f"{tag}.per_dialogue.jsonl").write_text(
        "\n".join(json.dumps(x, ensure_ascii=False) for x in per) + "\n", encoding="utf-8")
    print(tag, json.dumps(res, ensure_ascii=False))


if __name__ == "__main__":
    main()
