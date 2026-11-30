"""Turn IMCS-21 into fine-tuning and evaluation files.

    python training/prepare_imcs21.py

Reads  data/raw/imcs21/{train,dev,test}.json   (4,116 pediatric consultations, Chen et al. 2022)
Writes data/derived/imcs21_sft/
  train.json         Alpaca-format samples for LLaMA-Factory: every training dialogue twice, once per
                     doctor-written reference report (IMCS-21 has two reports per dialogue)
  valid.json         150 dev dialogues (first report) for the validation loss during training
  test.jsonl         all 811 test dialogues: {"id", "input"}; gold labels stay in the raw file
  test_subset200.txt fixed random 200 test ids (seed 2026) used where an API costs money (Kimi)
  zero_shot.json     the worked example given to models that were not trained on IMCS-21
  dataset_info.json  dataset registry for LLaMA-Factory
  stats.json
"""
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.knowledge.imcs_task import INSTRUCTION, format_dialogue, target_json  # noqa: E402

RAW = ROOT / "data" / "raw" / "imcs21"
OUT = ROOT / "data" / "derived" / "imcs21_sft"


def load(split):
    return json.loads((RAW / f"{split}.json").read_text(encoding="utf-8"))


def turns(sample):
    return [(u["speaker"], u["sentence"]) for u in sample["dialogue"]]


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    train, dev, test = load("train"), load("dev"), load("test")

    rows = []
    for pid, s in train.items():
        inp = format_dialogue(s["self_report"], turns(s))
        for rep in s["report"]:
            rows.append({"instruction": INSTRUCTION, "input": inp,
                         "output": target_json(s["implicit_info"]["Symptom"], rep), "id": pid})
    random.Random(2026).shuffle(rows)
    (OUT / "train.json").write_text(json.dumps(rows, ensure_ascii=False, indent=0), encoding="utf-8")

    dev_ids = sorted(dev)
    random.Random(7).shuffle(dev_ids)
    valid = [{"instruction": INSTRUCTION, "input": format_dialogue(dev[p]["self_report"], turns(dev[p])),
              "output": target_json(dev[p]["implicit_info"]["Symptom"], dev[p]["report"][0]), "id": p}
             for p in dev_ids[:150]]
    (OUT / "valid.json").write_text(json.dumps(valid, ensure_ascii=False, indent=0), encoding="utf-8")

    with (OUT / "test.jsonl").open("w", encoding="utf-8") as f:
        for pid, s in test.items():
            f.write(json.dumps({"id": pid, "input": format_dialogue(s["self_report"], turns(s))}, ensure_ascii=False) + "\n")
    ids = sorted(test)
    random.Random(2026).shuffle(ids)
    (OUT / "test_subset200.txt").write_text("\n".join(sorted(ids[:200])) + "\n", encoding="utf-8")

    # worked example for zero-shot models: a short training dialogue that shows all three labels
    cands = []
    for pid, s in train.items():
        labs = set(s["implicit_info"]["Symptom"].values())
        inp = format_dialogue(s["self_report"], turns(s))
        if {"0", "1", "2"} <= labs and 350 <= len(inp) <= 550 and all(r["辅助检查"] for r in s["report"]):
            cands.append((len(inp), pid))
    pid = sorted(cands)[len(cands) // 2][1]
    ex = train[pid]
    (OUT / "zero_shot.json").write_text(json.dumps({
        "id": pid, "input": format_dialogue(ex["self_report"], turns(ex)),
        "output": target_json(ex["implicit_info"]["Symptom"], ex["report"][0])}, ensure_ascii=False, indent=1), encoding="utf-8")

    info = {"imcs21_train": {"file_name": "train.json", "columns": {"prompt": "instruction", "query": "input", "response": "output"}},
            "imcs21_valid": {"file_name": "valid.json", "columns": {"prompt": "instruction", "query": "input", "response": "output"}}}
    (OUT / "dataset_info.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")

    stats = {"train_samples": len(rows), "train_dialogues": len(train), "valid_samples": len(valid),
             "test_dialogues": len(test), "subset": 200, "zero_shot_example": pid,
             "input_chars_max": max(len(r["input"]) for r in rows),
             "output_chars_mean": round(sum(len(r["output"]) for r in rows) / len(rows), 1)}
    (OUT / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(stats, ensure_ascii=False))


if __name__ == "__main__":
    main()
