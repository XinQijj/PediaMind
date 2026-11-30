"""Learn A1's follow-up checklist from IMCS-21 and test it on the held-out test split.

    python training/build_question_checklist.py

Training split (2,472 consultations): for every chief complaint C mentioned in the parent's own
description (explicit_info), count how often the doctor then asked about symptom S (utterances with
dialogue act Request-Symptom), and how often the child turned out to have S (implicit label 1).
Writes app/knowledge/imcs_checklist.json (used by A1 at run time).

Test split (811 consultations), for dialogues whose description names at least one complaint:
  asked-recall@k  share of the symptoms the real doctor went on to ask about that are among our top k
  found-recall@k  share of the child's actual (not yet mentioned) symptoms that our top k would uncover
compared with a baseline that ignores the complaint (the k symptoms doctors ask about most overall).
Writes data/derived/imcs21_eval/checklist_eval.json.
"""
import collections
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.knowledge import question_checklist as qc  # noqa: E402

RAW = ROOT / "data" / "raw" / "imcs21"


def facts(s):
    chiefs = {qc.CHIEF_GROUP.get(c, c) for c in s["explicit_info"].get("Symptom", [])}
    raw = set(s["explicit_info"].get("Symptom", []))
    asked = set()
    for u in s["dialogue"]:
        if u["speaker"] == "医生" and u["dialogue_act"] == "Request-Symptom":
            asked.update(u["symptom_norm"])
    has = {k for k, v in s["implicit_info"]["Symptom"].items() if str(v) == "1"}
    return chiefs, raw, asked, has


def build(train):
    chief = collections.defaultdict(lambda: {"n": 0, "ask": collections.Counter(), "has": collections.Counter()})
    glob = {"n": 0, "ask": collections.Counter(), "has": collections.Counter()}
    for s in train.values():
        chiefs, _, asked, has = facts(s)
        glob["n"] += 1
        glob["ask"].update(asked)
        glob["has"].update(has)
        for c in chiefs:
            chief[c]["n"] += 1
            chief[c]["ask"].update(asked)
            chief[c]["has"].update(has)

    def rates(d):
        return {"n": d["n"],
                "ask": {k: round(v / d["n"], 3) for k, v in d["ask"].most_common() if k in qc.ASK},
                "has": {k: round(v / d["n"], 3) for k, v in d["has"].most_common() if k in qc.ASK}}

    return {"meta": {"source": "IMCS-21 训练集（Chen et al., Bioinformatics 2022）", "dialogues": len(train),
                     "what": "ask = 家长自述提到该主诉时，医生追问某症状的比例；has = 孩子确实有该症状的比例"},
            "global": rates(glob),
            "chief": {c: rates(d) for c, d in sorted(chief.items(), key=lambda kv: -kv[1]["n"]) if d["n"] >= 5}}


def evaluate(test, table, ks=(3, 5)):
    qc._table = table
    glob_rank = [s for s in table["global"]["ask"]]
    res = {}
    for k in ks:
        acc = {"ours_asked": [], "base_asked": [], "ours_found": [], "base_found": [], "ours_hit": [], "base_hit": []}
        for s in test.values():
            chiefs, raw, asked, has = facts(s)
            if not chiefs:
                continue
            excl = chiefs | raw

            def keep(x):
                return x in qc.ASK and x not in excl and qc.CHIEF_GROUP.get(x, x) not in excl

            t_ask = {x for x in asked if keep(x)}
            t_has = {x for x in has if keep(x)}
            ours = [x for x, _, _ in qc.rank(sorted(chiefs), exclude=raw, k=k, min_rate=0)]
            base = [x for x in glob_rank if keep(x)][:k]
            if t_ask:
                acc["ours_asked"].append(len(set(ours) & t_ask) / len(t_ask))
                acc["base_asked"].append(len(set(base) & t_ask) / len(t_ask))
                acc["ours_hit"].append(bool(set(ours) & t_ask))
                acc["base_hit"].append(bool(set(base) & t_ask))
            if t_has:
                acc["ours_found"].append(len(set(ours) & t_has) / len(t_has))
                acc["base_found"].append(len(set(base) & t_has) / len(t_has))
        res[f"k={k}"] = {name: round(sum(v) / len(v), 4) for name, v in acc.items()} | {
            "dialogues_with_asked": len(acc["ours_asked"]), "dialogues_with_found": len(acc["ours_found"])}
    return res


def main():
    train = json.loads((RAW / "train.json").read_text(encoding="utf-8"))
    test = json.loads((RAW / "test.json").read_text(encoding="utf-8"))
    table = build(train)
    qc.TABLE_PATH.write_text(json.dumps(table, ensure_ascii=False, indent=1), encoding="utf-8")
    ev = evaluate(test, table)
    out = ROOT / "data" / "derived" / "imcs21_eval" / "checklist_eval.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(ev, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(ev, ensure_ascii=False, indent=1))
    for c in ("发热", "咳嗽", "腹泻", "黄疸"):
        top = list(table["chief"][c]["ask"].items())[:6]
        print(c, table["chief"][c]["n"], top)


if __name__ == "__main__":
    main()
