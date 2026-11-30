"""Training sets of growing size for the data-scaling check of the question model (Qwen3-4B + QLoRA).

    python training/prepare_scaling.py

Points (all trained with the same recipe, training/qlora_inquiry.yaml; all scored the original way on the
IMCS-21 test: next-question hit rate and the 200-consultation simulated parent):
  imcs25   question samples of a random 25 % of the IMCS-21 training consultations
  imcs50   ... 50 % (contains imcs25)
  imcs100  all 2,472 training consultations (= the website's question model, data/derived/inquiry_sft/train.json)
  imcs100_meddg   imcs100 + MedDG (Liu et al. 2022; 17,864 春雨医生 digestive-system consultations, mostly adults;
                  data/derived/meddg/*.json read from the authors' pickles without running code)

MedDG has no dialogue acts and no symptom status, so its samples are made with the same rules as IMCS-21's where
possible: a doctor turn that is a question (？/吗/有没有/是否 ...) and names an askable symptom not yet discussed
is a sample ("症状：X\n问题：<the doctor's sentence>"); its status comes from the patient's next reply
(没/不/无 -> 没有, 不知道/不清楚 -> 不确定, else 有); symptoms the patient mentions are 有 unless the sentence is
negated. MedDG symptom names are mapped to IMCS-21 standard names (same name, or the synonyms in MEDDG_MAP).
CMDD (EMNLP 2019) was checked and NOT used: 2,038 of its 2,067 dialogues are IMCS-21 dialogues (same ids,
408 of them in the IMCS-21 test split).
Output: data/derived/inquiry_sft_scaling/{imcs25,imcs50,imcs100,imcs100_meddg,valid}.json + dataset_info.json
"""
import json
import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "training"))
from app.knowledge.inquiry import ASKABLE, canon  # noqa: E402
from prepare_inquiry import alpaca, load, question_samples  # noqa: E402

OUT = ROOT / "data" / "derived" / "inquiry_sft_scaling"
MEDDG = ROOT / "data" / "derived" / "meddg"
MEDDG_MAP = {"反流": "反胃", "打嗝": "呃逆", "便血": "血便", "排气": "屁", "肠鸣": "肠鸣音", "肛周疼痛": "肛门疼痛",
             "焦躁": "烦躁", "有痰": "痰", "粘便": "大便粘液", "咽部痛": "咽喉痛", "体重下降": "体重减轻", "尿频": "尿频尿急",
             "尿急": "尿频尿急", "气促": "呼吸急促", "精神不振": "精神软", "胃痛": "腹痛", "胃肠不适": "腹部不适"}
QUESTION = re.compile(r"[？?]|吗|么|有没有|有无|是否|会不会|是不是|多久|几次|怎么样")
NEG_START = re.compile(r"^[，,。\s]*(没|不|无|否|也没|都没|并没)")
UNSURE = re.compile(r"不知道|不清楚|不确定|说不好|不太清楚")


def meddg_name(s):
    s = MEDDG_MAP.get(s, s)
    c = canon(s)
    return c if c in ASKABLE else None


def meddg_samples(dialogue, did):
    pre = []
    for u in dialogue:
        if u["id"] != "Patients":
            break
        pre.append(u)
    self_report = "".join(u["Sentence"].strip() for u in pre)[:300]
    if not self_report:
        return []
    known = {}
    for u in pre:
        neg = "没有" in u["Sentence"] or NEG_START.search(u["Sentence"])
        for s in filter(None, map(meddg_name, u["Symptom"])):
            known.setdefault(s, "0" if neg else "1")
    out, rest = [], dialogue[len(pre):]
    for i, u in enumerate(rest):
        syms = list(dict.fromkeys(filter(None, map(meddg_name, u["Symptom"]))))
        if u["id"] == "Doctor" and QUESTION.search(u["Sentence"]):
            new = [s for s in syms if s not in known]
            sent = u["Sentence"].strip()
            if new and 2 <= len(sent) <= 80:
                out.append({"id": did, "known": dict(known), "gold": new, "sentence": sent, "self_report": self_report})
            if new:
                reply = next((v["Sentence"] for v in rest[i + 1:i + 3] if v["id"] == "Patients"), "")
                lab = "2" if UNSURE.search(reply) else "0" if NEG_START.search(reply) else "1" if reply else "2"
                for s in new:
                    known[s] = lab
        elif u["id"] == "Patients":
            neg = "没有" in u["Sentence"] or NEG_START.search(u["Sentence"])
            for s in syms:
                known.setdefault(s, "0" if neg else "1")
    return out


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    OUT.mkdir(parents=True, exist_ok=True)
    train = load("train")
    ids = sorted(train)
    random.Random(2026).shuffle(ids)
    sets = {}
    for name, frac in (("imcs25", 0.25), ("imcs50", 0.5), ("imcs100", 1.0)):
        keep = ids[:round(frac * len(ids))]
        sm = [s for did in keep for s in question_samples(did, train[did])]
        random.Random(2026).shuffle(sm)
        sets[name] = [alpaca(s) for s in sm]
    med = []
    for split in ("train", "dev", "test"):            # all of MedDG is training data here: the test is IMCS-21
        for j, dlg in enumerate(json.loads((MEDDG / f"{split}.json").read_text(encoding="utf-8"))):
            med += meddg_samples(dlg, f"meddg-{split}-{j}")
    random.Random(2026).shuffle(med)
    sets["imcs100_meddg"] = sets["imcs100"] + [alpaca(s) for s in med]
    random.Random(2026).shuffle(sets["imcs100_meddg"])
    valid = json.loads((ROOT / "data" / "derived" / "inquiry_sft" / "valid.json").read_text(encoding="utf-8"))
    sets["valid"] = valid
    for name, rows in sets.items():
        (OUT / f"{name}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=0), encoding="utf-8")
    info = {name: {"file_name": f"{name}.json", "columns": {"prompt": "instruction", "query": "input", "response": "output"}}
            for name in sets}
    (OUT / "dataset_info.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    stats = {k: len(v) for k, v in sets.items()}
    stats["meddg_samples"] = len(med)
    stats["meddg_consultations_with_samples"] = len({s["id"] for s in med})
    stats["meddg_gold_top"] = sorted(((g, sum(s["gold"][0] == g for s in med)) for g in {s["gold"][0] for s in med}),
                                     key=lambda x: -x[1])[:15]
    (OUT / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(stats, ensure_ascii=False))
    print("MedDG example:", json.dumps(alpaca(med[0]), ensure_ascii=False))


if __name__ == "__main__":
    main()
