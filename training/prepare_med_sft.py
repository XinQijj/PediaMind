"""Training sets for a Qwen3-4B prescribing model (data-scaling curve), same task as training/train_medication.py.

    python training/prepare_med_sft.py

Task: the parent's words + what the inquiry found out (as the question model sees it) -> the drug classes the
doctor recommended, in the order the doctor first named them ("药类：益生菌、蒙脱石散", or "药类：无").
Labels exactly as train_medication.labels() (Inform-Drug_Recommendation turns + the reports' 建议, 19 classes).
Each IMCS-21 training consultation gives two samples: only the opening words, and after the whole inquiry.
Sets (same consultation subsets as training/prepare_scaling.py):
  imcs25 / imcs50 / imcs100      25 / 50 / 100 % of the IMCS-21 training consultations
  imcs100_meddg                  + MedDG: every consultation whose doctor names a drug class (7,329), plus MedDG
                                 consultations without one so that the share of "无" equals IMCS-21's
  valid                          300 IMCS-21 dev consultations (state after a random part of the inquiry)
Output: data/derived/med_sft_scaling/*.json + dataset_info.json + stats.json
"""
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "training"))
from app.knowledge.inquiry import state_text  # noqa: E402
from app.knowledge.medication_classes import NAMES, classes_in  # noqa: E402
from prepare_inquiry import episode, load  # noqa: E402
from prepare_scaling import MEDDG, NEG_START, UNSURE, QUESTION, meddg_name  # noqa: E402

OUT = ROOT / "data" / "derived" / "med_sft_scaling"
MED_INSTRUCTION = ("你是儿科医生。根据家长自述和问诊了解到的情况，列出这次就诊你会建议的药物类别：只能从下面的类别中选，"
                   "最重要的放在前面，用顿号分隔；不需要用药就写“无”。只输出一行：药类：<类别、类别>\n可选类别："
                   + "、".join(NAMES))


def ordered_labels(dv) -> list:
    """Drug classes in the order the doctor first named them (dialogue first, then the reports' 建议)."""
    seen = []
    texts = [u["sentence"] for u in dv["dialogue"] if u["speaker"] == "医生" and u.get("dialogue_act") == "Inform-Drug_Recommendation"]
    texts += [r.get("建议", "") for r in dv.get("report") or []]
    for t in texts:
        for c in classes_in(t):
            if c not in seen:
                seen.append(c)
    return seen


def target(cls: list) -> str:
    return "药类：" + ("、".join(cls) if cls else "无")


def sample(self_report, known, cls):
    return {"instruction": MED_INSTRUCTION, "input": state_text(self_report, known), "output": target(cls)}


def imcs_samples(did, dv, rng, both=True):
    e, cls = episode(did, dv), ordered_labels(dv)
    full = {**e["explicit"], **e["target"]}
    if both:
        return [sample(e["self_report"], dict(e["explicit"]), cls), sample(e["self_report"], full, cls)]
    hidden = list(e["target"].items())
    part = {**e["explicit"], **dict(rng.sample(hidden, rng.randint(0, len(hidden)) if hidden else 0))}
    return [sample(e["self_report"], part, cls)]


def meddg_case(dialogue):
    """(self report, known symptoms before the doctor's first drug advice, ordered classes) or None."""
    pre = []
    for u in dialogue:
        if u["id"] != "Patients":
            break
        pre.append(u)
    self_report = "".join(u["Sentence"].strip() for u in pre)[:300]
    if not self_report:
        return None
    known, cls = {}, []
    for u in pre:
        neg = "没有" in u["Sentence"] or NEG_START.search(u["Sentence"])
        for s in filter(None, map(meddg_name, u["Symptom"])):
            known.setdefault(s, "0" if neg else "1")
    rest = dialogue[len(pre):]
    snapshot = None
    for i, u in enumerate(rest):
        syms = list(dict.fromkeys(filter(None, map(meddg_name, u["Symptom"]))))
        if u["id"] == "Doctor":
            found = classes_in(u["Sentence"])
            if found and snapshot is None:
                snapshot = dict(known)
            cls += [c for c in found if c not in cls]
            if QUESTION.search(u["Sentence"]):
                new = [s for s in syms if s not in known]
                reply = next((v["Sentence"] for v in rest[i + 1:i + 3] if v["id"] == "Patients"), "")
                lab = "2" if UNSURE.search(reply) else "0" if NEG_START.search(reply) else "1" if reply else "2"
                for s in new:
                    known[s] = lab
        elif u["id"] == "Patients":
            neg = "没有" in u["Sentence"] or NEG_START.search(u["Sentence"])
            for s in syms:
                known.setdefault(s, "0" if neg else "1")
    return self_report, (snapshot if snapshot is not None else known), cls


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    OUT.mkdir(parents=True, exist_ok=True)
    rng = random.Random(2026)
    train, dev = load("train"), load("dev")
    ids = sorted(train)
    random.Random(2026).shuffle(ids)                  # the same subsets as prepare_scaling.py
    sets = {}
    for name, frac in (("imcs25", 0.25), ("imcs50", 0.5), ("imcs100", 1.0)):
        rows = [s for did in ids[:round(frac * len(ids))] for s in imcs_samples(did, train[did], rng)]
        random.Random(2026).shuffle(rows)
        sets[name] = rows
    none_share = sum(r["output"] == "药类：无" for r in sets["imcs100"]) / len(sets["imcs100"])
    withd, without = [], []
    for split in ("train", "dev", "test"):
        for dlg in json.loads((MEDDG / f"{split}.json").read_text(encoding="utf-8")):
            c = meddg_case(dlg)
            if c:
                (withd if c[2] else without).append(sample(*c))
    random.Random(2026).shuffle(without)
    n_none = round(none_share * len(withd) / (1 - none_share))
    med = withd + without[:n_none]
    sets["imcs100_meddg"] = sets["imcs100"] + med
    random.Random(2026).shuffle(sets["imcs100_meddg"])
    dids = sorted(dev)
    random.Random(2026).shuffle(dids)
    sets["valid"] = [s for did in dids[:300] for s in imcs_samples(did, dev[did], rng, both=False)]
    for name, rows in sets.items():
        (OUT / f"{name}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=0), encoding="utf-8")
    info = {n: {"file_name": f"{n}.json", "columns": {"prompt": "instruction", "query": "input", "response": "output"}}
            for n in sets}
    (OUT / "dataset_info.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    stats = {k: len(v) for k, v in sets.items()}
    stats.update({"imcs_none_share": round(none_share, 3), "meddg_with_drug": len(withd), "meddg_none_added": n_none})
    (OUT / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(stats, ensure_ascii=False))
    print(json.dumps(sets["imcs100"][0], ensure_ascii=False)[:600])
    print(json.dumps(med[0], ensure_ascii=False)[-300:])


if __name__ == "__main__":
    main()
