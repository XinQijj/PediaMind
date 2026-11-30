"""Data-driven follow-up questions for A1, learned from what doctors actually asked in IMCS-21.

training/build_question_checklist.py counts, over the 2,472 training consultations, how often a doctor
asked about symptom S (dialogue act Request-Symptom) when the parent's own description mentioned
symptom C. The table is stored in imcs_checklist.json next to this file. At run time A1 takes the
child's known symptoms, looks up what doctors most often ask next, drops what is already known or
covered by the fixed danger-screening questions, and asks the top few in plain words.
"""
import json
from pathlib import Path

TABLE_PATH = Path(__file__).with_name("imcs_checklist.json")

# IMCS-21 standard name -> (question in plain words, app feature set when the answer is "有")
ASK = {
    "咳嗽": ("有没有咳嗽？", "cough"),
    "发热": ("有没有发烧？", "fever"),
    "鼻流涕": ("有没有流鼻涕？", "runny_nose"),
    "痰": ("有没有痰（咳嗽带痰，或嗓子里有痰）？", None),
    "呕吐": ("有没有吐？", "vomiting"),
    "腹泻": ("有没有拉肚子？", "diarrhea"),
    "鼻塞": ("鼻子堵不堵？", "nasal_congestion"),
    "稀便": ("大便是不是比平时稀？", "diarrhea"),
    "喘息": ("呼吸时有没有呼哧呼哧的喘息声？", "wheeze"),
    "腹胀": ("肚子胀不胀？", None),
    "皮疹": ("身上有没有起疹子？", "rash"),
    "喷嚏": ("有没有打喷嚏？", None),
    "嗓子沙哑": ("嗓子哑不哑？", "hoarse"),
    "哭闹": ("是不是比平时更爱哭闹？", None),
    "气喘": ("有没有气喘、喘气费劲？", "wheeze"),
    "水样便": ("大便是不是像水一样？", None),
    "黄疸": ("皮肤或眼白有没有发黄？", "jaundice"),
    "痰鸣音": ("喉咙里有没有呼噜呼噜的痰声？", None),
    "脓血便": ("大便里有没有脓或血？", "bloody_stool"),
    "大便粘液": ("大便里有没有像鼻涕一样的黏液？", None),
    "腹痛": ("有没有说肚子疼，或一阵阵地哭闹？", "abdominal_pain"),
    "干咳": ("是不是干咳、没有痰？", None),
    "出汗": ("出汗多不多？", None),
    "恶心": ("有没有恶心、想吐？", None),
    "口腔溃疡": ("嘴里有没有溃疡或小白点？", None),
    "便秘": ("大便是不是干硬、几天才一次？", "constipation"),
    "绿便": ("大便是不是发绿？", None),
    "头痛": ("有没有说头疼？", "headache"),
    "疱疹": ("手、脚或嘴里有没有小水疱？", "rash_blisters"),
    "咽喉不适": ("有没有说嗓子疼或不舒服？", "sore_throat"),
    "大便酸臭": ("大便是不是特别酸臭？", None),
    "粥样便": ("大便是不是糊糊状的？", None),
    "四肢厥冷": ("手脚是不是冰凉？", "cold_sweat"),
    "血便": ("大便有没有带血？", "bloody_stool"),
    "喘憋": ("有没有憋气、喘不上气？", "breathing_difficulty"),
    "湿疹": ("有没有湿疹？", "rash"),
    "蛋花汤样便": ("大便是不是像蛋花汤一样？", None),
    "呛奶": ("喂奶时有没有呛奶？", None),
    "抽搐": ("这次生病有没有抽搐（抽风、两眼上翻）？", "seizure"),
    "口周发青": ("嘴唇周围有没有发青发紫？", "cyanosis"),
    "烦躁": ("是不是烦躁、睡不安稳？", None),
    "盗汗": ("睡着后出汗多不多？", None),
}

# Parent-reported variants counted as the same chief complaint (statistics and look-up)
CHIEF_GROUP = {"高热": "发热", "低热": "发热", "中等度热": "发热", "超高热": "发热",
               "干咳": "咳嗽", "咳痰": "咳嗽", "稀便": "腹泻", "水样便": "腹泻", "气喘": "喘息"}

# app feature -> IMCS-21 chief complaint
FEATURE2CHIEF = {"fever": "发热", "cough": "咳嗽", "runny_nose": "鼻流涕", "nasal_congestion": "鼻塞",
                 "diarrhea": "腹泻", "vomiting": "呕吐", "constipation": "便秘", "jaundice": "黄疸",
                 "wheeze": "喘息", "rash": "皮疹", "rash_blisters": "疱疹", "abdominal_pain": "腹痛",
                 "hoarse": "嗓子沙哑", "sore_throat": "咽喉不适", "headache": "头痛", "abnormal_cry": "哭闹",
                 "bloody_stool": "血便"}

# features the fixed A1 bank already screens for (spirit, feeding, breathing, urine, rash blanching ...)
COVERED_BY_BANK = {"breathing_difficulty", "fast_breathing", "low_urine", "drowsy_unrousable", "poor_feeding",
                   "cannot_drink", "dehydration_signs", "startle_tremor"}

MIN_CHIEF_N = 20          # use a chief complaint's own statistics only if it was seen this often
MIN_RATE = 0.08           # do not ask something doctors asked in fewer than 8 % of such cases

_table = None


def table() -> dict:
    global _table
    if _table is None:
        try:
            _table = json.loads(TABLE_PATH.read_text(encoding="utf-8"))
        except OSError:
            _table = {"chief": {}, "global": {}, "meta": {}}
    return _table


def rank(chiefs, exclude=(), k=3, min_rate=MIN_RATE):
    """Top-k IMCS-21 symptoms doctors ask about next, for the given chief complaints.

    Returns [(symptom, ask_rate, chief_it_came_from)], best first. A symptom's score is its highest
    ask rate over the chief complaints present; complaints with too few cases use the global rates."""
    t = table()
    chiefs = [CHIEF_GROUP.get(c, c) for c in chiefs]
    usable = [c for c in dict.fromkeys(chiefs) if t["chief"].get(c, {}).get("n", 0) >= MIN_CHIEF_N]
    excl = set(exclude) | set(chiefs)
    best = {}
    sources = [(c, t["chief"][c]["ask"]) for c in usable] or [("全部问诊", t["global"].get("ask", {}))]
    for c, rates in sources:
        for s, r in rates.items():
            if s in excl or CHIEF_GROUP.get(s, s) in excl or s not in ASK:
                continue
            if r >= min_rate and r > best.get(s, (0, ""))[0]:
                best[s] = (r, c)
    out = sorted(best.items(), key=lambda kv: -kv[1][0])[:k]
    return [(s, r, c) for s, (r, c) in out]


def plan_for(features: dict, k=3):
    """A1 follow-up plan for the current answers: [(symptom, question, feature, ask_rate, chief)]."""
    chiefs = [c for f, c in FEATURE2CHIEF.items() if features.get(f)]
    if not chiefs:
        return []
    known = {c for f, c in FEATURE2CHIEF.items() if f in features}
    skip = {s for s, (_, feat) in ASK.items() if feat and (feat in features or feat in COVERED_BY_BANK)}
    out = []
    for s, r, c in rank(chiefs, exclude=known | skip, k=k):
        q, feat = ASK[s]
        out.append((s, q, feat, r, c))
    return out
