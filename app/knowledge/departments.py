"""Which department to register with (挂什么号). Maps to NHC AI scenario 8 "智能门诊分诊" (G09).

Rule order matters: urgency first, then age, then the body system with the most findings.
Hospitals name departments differently; the hospital plugin matches by keywords, and the parent
can always fall back to 儿科（小儿内科） for a first visit.
"""

# department -> (keywords used to match a hospital's department list, plain-language explanation)
DEPARTMENTS = {
    "儿科急诊": (["儿科急诊", "急诊"], "有危险信号，需要马上处理"),
    "新生儿科": (["新生儿"], "出生 28 天以内的宝宝"),
    "小儿呼吸科": (["小儿呼吸", "儿童呼吸", "呼吸"], "发热伴咳嗽、喘息、呼吸快等呼吸道问题"),
    "小儿消化科": (["小儿消化", "儿童消化", "消化"], "呕吐、腹泻、腹痛、便秘、便血"),
    "小儿外科": (["小儿外科", "儿童外科", "外科"], "外伤、剧烈腹痛、烫伤、疝气等"),
    "小儿神经科": (["小儿神经", "儿童神经", "神经"], "抽搐史、头痛、抽动、发育落后"),
    "小儿皮肤科": (["小儿皮肤", "儿童皮肤", "皮肤"], "皮疹、湿疹、瘙痒（没有发热和精神差时）"),
    "小儿耳鼻喉科": (["小儿耳鼻喉", "耳鼻喉", "五官"], "耳痛、耳朵流脓、长期鼻塞、打鼾"),
    "小儿眼科": (["小儿眼", "眼科"], "眼红、眼屎多、斜视、视力问题"),
    "小儿肾内科 / 泌尿外科": (["小儿肾", "肾内", "泌尿"], "尿频尿痛、尿色异常、浮肿"),
    "儿童保健科": (["儿童保健", "儿保"], "生长发育、喂养、营养、体检与疫苗咨询"),
    "儿科（小儿内科）": (["儿科", "小儿内科", "儿内"], "常见病首诊，拿不准挂哪个科时挂这里"),
}

SYSTEM_FEATURES = {
    "小儿呼吸科": ["cough", "wheeze", "stridor", "fast_breathing", "breathing_difficulty", "cyanosis", "hoarse"],
    "小儿消化科": ["vomiting", "vomit_all", "projectile", "diarrhea", "bloody_stool", "currant_jelly",
                 "abdominal_pain", "constipation"],
    "小儿神经科": ["seizure", "headache", "startle_tremor", "limb_weakness", "neck_stiff"],
    "小儿皮肤科": ["rash", "itching"],
    "小儿耳鼻喉科": ["ear_pain", "ear_discharge", "nasal_congestion"],
    "小儿眼科": ["red_eye"],
    "小儿肾内科 / 泌尿外科": ["dysuria"],
    "小儿外科": ["head_injury", "burn", "limb_swelling", "severe_abd_pain"],
}


def recommend(features: dict, age_months, level: int) -> dict:
    alternatives = []
    if level == 1:
        dept = "儿科急诊"
        why = "有危险信号，请直接去急诊，不需要先挂普通号。"
    elif age_months is not None and age_months < 1:
        dept = "新生儿科"
        why = "孩子不满 28 天，新生儿问题优先看新生儿科；没有新生儿科的医院挂儿科。"
        alternatives.append("儿科（小儿内科）")
    else:
        scores = {d: sum(1 for k in ks if features.get(k)) for d, ks in SYSTEM_FEATURES.items()}
        # fever with a rash or blisters usually goes to general pediatrics first (infectious diseases)
        if features.get("fever") and (features.get("rash") or features.get("rash_blisters")):
            scores["小儿皮肤科"] = 0
        best = max(scores.items(), key=lambda kv: kv[1])
        if best[1] == 0:
            dept, why = "儿科（小儿内科）", "常见症状首诊，先看儿科（小儿内科）。"
        elif features.get("fever") and best[0] not in ("小儿呼吸科", "小儿外科"):
            dept, why = "儿科（小儿内科）", f"有发热，先看儿科（小儿内科）；也可以挂{best[0]}。"
            alternatives.append(best[0])
        else:
            dept, why = best[0], DEPARTMENTS[best[0]][1]
            alternatives.append("儿科（小儿内科）")
        if level == 2:
            why += " 今天就诊；门诊已关门时去儿科急诊。"
            alternatives.append("儿科急诊")
    if features.get("rash_blisters") or features.get("hfmd_mentioned"):
        why += " 怀疑手足口病等传染病时，很多医院要求先到发热或感染门诊预检分诊。"
    return {
        "department": dept,
        "why": why,
        "alternatives": list(dict.fromkeys(a for a in alternatives if a != dept)),
        "match_keywords": DEPARTMENTS[dept][0],
        "ticket_tip": "首诊一般挂普通号即可；复诊或病情复杂再挂专家号。" if level >= 3 else "",
    }
