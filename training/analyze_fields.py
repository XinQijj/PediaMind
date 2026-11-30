"""Per-field report scores and symptom error types, to see where each model gains or loses.

    python training/analyze_fields.py [--ids data/derived/imcs21_sft/test_subset200.txt] MODEL [MODEL ...]

For every record field: mean of ROUGE-1/2/L (character level, against both doctor reports, as in the
official MRG metric but per field). For symptoms: how many predicted per dialogue, how many of them fall
outside the 331 standard names, and recall of the gold symptoms by label.
Writes data/derived/imcs21_eval/fields__<ids>.json
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "training"))
from app.knowledge.imcs_task import FIELDS, parse_output, vocab  # noqa: E402
from eval_imcs21 import rouge3  # noqa: E402

EVAL = ROOT / "data" / "derived" / "imcs21_eval"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("models", nargs="+")
    ap.add_argument("--ids")
    a = ap.parse_args()
    gold = json.loads((ROOT / "data" / "raw" / "imcs21" / "test.json").read_text(encoding="utf-8"))
    ids = Path(a.ids).read_text().split() if a.ids else sorted(gold)
    voc = set(vocab())
    out = {}
    for name in a.models:
        preds = {}
        for line in (EVAL / "preds" / f"{name}.jsonl").read_text(encoding="utf-8").splitlines():
            if line.strip():
                d = json.loads(line)
                preds[d["id"]] = parse_output(d["output"])
        field = {f: 0.0 for f in FIELDS}
        n_pred = n_oov = 0
        rec = {"1": [0, 0], "0": [0, 0], "2": [0, 0]}
        for pid in ids:
            p, g = preds.get(pid, {"symptoms": {}, "report": {}}), gold[pid]
            for f in FIELDS:
                s = rouge3(p["report"].get(f, ""), [r[f] for r in g["report"]])
                field[f] += sum(s.values()) / 3
            n_pred += len(p["symptoms"])
            n_oov += sum(1 for s in p["symptoms"] if s not in voc)
            for s, lab in g["implicit_info"]["Symptom"].items():
                rec[str(lab)][1] += 1
                rec[str(lab)][0] += p["symptoms"].get(s) == str(lab)
        n = len(ids)
        out[name] = {"fields": {f: round(v / n, 4) for f, v in field.items()},
                     "symptoms_per_dialogue": round(n_pred / n, 2),
                     "out_of_vocab_share": round(n_oov / max(1, n_pred), 4),
                     "gold_per_dialogue": round(sum(v[1] for v in rec.values()) / n, 2),
                     "recall_by_label": {k: round(v[0] / max(1, v[1]), 4) for k, v in rec.items()}}
    tag = Path(a.ids).stem if a.ids else "full"
    (EVAL / f"fields__{tag}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
