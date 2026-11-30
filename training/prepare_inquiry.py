"""Build the inquiry knowledge base, the question-model training data and the simulator episodes from IMCS-21.

    python training/prepare_inquiry.py

Writes
  app/knowledge/inquiry_kb.json          every TRAINING consultation as {symptom: status}; the knowledge base
                                         of the "similar consultations" policy (app/knowledge/inquiry.py)
  data/derived/inquiry_sft/train.json    question-model samples (Alpaca): state before a doctor's
                                         Request-Symptom turn -> "症状：X\\n问题：<the doctor's sentence>"
  data/derived/inquiry_sft/valid.json    300 dev samples for the validation loss
  data/derived/inquiry_sft/dataset_info.json
  data/derived/inquiry_eval/episodes_{dev,test}.jsonl
                                         simulated-parent episodes: what the parent says up front (explicit
                                         symptoms) and what a good inquiry should uncover (target)
  data/derived/inquiry_eval/nextq_{dev,test}.jsonl
                                         offline next-question task: state before a doctor question -> the
                                         new symptom(s) the doctor actually asked about
  data/derived/inquiry_eval/data_stats.json

Target of an episode = implicit symptoms that a parent can answer (inquiry.ASKABLE), minus those the parent
already stated. IMCS-21's implicit list also repeats the stated symptoms and contains the disease names the
doctor mentioned ("考虑是支气管炎"); both are removed, otherwise recall would be inflated.
The question model only learns from doctor turns labelled Request-Symptom, so it learns to ask, never to
prescribe (the 6,685 Inform-Drug_Recommendation turns are not used).
"""
import json
import random
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import jsonfmt  # noqa: E402
from app.knowledge.inquiry import ASK_INSTRUCTION, ASKABLE, KB_PATH, canon, state_text  # noqa: E402

RAW = ROOT / "data" / "raw" / "imcs21"
SFT = ROOT / "data" / "derived" / "inquiry_sft"
EVAL = ROOT / "data" / "derived" / "inquiry_eval"


def load(split):
    return json.loads((RAW / f"{split}.json").read_text(encoding="utf-8"))


def put(d: dict, s: str, lab: str):
    """Add a symptom status; a positive status wins over others (fever grades fold into 发热)."""
    s = canon(s)
    if s and (s not in d or lab == "1"):
        d[s] = str(lab)


def explicit_of(dv) -> dict:
    imp = dv["implicit_info"]["Symptom"]
    out = {}
    for s in dv["explicit_info"]["Symptom"]:
        put(out, s, imp.get(s, "1"))
    return out


def case_of(dv) -> dict:
    out = explicit_of(dv)
    for s, lab in dv["implicit_info"]["Symptom"].items():
        put(out, s, lab)
    return out


def episode(did, dv) -> dict:
    exp = explicit_of(dv)
    target = {}
    for s, lab in dv["implicit_info"]["Symptom"].items():
        if canon(s) in ASKABLE and canon(s) not in exp:
            put(target, s, lab)
    return {"id": did, "self_report": dv["self_report"], "explicit": exp, "target": target,
            "diagnosis": dv["diagnosis"]}


def question_samples(did, dv):
    """(state before each doctor Request-Symptom turn, new askable symptoms it asks about, sentence)."""
    known = explicit_of(dv)
    for u in dv["dialogue"]:
        pairs = [(canon(s), t) for s, t in zip(u["symptom_norm"], u["symptom_type"])]
        is_q = u["speaker"] == "医生" and u["dialogue_act"] == "Request-Symptom"
        if is_q:
            new = [s for s, _ in pairs if s in ASKABLE and s not in known]
            sent = u["sentence"].strip()
            if new and 2 <= len(sent) <= 80:
                yield {"id": did, "known": dict(known), "gold": list(dict.fromkeys(new)), "sentence": sent,
                       "self_report": dv["self_report"]}
        if is_q or u["speaker"] == "患者":         # Q&A only; doctor diagnoses/advice are not "known" facts
            for s, t in pairs:
                put(known, s, t)


# examinations doctors mention in the 辅助检查 / 建议 fields of their reports (both reports of a consultation)
EXAMS = {"血常规": ("血常规", "血象"), "C 反应蛋白": ("C反应蛋白", "CRP", "crp"), "胸片": ("胸片", "拍片", "X线", "x线", "胸部CT"),
         "肺部听诊": ("听诊", "听肺", "啰音"), "大便常规": ("大便常规", "便常规", "粪常规", "大便化验", "大便检查"),
         "轮状病毒检测": ("轮状",), "胆红素（黄疸值）": ("胆红素", "黄疸值", "测黄疸", "经皮"), "尿常规": ("尿常规",),
         "支原体检测": ("支原体",), "腹部 B 超": ("B超", "彩超")}


def exam_stats(train):
    """{diagnosis: [[exam, share of its training consultations whose reports mention it], ...]} (top 3, >= 10 %)."""
    n, hit = {}, {}
    for dv in train.values():
        d = dv["diagnosis"]
        n[d] = n.get(d, 0) + 1
        text = " ".join((r.get("辅助检查") or "") + " " + (r.get("建议") or "") for r in dv["report"])
        for name, keys in EXAMS.items():
            if any(k in text for k in keys):
                hit.setdefault(d, {})[name] = hit.setdefault(d, {}).get(name, 0) + 1
    out = {}
    for d, c in hit.items():
        top = sorted(((e, v / n[d]) for e, v in c.items() if v / n[d] >= 0.10), key=lambda x: -x[1])[:3]
        out[d] = [[e, round(sh, 3)] for e, sh in top]
    return out


def alpaca(sm):
    return {"instruction": ASK_INSTRUCTION, "input": state_text(sm["self_report"], sm["known"]),
            "output": f"症状：{sm['gold'][0]}\n问题：{sm['sentence']}"}


def main():
    SFT.mkdir(parents=True, exist_ok=True)
    EVAL.mkdir(parents=True, exist_ok=True)
    train, dev, test = load("train"), load("dev"), load("test")

    cases = [case_of(dv) for dv in train.values()]
    diagnoses = [dv["diagnosis"] for dv in train.values()]          # the consultation's diagnosis label (10 diseases)
    exams = exam_stats(train)
    KB_PATH.write_text(jsonfmt.dumps({"meta": {"source": "IMCS-21 train split (Chen et al. 2022)", "cases": len(cases),
                                               "note": "each case: {standard symptom name: 1 有 / 0 没有 / 2 不确定}; "
                                                       "diagnoses[i] is case i's diagnosis label"},
                                      "cases": cases, "diagnoses": diagnoses, "exams": exams}),
                       encoding="utf-8")                                   # one case per line (app/jsonfmt.py)

    tr = [s for did, dv in train.items() for s in question_samples(did, dv)]
    random.Random(2026).shuffle(tr)
    dv_samples = [s for did, dv in dev.items() for s in question_samples(did, dv)]
    random.Random(2026).shuffle(dv_samples)
    (SFT / "train.json").write_text(json.dumps([alpaca(s) for s in tr], ensure_ascii=False, indent=0), encoding="utf-8")
    (SFT / "valid.json").write_text(json.dumps([alpaca(s) for s in dv_samples[:300]], ensure_ascii=False, indent=0),
                                    encoding="utf-8")
    info = {name: {"file_name": f"{split}.json", "columns": {"prompt": "instruction", "query": "input", "response": "output"}}
            for name, split in (("inquiry_train", "train"), ("inquiry_valid", "valid"))}
    (SFT / "dataset_info.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")

    stats = {"kb_cases": len(cases), "question_samples_train": len(tr), "question_samples_dev": len(dv_samples)}
    for split, data in (("dev", dev), ("test", test)):
        eps = [episode(did, dv) for did, dv in data.items()]
        with open(EVAL / f"episodes_{split}.jsonl", "w", encoding="utf-8") as f:
            for e in eps:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")
        nq = [s for did, dv in data.items() for s in question_samples(did, dv)]
        with open(EVAL / f"nextq_{split}.jsonl", "w", encoding="utf-8") as f:
            for s in nq:
                f.write(json.dumps(s, ensure_ascii=False) + "\n")
        stats[split] = {"episodes": len(eps), "with_target": sum(1 for e in eps if e["target"]),
                        "explicit_median": statistics.median(len(e["explicit"]) for e in eps),
                        "target_median": statistics.median(len(e["target"]) for e in eps),
                        "target_positive_median": statistics.median(sum(v == "1" for v in e["target"].values()) for e in eps),
                        "nextq_samples": len(nq)}
    stats["askable_vocab"] = len(ASKABLE)
    (EVAL / "data_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(stats, ensure_ascii=False, indent=1))
    print("example:", json.dumps(alpaca(tr[0]), ensure_ascii=False))


if __name__ == "__main__":
    main()
