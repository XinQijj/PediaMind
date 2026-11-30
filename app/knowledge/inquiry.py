"""Inquiry policy learned from IMCS-21: which symptom A1 should ask about next (shared by training,
evaluation and the app; stdlib only).

The question this answers is the core of "问诊能力": a parent volunteers about one symptom (IMCS-21
explicit_info, median 1), the doctor uncovers about six more by asking (implicit_info). Given what is
known so far, which symptom is most worth asking next?

Knowledge base (inquiry_kb.json, built from the 2,472 TRAINING consultations only by
training/build_inquiry_kb.py): for every consultation, the symptoms that were discussed and their status.

Policy ("similar consultations"): weight every training consultation by how well it agrees with what is
known about this child (a symptom the child has that the consultation also has -> weight up; one it lacks
-> down), then rank the not-yet-asked symptoms by the weighted share of consultations in which they were
discussed. Every candidate therefore comes with its evidence: "in the N most similar real consultations,
x % discussed this". The parameters were tuned on the dev split (training/eval_inquiry.py).

Only symptoms a parent can observe and answer are asked (ASKABLE); disease names (支气管炎, 病毒感染 ...),
examination findings (啰音 ...) and lab results are never asked, although they help to find similar cases.
"""
import json
import math
import re
from pathlib import Path

KB_PATH = Path(__file__).with_name("inquiry_kb.json")

# Fever grades are one question ("有没有发烧" + the fixed temperature question)
CANON = {"中等度热": "发热", "高热": "发热", "低热": "发热", "超高热": "发热"}

# Symptoms a parent can observe and answer (IMCS-21 standard names). Everything else in the 331-name
# vocabulary is a disease, an infection type, an examination or lab finding, or a vague label.
ASKABLE = set("""
发热 咳嗽 鼻流涕 痰 腹泻 呕吐 稀便 鼻塞 哭闹 喷嚏 黄疸 喘息 精神软 腹胀 皮疹 便秘 水样便 出汗 绿便 干咳 嗓子沙哑 屁
痰鸣音 腹痛 大便粘液 食欲不振 气喘 咳痰 恶心 尿量减少 脓血便 湿疹 干呕 嗜睡 四肢厥冷 抽搐 疱疹 头痛 大便酸臭 口腔溃疡
肠鸣音 咽喉不适 血便 蛋花汤样便 呼吸困难 烦躁 声音嘶哑 咽部不适 腹部不适 惊厥 呼吸急促 寒战 粥样便 口臭 喘憋 呃逆 呛奶
发黄 头晕 糊状便 皮肤黄 黑便 口吐白沫 咳喘 眼发黄 乏力 鼻流血 睡眠障碍 流泪 大便干燥 喘鸣 舌苔厚黄 水泡 肛门红肿 畏寒
盗汗 胸闷 磨牙症 尿痛 血尿 肌肉痉挛 四肢疼痛 体重减轻 脱肛 反胃 打鼾 口唇发绀 胸痛 尿频尿急 流涎 尿量增多 脐周疼痛
出血点 皮屑 硬块 脱发 尿液浑浊 痒 关节疼痛 肌肉酸痛 脚痛 眩晕 腰痛 牙痛 咯血 面色苍白 舌苔发白 舌苔发黑 咽喉痛 泡沫便
紫绀 尿黄 鼻痒 胃胀 肛门疼痛 吞咽困难 巩膜黄染 喷射性呕吐 心悸 口周发青 昏迷 痉挛 血肿 右腿肿胀
""".split())

# Danger signs (WHO IMCI / 国家卫健委儿科分诊标准): asked first whenever they are among the candidates
DANGER = {"抽搐", "惊厥", "嗜睡", "昏迷", "呼吸困难", "喘憋", "口周发青", "口唇发绀", "紫绀", "四肢厥冷", "血便",
          "脓血便", "黑便", "喷射性呕吐", "口吐白沫"}

WORD = {"1": "有", "0": "没有", "2": "不确定"}
LABEL = {"有": "1", "没有": "0", "无": "0", "不确定": "2", "不清楚": "2", "1": "1", "0": "0", "2": "2"}

# Parameters of the similar-consultations policy (tuned on the dev split, see training/eval_inquiry.py)
PARAMS = {"pos_match": 6.0, "pos_miss": 0.05, "neg_conflict": 0.3, "neg_match": 1.5, "unsure_match": 1.5}


def canon(s: str) -> str:
    s = (s or "").strip()
    return CANON.get(s, s)


# ------------------------------------------------------------------ text formats (question model + LLM arms)
ASK_INSTRUCTION = ("你是儿科预问诊医生。根据家长自述和已经了解到的情况，决定下一句要追问的一个症状，并写出问家长的话。"
                   "只输出两行：\n症状：<一个标准症状名>\n问题：<问家长的一句话>")


def known_text(known: dict) -> str:
    """known: {symptom: "1"/"0"/"2"} in the order learned -> 咳嗽（有）；鼻塞（没有）"""
    return "；".join(f"{s}（{WORD.get(l, '不确定')}）" for s, l in known.items()) or "（暂无）"


def state_text(self_report: str, known: dict) -> str:
    rep = re.sub(r"\s+", " ", (self_report or "").strip())[:200] or "（无）"
    return f"家长自述：{rep}\n已了解：{known_text(known)}"


def parse_ask(text: str):
    """'症状：X\\n问题：...' -> (X or None, question or '')."""
    text = (text or "").strip()
    m = re.search(r"症状[:：]\s*([^\n，,。；;（(]+)", text)
    q = re.search(r"问题[:：]\s*(.+)", text)
    return (canon(m.group(1).strip()) if m else None), (q.group(1).strip() if q else "")


# ------------------------------------------------------------------ knowledge base + policy
_kb = None


def kb() -> dict:
    global _kb
    if _kb is None:
        try:
            _kb = json.loads(KB_PATH.read_text(encoding="utf-8"))
        except OSError:
            _kb = {"cases": [], "meta": {}}
    return _kb


def _weight(case: dict, known: dict, p: dict) -> float:
    w = 1.0
    for s, lab in known.items():
        c = case.get(s)
        if lab == "1":
            w *= p["pos_match"] if c == "1" else (1.0 if c is not None else p["pos_miss"])
        elif lab == "0":
            w *= p["neg_conflict"] if c == "1" else (p["neg_match"] if c == "0" else 1.0)
        elif lab == "2" and c is not None:
            w *= p["unsure_match"]
    return w


def rank(known: dict, asked=(), k=5, params=None, cases=None):
    """Next symptoms to ask, best first: [(symptom, share, n_similar)].

    known  {symptom: "1"/"0"/"2"} everything learned so far (standard names, any vocabulary entry)
    asked  symptoms already asked (whatever the answer), never asked again
    share  weighted share of similar training consultations in which the symptom was discussed
    n_similar  effective number of similar consultations behind the estimate (sum w / max w)"""
    p = params or PARAMS
    cases = kb()["cases"] if cases is None else cases
    known = {canon(s): l for s, l in known.items()}
    skip = set(known) | {canon(s) for s in asked}
    tot, wmax, score = 0.0, 0.0, {}
    for case in cases:
        w = _weight(case, known, p)
        if w <= 0:
            continue
        tot += w
        wmax = max(wmax, w)
        for s in case:
            if s in ASKABLE and s not in skip:
                score[s] = score.get(s, 0.0) + w
    if tot <= 0:
        return []
    n_eff = tot / wmax if wmax else 0
    out = sorted(score.items(), key=lambda kv: (-kv[1], kv[0]))[:k]
    return [(s, v / tot, n_eff) for s, v in out]


def candidates(known: dict, asked=(), k=5, exclude=(), danger_min=0.10):
    """rank() plus the danger-sign rule: a danger sign discussed in at least danger_min of the similar
    consultations goes first, ahead of more common but harmless symptoms."""
    excl = {canon(s) for s in exclude}
    pool = [c for c in rank(known, asked=asked, k=2 * k + len(excl)) if c[0] not in excl]
    danger = [c for c in pool if c[0] in DANGER and c[1] >= danger_min]
    rest = [c for c in pool if c not in danger]
    return (danger + rest)[:k]



# ------------------------------------------------------------------ website side (A1 follow-ups)
# app feature (symptom_form.LABELS) -> (IMCS-21 standard name, status)
FEATURE_IMCS = {
    "fever": ("发热", "1"), "rigors": ("寒战", "1"), "low_energy": ("精神软", "1"), "drowsy_unrousable": ("嗜睡", "1"),
    "abnormal_cry": ("哭闹", "1"), "poor_feeding": ("食欲不振", "1"), "pale_grey": ("面色苍白", "1"),
    "cold_sweat": ("四肢厥冷", "1"), "seizure": ("抽搐", "1"), "headache": ("头痛", "1"), "cough": ("咳嗽", "1"),
    "wheeze": ("喘息", "1"), "fast_breathing": ("呼吸急促", "1"), "breathing_difficulty": ("呼吸困难", "1"),
    "cyanosis": ("口周发青", "1"), "runny_nose": ("鼻流涕", "1"), "nasal_congestion": ("鼻塞", "1"),
    "sore_throat": ("咽喉不适", "1"), "hoarse": ("嗓子沙哑", "1"), "vomiting": ("呕吐", "1"),
    "projectile": ("喷射性呕吐", "1"), "diarrhea": ("腹泻", "1"), "bloody_stool": ("血便", "1"),
    "currant_jelly": ("黑便", "1"), "abdominal_pain": ("腹痛", "1"), "severe_abd_pain": ("腹痛", "1"),
    "constipation": ("便秘", "1"), "low_urine": ("尿量减少", "1"), "dysuria": ("尿痛", "1"), "rash": ("皮疹", "1"),
    "rash_nonblanching": ("出血点", "1"), "rash_blisters": ("疱疹", "1"), "itching": ("痒", "1"),
    "jaundice": ("黄疸", "1"),
    # answers of the fixed danger-screening questions that rule a symptom out
    "spirit_ok": ("精神软", "0"), "feeding_ok": ("食欲不振", "0"), "breath_ok": ("呼吸困难", "0"),
    "urine_ok": ("尿量减少", "0"), "rash_blanch_ok": ("出血点", "0"),
}
# symptoms the fixed A1 questions already cover (精神 / 进食 / 呼吸 / 尿量 / 大便带血): never a follow-up
BANK_COVERED = {"精神软", "嗜睡", "食欲不振", "呼吸困难", "呼吸急促", "喘憋", "尿量减少", "血便", "脓血便", "出血点"}

# IMCS-21 name -> app feature set when the parent answers 有 (danger signs first)
IMCS_FEATURE = {"抽搐": "seizure", "惊厥": "seizure", "嗜睡": "drowsy_unrousable", "昏迷": "drowsy_unrousable",
                "呼吸困难": "breathing_difficulty", "喘憋": "breathing_difficulty", "呼吸急促": "fast_breathing",
                "口周发青": "cyanosis", "口唇发绀": "cyanosis", "紫绀": "cyanosis", "四肢厥冷": "cold_sweat",
                "血便": "bloody_stool", "脓血便": "bloody_stool", "黑便": "currant_jelly", "喷射性呕吐": "projectile",
                "尿量减少": "low_urine", "食欲不振": "poor_feeding", "精神软": "low_energy", "面色苍白": "pale_grey",
                "发热": "fever", "咳嗽": "cough", "干咳": "cough", "咳痰": "cough", "喘息": "wheeze", "气喘": "wheeze",
                "咳喘": "wheeze", "喘鸣": "wheeze", "鼻流涕": "runny_nose", "鼻塞": "nasal_congestion",
                "咽喉不适": "sore_throat", "咽部不适": "sore_throat", "咽喉痛": "sore_throat", "嗓子沙哑": "hoarse",
                "声音嘶哑": "hoarse", "呕吐": "vomiting", "腹泻": "diarrhea", "稀便": "diarrhea", "水样便": "diarrhea",
                "蛋花汤样便": "diarrhea", "腹痛": "abdominal_pain", "便秘": "constipation", "皮疹": "rash",
                "湿疹": "rash", "疱疹": "rash_blisters", "水泡": "rash_blisters", "黄疸": "jaundice", "皮肤黄": "jaundice",
                "眼发黄": "jaundice", "巩膜黄染": "jaundice", "发黄": "jaundice", "头痛": "headache", "寒战": "rigors",
                "哭闹": "abnormal_cry", "尿痛": "dysuria", "尿频尿急": "dysuria", "痒": "itching"}

# plain-language questions for the askable symptoms (A1 asks a parent, not a doctor)
PHRASE = {
    "发热": "有没有发烧？", "咳嗽": "有没有咳嗽？", "鼻流涕": "有没有流鼻涕？", "痰": "有没有痰（咳嗽带痰，或嗓子里有痰）？",
    "腹泻": "有没有拉肚子？", "呕吐": "有没有吐？", "稀便": "大便是不是比平时稀？", "鼻塞": "鼻子堵不堵？",
    "哭闹": "是不是比平时更爱哭闹？", "喷嚏": "有没有打喷嚏？", "黄疸": "皮肤或眼白有没有发黄？",
    "喘息": "呼吸时有没有呼哧呼哧的喘息声？", "腹胀": "肚子胀不胀？", "皮疹": "身上有没有起疹子？",
    "便秘": "大便是不是干硬、几天才一次？", "水样便": "大便是不是像水一样？", "出汗": "出汗多不多？",
    "绿便": "大便是不是发绿？", "干咳": "是不是干咳、没有痰？", "嗓子沙哑": "嗓子哑不哑？", "屁": "放屁是不是比平时多？",
    "痰鸣音": "喉咙里有没有呼噜呼噜的痰声？", "腹痛": "有没有说肚子疼，或一阵阵地哭闹？",
    "大便粘液": "大便里有没有像鼻涕一样的黏液？", "气喘": "有没有气喘、喘气费劲？", "咳痰": "咳嗽时能不能咳出痰？",
    "恶心": "有没有恶心、想吐？", "湿疹": "有没有湿疹？", "干呕": "有没有干呕（想吐但吐不出来）？",
    "四肢厥冷": "手脚是不是冰凉？", "抽搐": "这次生病有没有抽搐（抽风、两眼上翻）？", "疱疹": "手、脚或嘴里有没有小水疱？",
    "头痛": "有没有说头疼？", "大便酸臭": "大便是不是特别酸臭？", "口腔溃疡": "嘴里有没有溃疡或小白点？",
    "肠鸣音": "肚子里是不是总咕噜咕噜响？", "咽喉不适": "有没有说嗓子疼或不舒服？", "蛋花汤样便": "大便是不是像蛋花汤一样？",
    "烦躁": "是不是烦躁、睡不安稳？", "声音嘶哑": "声音是不是哑了？", "咽部不适": "有没有说嗓子不舒服？",
    "腹部不适": "有没有说肚子不舒服？", "惊厥": "有没有抽风、手脚抽动？", "寒战": "有没有发冷、打寒战？",
    "粥样便": "大便是不是糊糊状的？", "口臭": "嘴里有没有明显的异味？", "呃逆": "有没有一直打嗝？",
    "呛奶": "喂奶时有没有呛奶？", "发黄": "皮肤有没有发黄？", "头晕": "有没有说头晕？", "糊状便": "大便是不是糊状的？",
    "皮肤黄": "皮肤有没有发黄？", "黑便": "大便有没有发黑？", "口吐白沫": "有没有口吐白沫？", "咳喘": "咳嗽时有没有喘？",
    "眼发黄": "眼白有没有发黄？", "乏力": "是不是没力气、懒得动？", "鼻流血": "有没有流鼻血？",
    "睡眠障碍": "睡觉是不是不踏实、总醒？", "流泪": "有没有总流眼泪？", "大便干燥": "大便干不干？",
    "喘鸣": "呼吸时有没有像吹哨一样的声音？", "口周发青": "嘴唇周围有没有发青发紫？", "盗汗": "睡着后出汗多不多？",
    "喷射性呕吐": "吐的时候是不是喷出来的？", "面色苍白": "脸色是不是发白？", "痒": "有没有总想挠、发痒？",
}


def phrase(symptom: str) -> str:
    return PHRASE.get(symptom) or f"孩子有没有“{symptom}”的情况？"


def known_from_features(features: dict) -> dict:
    """What the app already knows, as IMCS-21 names (positive answers win over negative ones)."""
    known = {}
    for f, v in (features or {}).items():
        if f in FEATURE_IMCS and v not in (None, False, ""):
            s, lab = FEATURE_IMCS[f]
            if lab == "1" or s not in known:
                known[s] = lab
    return known


# ------------------------------------------------------------------ diagnosis (after the follow-ups)
# IMCS-21 labels every consultation with one of these 10 pediatric diagnoses
DISEASES = ["小儿支气管炎", "小儿发热", "小儿腹泻", "上呼吸道感染", "小儿消化不良", "小儿感冒", "小儿咳嗽", "新生儿黄疸",
            "小儿便秘", "小儿支气管肺炎"]
# plain-language names for parents
DISEASE_PLAIN = {"小儿支气管炎": "支气管炎", "小儿发热": "发热（原因待查）", "小儿腹泻": "腹泻", "上呼吸道感染": "上呼吸道感染",
                 "小儿消化不良": "消化不良", "小儿感冒": "感冒", "小儿咳嗽": "咳嗽（原因待查）", "新生儿黄疸": "新生儿黄疸",
                 "小儿便秘": "便秘", "小儿支气管肺炎": "支气管肺炎"}


def diag_class(text: str):
    """Free-text diagnosis (a doctor's or a model's) -> one of the 10 IMCS-21 classes, or None."""
    t = text or ""
    for keys, d in ((("支气管肺炎", "肺炎"), "小儿支气管肺炎"), (("支气管炎",), "小儿支气管炎"),
                    (("上呼吸道感染", "上感", "呼吸道感染"), "上呼吸道感染"), (("感冒",), "小儿感冒"),
                    (("消化不良",), "小儿消化不良"), (("腹泻", "肠炎"), "小儿腹泻"), (("便秘",), "小儿便秘"),
                    (("黄疸",), "新生儿黄疸"), (("咳嗽",), "小儿咳嗽"), (("发热", "发烧"), "小儿发热")):
        if any(k in t for k in keys):
            return d
    return None


_disease_stats = None


def _dstats():
    """Per disease: number of cases and how often each symptom is present (for the evidence lines)."""
    global _disease_stats
    if _disease_stats is None:
        k = kb()
        n, pos, allpos = {}, {}, {}
        for case, d in zip(k.get("cases", []), k.get("diagnoses", [])):
            n[d] = n.get(d, 0) + 1
            for s, lab in case.items():
                if lab == "1":
                    pos.setdefault(d, {})[s] = pos.setdefault(d, {}).get(s, 0) + 1
                    allpos[s] = allpos.get(s, 0) + 1
        _disease_stats = {"n": n, "pos": pos, "allpos": allpos, "total": sum(n.values())}
    return _disease_stats


def diagnose(known: dict, k=3, params=None):
    """Differential diagnosis from the similar training consultations.

    Returns {"top": [{"disease", "plain", "p", "for": [..], "against": [..]}], "n_similar": float, "covered": bool}.
    p = weighted share of similar consultations with that diagnosis. "for" = known symptoms the child has that are
    much more common in that disease than overall; "against" = symptoms the child does not have that are common in it.
    covered = False when nothing the child has appears in the knowledge base (outside the 10 diseases' range)."""
    p_ = params or PARAMS
    kb_ = kb()
    cases, diags = kb_.get("cases", []), kb_.get("diagnoses", [])
    known = {canon(s): l for s, l in known.items()}
    allpos = _dstats()["allpos"]
    covered = any(l == "1" and s in allpos for s, l in known.items())
    score, tot, wmax = {}, 0.0, 0.0
    for case, d in zip(cases, diags):
        w = _weight(case, known, p_)
        score[d] = score.get(d, 0.0) + w
        tot += w
        wmax = max(wmax, w)
    if tot <= 0:
        return {"top": [], "n_similar": 0, "covered": False}
    top = [{"disease": d, "plain": DISEASE_PLAIN.get(d, d), "p": v / tot, **evidence(d, known)}
           for d, v in sorted(score.items(), key=lambda kv: -kv[1])[:k]]
    return {"top": top, "n_similar": tot / wmax if wmax else 0, "covered": covered}


def covered(known: dict) -> bool:
    """True when something the child HAS appears in the knowledge base (inside the 10 diseases' range)."""
    allpos = _dstats()["allpos"]
    return any(l == "1" and canon(s) in allpos for s, l in known.items())


def evidence(d: str, known: dict) -> dict:
    """Why disease d fits or not, from the training consultations with that diagnosis:
    for = symptoms the child has that are common in d and clearly more common there than overall;
    against = symptoms the child does not have that are common in d; exams = what doctors mentioned checking."""
    st, known = _dstats(), {canon(s): l for s, l in known.items()}
    nd, pd, allpos = st["n"].get(d, 1), st["pos"].get(d, {}), st["allpos"]
    share = lambda s: pd.get(s, 0) / nd  # noqa: E731
    lift = lambda s: share(s) / max(1e-9, allpos.get(s, 0) / st["total"])  # noqa: E731
    fo = sorted([s for s, l in known.items() if l == "1" and share(s) >= 0.2 and lift(s) >= 1.2], key=lambda s: -lift(s))[:3]
    ag = sorted([s for s, l in known.items() if l == "0" and share(s) >= 0.3], key=lambda s: -share(s))[:2]
    return {"for": [[s, round(share(s), 2)] for s in fo], "against": [[s, round(share(s), 2)] for s in ag],
            "exams": kb().get("exams", {}).get(d, []), "cases": nd}


# ------------------------------------------------------------------ diagnosis classifier (training/train_diagnosis.py)
DX_MODEL_PATH = Path(__file__).with_name("diagnosis_model.json")
_PUNCT = re.compile(r"[\s，。,.!！?？、；;：:“”\"'（）()…~～\-—]")
_dx = None


def text_features(text: str) -> list:
    """Character 1- and 2-grams of the parent's own words (numbers folded to 0: "3个月" -> "0个月")."""
    t = _PUNCT.sub("", re.sub(r"\d+(?:\.\d+)?", "0", text or ""))[:200]
    return sorted({"t:" + c for c in t} | {"t:" + t[i:i + 2] for i in range(len(t) - 1)})


def dx_model():
    global _dx
    if _dx is None:
        try:
            _dx = json.loads(DX_MODEL_PATH.read_text(encoding="utf-8"))
        except OSError:
            _dx = {}
    return _dx


def classify(known: dict, text: str):
    """Probabilities of the 10 diagnoses from the trained classifier, or None when it is not available."""
    m = dx_model()
    if not m.get("w"):
        return None
    z = list(m["bias"])
    for f in [f"s:{canon(s)}={l}" for s, l in known.items()] + text_features(text):
        w = m["w"].get(f)
        if w:
            z = [a + b for a, b in zip(z, w)]
    mx = max(z)
    e = [math.exp(v - mx) for v in z]
    tot = sum(e)
    return {d: v / tot for d, v in zip(m["meta"]["classes"], e)}


# ------------------------------------------------------------------ clinical diagnosis (what the website shows)
# The 10 classes as a doctor writes them. 上呼吸道感染 and 小儿感冒 are one clinical entity (their probabilities add up).
CLINICAL = {"小儿支气管炎": "急性支气管炎", "小儿发热": "发热待查", "小儿腹泻": "小儿急性腹泻病",
            "上呼吸道感染": "急性上呼吸道感染", "小儿感冒": "急性上呼吸道感染", "小儿消化不良": "功能性消化不良",
            "小儿咳嗽": "急性咳嗽", "新生儿黄疸": "新生儿黄疸", "小儿便秘": "功能性便秘", "小儿支气管肺炎": "支气管肺炎"}
SYSTEM = {"小儿支气管炎": "呼吸", "上呼吸道感染": "呼吸", "小儿感冒": "呼吸", "小儿咳嗽": "呼吸", "小儿支气管肺炎": "呼吸",
          "小儿发热": "发热", "小儿腹泻": "消化", "小儿消化不良": "消化", "小儿便秘": "消化", "新生儿黄疸": "黄疸"}
# symptom-level labels: never listed as a competing (differential) diagnosis, only as the primary or a second problem
SYMPTOM_LEVEL = {"小儿发热", "小儿咳嗽"}
# a disease of another organ system is listed as a second diagnosis only when one of these is present
KEY_SYMPTOMS = {"小儿便秘": ("便秘", "大便干燥"), "小儿腹泻": ("腹泻", "稀便", "水样便", "蛋花汤样便"),
                "小儿消化不良": ("消化不良", "腹胀", "大便酸臭"), "新生儿黄疸": ("黄疸", "发黄", "皮肤黄", "眼发黄"),
                "上呼吸道感染": ("鼻流涕", "鼻塞", "喷嚏", "咽喉不适"), "小儿感冒": ("鼻流涕", "鼻塞", "喷嚏"),
                "小儿支气管炎": ("咳嗽",), "小儿咳嗽": ("咳嗽",), "小儿支气管肺炎": ("咳嗽",), "小儿发热": ("发热",)}
RESP_SIGNS = ("咳嗽", "鼻流涕", "鼻塞", "喷嚏", "痰", "咽喉不适")
SHOW = {"鼻流涕": "流涕", "痰": "咳痰", "屁": "排气多", "精神软": "精神差"}
EXAM_WHY = {"血常规": "看白细胞和中性粒细胞，区分病毒感染还是细菌感染", "胸片": "排除肺炎",
            "肺部听诊": "听有没有湿啰音或喘鸣音", "大便常规": "看有没有红细胞、白细胞，区分感染性和非感染性腹泻",
            "胆红素（黄疸值）": "测黄疸程度，判断是否需要照蓝光"}


def show(s: str) -> str:
    return SHOW.get(s, s)


def _same_problem(a: str, b: str) -> bool:
    """True when two diagnoses explain the same complaint (they compete) rather than two separate problems."""
    sa, sb = SYSTEM[a], SYSTEM[b]
    return sa == sb or {sa, sb} == {"呼吸", "发热"} or {a, b} == {"小儿发热", "小儿腹泻"}


def _profile(d: str):
    st = _dstats()
    nd, pd = st["n"].get(d, 1), st["pos"].get(d, {})
    share = lambda s: pd.get(s, 0) / nd  # noqa: E731
    lift = lambda s: share(s) / max(1e-9, st["allpos"].get(s, 0) / st["total"])  # noqa: E731
    return pd, share, lift


def typical(d: str, known: dict) -> list:
    """Symptoms the child has that are typical of d (common in d and clearly more common there than overall)."""
    _, share, lift = _profile(d)
    return sorted([s for s, l in known.items() if l == "1" and share(s) >= 0.2 and lift(s) >= 1.2], key=lambda s: -lift(s))


def diff_reason(d: str, known: dict) -> str:
    """Why a competing diagnosis is less likely now, and what would make a doctor reconsider it."""
    pd, share, lift = _profile(d)
    no = sorted([s for s, l in known.items() if l == "0" and share(s) >= 0.15 and lift(s) >= 1.2], key=lambda s: -share(s))[:2]
    watch = sorted([s for s in pd if s in ASKABLE and s not in known and s not in DANGER and share(s) >= 0.1 and lift(s) >= 1.5],
                   key=lambda s: -share(s) * lift(s))[:2]
    exam = next((e for e, sh in kb().get("exams", {}).get(d, []) if sh >= 0.3), None)
    parts = []
    if no:
        parts.append(f"孩子没有{'、'.join(map(show, no))}，暂不支持")
    if watch:
        parts.append(f"如果出现{'、'.join(map(show, watch))}，需要重新考虑")
    if exam:
        parts.append(f"可通过{exam}鉴别")
    return "；".join(parts) or "目前表现不典型，需医生查体后排除"


def exams(d: str, min_share=0.1) -> list:
    return [{"name": e, "why": EXAM_WHY.get(e, "")} for e, sh in kb().get("exams", {}).get(d, []) if sh >= min_share]


# checked on the dev split (training/eval_clinical_dx.py): merging 上感 + 感冒 lowered accuracy by 1.5 points, so it is off;
# the two clinical rules (the primary needs a typical symptom; 发热 / 咳嗽 give way to the specific disease whose typical
# picture is there) are within 0.1 point of the best variant on dev and make the diagnosis read like a doctor's
CLINICAL_RULES = {"merge": False, "need_support": True, "prefer_specific": 0.7}


def clinical(probs: dict, known: dict, cough_days=None, rules=None) -> dict:
    """The diagnosis as a doctor writes it, from the classifier's probabilities of the 10 classes.

    primary      = the most likely clinical entity (merge: 上呼吸道感染 + 小儿感冒 add up); with need_support it must
                   have a typical symptom the child has, unless nothing at least half as likely does;
    others       = at most one more diagnosis of another organ system whose key symptom the child has (发热 + 便秘);
    differential = up to 3 competing diagnoses for the same complaint, each with why it is less likely now.
    Every entry keeps the class behind it ("disease") and its probability ("p") for evaluation and logs."""
    r = {**CLINICAL_RULES, **(rules or {})}
    known = {canon(s): l for s, l in known.items()}
    P, rep = {}, {}
    for d, p in probs.items():
        n = CLINICAL.get(d, d) if r["merge"] else d
        P[n] = P.get(n, 0.0) + p
        if n not in rep or probs[rep[n]] < p:
            rep[n] = d
    ranked = sorted(P, key=lambda n: -P[n])
    first = ranked[0]
    if r["need_support"] and not typical(rep[first], known):
        first = next((n for n in ranked[1:4] if P[n] >= 0.5 * P[ranked[0]] and typical(rep[n], known)), first)
    if r.get("prefer_specific") and rep[first] in SYMPTOM_LEVEL:
        # 发热 / 咳嗽 is a symptom; a doctor names the disease when its typical picture is there (发热 + 流涕 + 鼻塞 -> 上感)
        t0 = len(typical(rep[first], known))
        first = next((n for n in ranked[1:4] if rep[n] not in SYMPTOM_LEVEL and _same_problem(rep[first], rep[n])
                      and P[n] >= r["prefer_specific"] * P[first] and len(typical(rep[n], known)) >= max(2, t0 + 1)), first)
    ranked.remove(first)
    ranked.insert(0, first)
    d0 = rep[first]
    has = lambda d: any(known.get(s) == "1" for s in KEY_SYMPTOMS.get(d, ()))  # noqa: E731
    others, diff, used = [], [], {CLINICAL[d0]}
    for n in ranked[1:]:
        d = rep[n]
        if CLINICAL[d] in used:                   # 上呼吸道感染 / 小儿感冒 when they are not merged
            continue
        if _same_problem(d0, d):
            if len(diff) < 3 and P[n] >= 0.03 and d not in SYMPTOM_LEVEL:
                diff.append(n)
                used.add(CLINICAL[d])
        elif not others and has(d):
            _, _, lf = _profile(d)
            specific = any(known.get(s) == "1" and lf(s) >= 5 for s in KEY_SYMPTOMS.get(d, ()))
            if P[n] >= 0.03 or specific:          # 便秘 / 黄疸 are listed whenever the parent confirms them
                others.append(n)
                used.add(CLINICAL[d])
    name = CLINICAL[d0]
    if d0 == "小儿发热" and any(known.get(s) == "1" for s in RESP_SIGNS):
        name = "急性发热（呼吸道感染可能性大）"
    elif d0 == "小儿咳嗽" and cough_days and cough_days >= 28:
        name = "慢性咳嗽"
    ex, seen = [], set()
    for d in [d0] + [rep[n] for n in others]:
        for e in exams(d):
            if e["name"] not in seen:
                seen.add(e["name"])
                ex.append(e)
    item = lambda n: {"name": CLINICAL[rep[n]], "entity": CLINICAL[rep[n]], "disease": rep[n], "p": round(P[n], 3)}  # noqa: E731
    return {"primary": {**item(first), "name": name, "typical": typical(d0, known)},
            "others": [{**item(n), "typical": typical(rep[n], known)} for n in others],
            "differential": [{**item(n), "reason": diff_reason(rep[n], known)} for n in diff],
            "exams": ex}


# ------------------------------------------------------------------ when to stop the follow-ups (training/eval_dynamic_stop.py)
# Before every follow-up A1 looks at two things: is the diagnosis settled, and is there still a symptom worth asking?
#   max       hard bound on the number of follow-ups
#   open      stop when no candidate was discussed in at least this share of the similar consultations
#   settled   how "the diagnosis is settled" is judged: "p>=0.7" (the primary diagnosis has probability >= 0.7),
#             "noflip3" (neither answer to any of the top 3 candidates would change the primary diagnosis), or None
#   settled_share  once settled, stop unless a candidate was discussed in at least this share
# A danger sign worth asking (candidates(): discussed in >= 10 % of similar consultations) is always asked first.
# Chosen on dev (training/eval_dynamic_stop.py): diagnosis not settled yet -> keep asking while a symptom was discussed in
# >= 15 % of similar consultations; settled (primary diagnosis p >= 0.5) -> only symptoms discussed in >= 30 %; at most 10.
STOP_RULES = {"max": 10, "open": 0.15, "settled": "p>=0.5", "settled_share": 0.3}


def _primary(known: dict, text: str):
    probs = classify(known, text)
    if not probs:
        return None, 0.0
    c = clinical(probs, known)
    return c["primary"]["entity"], c["primary"]["p"]


def stop_signals(known: dict, text: str, cands: list, kmax=5) -> dict:
    """What the stopping rule looks at before the next follow-up (cands as returned by candidates())."""
    known = {canon(s): l for s, l in known.items()}
    ent, p = _primary(known, text)
    flips = []
    for c in cands[:kmax]:
        flips.append(ent is not None and any(_primary({**known, c[0]: lab}, text)[0] != ent for lab in ("1", "0")))
    return {"share": max((c[1] for c in cands), default=0.0),
            "danger": bool(cands) and cands[0][0] in DANGER and cands[0][1] >= 0.10,
            "entity": ent, "p": round(p, 3), "flips": flips}


def settled(sig: dict, how) -> bool:
    if not how or sig["entity"] is None:
        return False
    ok = True
    for part in how.split("&"):
        if part.startswith("p>="):
            ok &= sig["p"] >= float(part[3:])
        elif part.startswith("noflip"):
            ok &= not any(sig["flips"][:int(part[6:])])
    return ok


def stop_reason(sig: dict, n_asked: int, rules=None):
    """Why to stop asking follow-ups now, or None to ask the next one."""
    r = {**STOP_RULES, **(rules or {})}
    if n_asked >= r["max"]:
        return "max"
    if sig["share"] <= 0:
        return "no_candidate"
    if sig["danger"]:
        return None
    if sig["share"] < r["open"]:
        return "nothing_likely_left"
    if settled(sig, r["settled"]) and sig["share"] < r["settled_share"]:
        return "diagnosis_settled"
    return None


# ------------------------------------------------------------------ probabilities shown on the page (training/calibrate_diagnosis.py)
# Temperature fitted on dev so that "可能性约 60 %" is right about 60 % of the time. Only the numbers shown are
# calibrated; the diagnosis rules above (clinical, stop_reason) keep working on the raw probabilities they were tuned on.
DX_TEMPERATURE = 0.8


def calibrated(probs: dict, T=None) -> dict:
    T = DX_TEMPERATURE if T is None else T
    w = {d: v ** (1.0 / T) for d, v in probs.items()}
    s = sum(w.values()) or 1.0
    return {d: v / s for d, v in w.items()}


def shown_probs(cal: dict, c: dict) -> dict:
    """Probability of every clinical entity (classes of one entity add up), from calibrated class probabilities."""
    out = {}
    for d, v in cal.items():
        out[CLINICAL[d]] = out.get(CLINICAL[d], 0.0) + v
    return out
