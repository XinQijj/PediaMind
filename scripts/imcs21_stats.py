"""Descriptive statistics of IMCS-21 used to ground the pre-consultation redesign.

Usage: python -I scripts/imcs21_stats.py data/raw/imcs21 data/derived/imcs21_stats.json
"""
import collections
import json
import re
import statistics
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
RAW, OUT = sys.argv[1], sys.argv[2]

AGE = re.compile(r"(\d+|[一二两三四五六七八九十半]+)\s*(个月|月龄|月大|岁|周岁|天|周)|新生儿|满月")
# Keyword proxies for danger signs (WHO IMCI general danger signs / NICE NG143 red features). Not a clinical label.
RED_FLAGS = {
    "抽搐/惊厥": r"抽搐|惊厥|抽风",
    "精神差/嗜睡": r"精神差|精神不好|精神萎靡|嗜睡|昏睡|叫不醒|反应差",
    "呼吸困难/气促": r"呼吸困难|气促|气喘|喘憋|呼吸急促|三凹|鼻翼扇动",
    "拒奶/不能进食": r"拒奶|不吃奶|吃不进|喂不进|不能吃|不肯吃",
    "尿少/脱水": r"尿少|没有尿|无尿|尿量少|眼窝凹陷|脱水",
    "频繁呕吐": r"吐了好几次|频繁呕吐|反复呕吐|喷射",
    "血便": r"血便|便血|大便带血|大便有血",
    "高热≥39": r"(39|40|41)(\.\d)?\s*(度|℃|°)|高烧|高热",
}
URGENT = re.compile(r"及时就医|尽快就医|立即就医|马上就医|急诊|去医院|到医院|就诊")


NEG = re.compile(r"[没无不未否]")


def affirmed(rx, text):
    """True if the pattern occurs at least once without a negation word in the 3 preceding characters."""
    return any(not NEG.search(text[max(0, m.start() - 3):m.start()]) for m in re.finditer(rx, text))


def load(split):
    return json.load(open(f"{RAW}/{split}.json", encoding="utf-8"))


def text_of(rec, who=None):
    return "".join(u["sentence"] for u in rec["dialogue"] if who is None or u["speaker"] == who)


stats = {}
all_recs = {}
for split in ("train", "dev", "test"):
    d = load(split)
    all_recs[split] = d
    stats[split] = {"dialogues": len(d), "has_report": sum(1 for r in d.values() if r.get("report")),
                    "has_implicit": sum(1 for r in d.values() if r.get("implicit_info"))}

recs = [r for d in all_recs.values() for r in d.values()]
utt = [len(r["dialogue"]) for r in recs]
doc_q = [sum(1 for u in r["dialogue"] if u["speaker"] == "医生" and u["dialogue_act"].startswith("Request")) for r in recs]
imp = [len(r["implicit_info"].get("Symptom", {})) for r in recs if r.get("implicit_info")]
exp = [len(r["explicit_info"].get("Symptom", [])) for r in recs if r.get("explicit_info")]
label_ct = collections.Counter(v for r in recs if r.get("implicit_info") for v in r["implicit_info"]["Symptom"].values())
sym_ct = collections.Counter(s for r in recs if r.get("implicit_info") for s in r["implicit_info"]["Symptom"])
acts = collections.Counter(u["dialogue_act"] for r in recs for u in r["dialogue"])
dx = collections.Counter(r["diagnosis"] for r in recs)

age_self = sum(1 for r in recs if AGE.search(r["self_report"]))
age_any = sum(1 for r in recs if AGE.search(r["self_report"] + text_of(r)))

rf = {}
for name, rx in RED_FLAGS.items():
    hit = [r for r in recs if affirmed(rx, r["self_report"] + text_of(r, "患者"))]
    urgent = [r for r in hit if URGENT.search(text_of(r, "医生"))]
    rf[name] = {"dialogues": len(hit), "doctor_said_go_to_hospital": len(urgent)}

# Symptoms confirmed present/absent (label 1/0) that never appear in the opening self-report.
exp_total = sum(len(r["explicit_info"].get("Symptom", [])) for r in recs)
dialogue_only = sum(len({k for k, v in r["implicit_info"].get("Symptom", {}).items() if v in ("0", "1")}
                        - set(r["explicit_info"].get("Symptom", []))) for r in recs)

reports = [rep for r in recs for rep in (r.get("report") or [])]
missing = {f: sum(1 for rep in reports if re.fullmatch(r"(暂缺|不详|无|暂无)。?", rep.get(f, "").strip())) / max(1, len(reports))
           for f in ("主诉", "现病史", "辅助检查", "既往史", "诊断", "建议")}

summary = {
    "splits": stats,
    "total_dialogues": len(recs),
    "diagnosis_distribution": dict(dx.most_common()),
    "utterances_per_dialogue": {"mean": round(statistics.mean(utt), 1), "median": statistics.median(utt)},
    "doctor_request_acts_per_dialogue": {"mean": round(statistics.mean(doc_q), 1), "median": statistics.median(doc_q)},
    "explicit_symptoms_per_dialogue": round(statistics.mean(exp), 2) if exp else None,
    "implicit_symptoms_per_dialogue": round(statistics.mean(imp), 2) if imp else None,
    "implicit_label_counts": dict(label_ct),
    "confirmed_symptoms_only_via_dialogue_pct": round(100 * dialogue_only / (dialogue_only + exp_total), 1),
    "distinct_implicit_symptoms": len(sym_ct),
    "top_implicit_symptoms": dict(sym_ct.most_common(20)),
    "dialogue_acts": dict(acts.most_common()),
    "age_stated_in_self_report_pct": round(100 * age_self / len(recs), 1),
    "age_stated_anywhere_pct": round(100 * age_any / len(recs), 1),
    "red_flag_keyword_hits": rf,
    "report_count": len(reports),
    "report_field_missing_pct": {k: round(100 * v, 1) for k, v in missing.items()},
}
json.dump(summary, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(json.dumps(summary, ensure_ascii=False, indent=1))
