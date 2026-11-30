"""Diagnoses beyond the classifier's 10 common diseases: the serious conditions a danger sign points to, and other
conditions the answers clearly indicate (ear pain -> acute otitis media, fever >= 5 days + cough -> mycoplasma
pneumonia ...). Each entry names the guideline it is taken from (SOURCES in knowledge/__init__.py) and the
examinations that confirm or rule it out.

match(features, age_months) -> the conditions whose pattern the child shows, each with the findings behind it.
The probabilities over these candidates and the common diseases are estimated in agents/broad_dx.py; this module
only says which serious diagnoses a doctor must consider and why (the "必须想到" list of an emergency doctor).
"""
from .triage_rules import _b, _n

SHORT = {
    "fever": "发热", "drowsy_unrousable": "叫不醒、昏睡", "low_energy": "精神差", "abnormal_cry": "哭声异常、难以安抚",
    "seizure": "抽搐", "neck_stiff": "脖子发硬", "bulging_fontanelle": "前囟鼓起", "limb_weakness": "一侧肢体无力",
    "startle_tremor": "易惊、手脚抖动", "headache": "头痛", "vomiting": "呕吐", "projectile": "喷射样呕吐",
    "pale_grey": "面色苍白发灰", "cold_sweat": "出冷汗、手脚冰凉", "rash_nonblanching": "按压不褪色的皮疹",
    "rash_blisters": "手足口疱疹", "rash": "皮疹", "cannot_drink": "不能喝水吃奶", "vomit_all": "吃什么吐什么",
    "breathing_difficulty": "呼吸困难、胸部凹陷", "cyanosis": "口唇发紫", "fast_breathing": "呼吸增快",
    "cough": "咳嗽", "wheeze": "喘息", "stridor": "喉鸣", "hoarse": "声音嘶哑或犬吠样咳嗽",
    "dehydration_signs": "明显脱水", "low_urine": "尿量减少", "diarrhea": "腹泻", "currant_jelly": "果酱样便、黑便或吐血",
    "severe_abd_pain": "阵发性剧烈腹痛", "abdominal_pain": "腹痛", "ear_pain": "耳痛", "ear_discharge": "耳朵流液",
    "red_eye": "眼红", "limb_swelling": "肢体或关节肿痛", "dysuria": "尿频尿痛", "jaundice": "皮肤发黄",
    "poor_feeding": "吃奶减少", "foreign_body": "异物呛咳", "poisoning": "误服药物或化学品",
    "head_injury_redflags": "撞头后呕吐、嗜睡或抽搐", "burn_large": "大面积或特殊部位烫伤", "flu_confirmed": "已确诊流感",
}


def _has(f, *keys):
    return [SHORT.get(k, k) for k in keys if _b(f, k)]


def _fever(f):
    return _b(f, "fever") or (_n(f, "temp_max") or 0) >= 37.5


def _ev(f, a, extra=()):
    """Findings in a fixed, readable order, plus facts (temperature, course) when they matter."""
    out = list(extra)
    t = _n(f, "temp_max")
    if t and t >= 37.5:
        out.append(f"最高体温 {t:g}℃")
    return out


def _cns(f, a):
    signs = _has(f, "neck_stiff", "bulging_fontanelle", "limb_weakness", "drowsy_unrousable", "seizure", "abnormal_cry")
    ctx = _has(f, "fever", "headache", "projectile", "vomiting")
    strong = _has(f, "neck_stiff", "bulging_fontanelle", "limb_weakness")
    return _ev(f, a, signs + ctx) if (strong or (signs and ctx)) else []


def _sepsis(f, a):
    signs = _has(f, "pale_grey", "cold_sweat", "drowsy_unrousable", "rash_nonblanching", "cannot_drink")
    return _ev(f, a, ["发热"] + signs) if _fever(f) and signs else []


def _infant_fever(f, a):
    return _ev(f, a, [f"月龄不满 3 个月"]) if a is not None and a < 3 and (_n(f, "temp_max") or 0) >= 38 else []


def _meningococcal(f, a):
    return _ev(f, a, ["发热", "按压不褪色的皮疹"]) if _fever(f) and _b(f, "rash_nonblanching") else []


def _hfmd_cns(f, a):
    neuro = _has(f, "startle_tremor", "drowsy_unrousable", "low_energy", "headache", "vomiting", "limb_weakness",
                 "neck_stiff", "seizure")
    if (_b(f, "rash_blisters") or _b(f, "hfmd_mentioned")) and neuro:
        return _ev(f, a, ["手足口疱疹"] + neuro)
    if _b(f, "startle_tremor") and _fever(f) and (a is None or a <= 72):
        return _ev(f, a, neuro + ["发热（需查看手、足、口、臀部有无疱疹）"])
    return []


def _severe_pneumonia(f, a):
    resp = _has(f, "cough", "wheeze", "fever")
    severe = _has(f, "breathing_difficulty", "cyanosis")
    if (_n(f, "spo2") or 100) <= 93:
        severe.append(f"血氧 {_n(f, 'spo2'):g}%")
    rr = _n(f, "rr")
    if rr is not None and a is not None and rr >= (70 if a < 12 else 50):
        severe.append(f"呼吸 {rr:g} 次/分")
    general = _has(f, "drowsy_unrousable", "cannot_drink", "vomit_all", "seizure")
    if resp and (severe or (_b(f, "fast_breathing") and general)):
        return _ev(f, a, resp + severe + _has(f, "fast_breathing") + general)
    return []


def _febrile_seizure(f, a):
    return _ev(f, a, ["发热", "抽搐"]) if _b(f, "seizure") and _fever(f) and (a is None or 6 <= a <= 72) else []


def _dehydration(f, a):
    gi = _has(f, "diarrhea", "vomiting")
    signs = _has(f, "dehydration_signs", "cannot_drink", "vomit_all", "low_urine")
    return _ev(f, a, gi + signs) if (gi and signs and not signs == ["尿量减少"]) or _b(f, "dehydration_signs") else []


def _croup(f, a):
    if _b(f, "stridor") or (_b(f, "hoarse") and (_b(f, "breathing_difficulty") or _b(f, "fast_breathing"))):
        return _ev(f, a, _has(f, "stridor", "hoarse", "breathing_difficulty", "fast_breathing", "fever"))
    return []


def _intussusception(f, a):
    if (_b(f, "currant_jelly") or (_b(f, "severe_abd_pain") and _b(f, "vomiting"))) and (a is None or a <= 72):
        return _ev(f, a, _has(f, "currant_jelly", "severe_abd_pain", "vomiting"))
    return []


def _gi_bleed(f, a):
    return _ev(f, a, _has(f, "currant_jelly", "vomiting")) if _b(f, "currant_jelly") and a is not None and a > 72 else []


def _appendicitis(f, a):
    if _b(f, "severe_abd_pain") and a is not None and a >= 48 and (_fever(f) or _b(f, "vomiting")):
        return _ev(f, a, _has(f, "severe_abd_pain", "vomiting", "fever"))
    return []


def _otitis(f, a):
    return _ev(f, a, _has(f, "ear_pain", "ear_discharge", "fever")) if _b(f, "ear_pain") or _b(f, "ear_discharge") else []


def _kawasaki(f, a):
    signs = _has(f, "rash", "red_eye", "limb_swelling")
    return _ev(f, a, [f"发热 {_n(f, 'fever_days'):g} 天"] + signs) if (_n(f, "fever_days") or 0) >= 5 and signs else []


def _mycoplasma(f, a):
    fd, cd = _n(f, "fever_days") or 0, _n(f, "cough_days") or 0
    if _b(f, "cough") and (fd >= 5 or (_fever(f) and cd >= 7)):
        return _ev(f, a, ["咳嗽"] + ([f"发热 {fd:g} 天"] if fd else ["发热"]) + ([f"咳嗽 {cd:g} 天"] if cd else []))
    return []


def _uti(f, a):
    return _ev(f, a, _has(f, "dysuria", "fever")) if _b(f, "dysuria") else []


def _bone_joint(f, a):
    return _ev(f, a, _has(f, "limb_swelling", "fever")) if _b(f, "limb_swelling") and _fever(f) else []


def _severe_flu(f, a):
    signs = _has(f, "breathing_difficulty", "fast_breathing", "wheeze", "drowsy_unrousable", "seizure", "cannot_drink")
    return _ev(f, a, ["已确诊流感"] + signs) if _b(f, "flu_confirmed") and signs else []


def _kernicterus(f, a):
    signs = _has(f, "drowsy_unrousable", "cannot_drink", "abnormal_cry", "seizure", "poor_feeding")
    return _ev(f, a, ["新生儿皮肤发黄"] + signs) if _b(f, "jaundice") and a is not None and a < 1 and signs else []


def _single(key, text):
    return lambda f, a: [text] if _b(f, key) else []


# name, guideline keys, test(features, age_months) -> findings (empty = not suggested), exams [(name, why)], serious
CONDITIONS = [
    ("中枢神经系统感染（脑炎或脑膜炎）", ["NICE", "WHO", "G05"], _cns,
     [("腰椎穿刺（脑脊液检查）", "明确有没有颅内感染"), ("头颅 CT 或 MRI", "排除颅内病变"), ("血常规 + C 反应蛋白 + 血培养", "判断感染程度和病原")], True),
    ("脓毒症（严重细菌感染）", ["NICE", "WHO"], _sepsis,
     [("血常规 + C 反应蛋白 / 降钙素原", "判断是否严重细菌感染"), ("血培养", "找病原菌"), ("血气分析和乳酸", "判断循环和缺氧")], True),
    ("小婴儿发热（严重细菌感染待排）", ["NICE"], _infant_fever,
     [("血常规 + C 反应蛋白", "判断是否严重细菌感染"), ("尿常规", "排除尿路感染"), ("血培养", "找病原菌")], True),
    ("流行性脑脊髓膜炎（脑膜炎球菌感染）", ["NICE"], _meningococcal,
     [("血培养", "找脑膜炎球菌"), ("腰椎穿刺（脑脊液检查）", "明确有没有脑膜炎")], True),
    ("重症手足口病（神经系统受累）", ["G04"], _hfmd_cns,
     [("查看手、足、口、臀部疱疹", "确认手足口病"), ("血常规 + 血糖", "重症手足口病的早期预警指标"), ("脑脊液检查", "判断神经系统受累")], True),
    ("重症肺炎", ["G02", "WHO"], _severe_pneumonia,
     [("胸片", "看肺部炎症范围"), ("血氧饱和度", "判断是否缺氧"), ("血常规 + C 反应蛋白", "判断感染程度")], True),
    ("热性惊厥", ["GEN"], _febrile_seizure,
     [("血常规 + 血糖 + 电解质", "找发热原因、排除低血糖和电解质紊乱"), ("必要时腰椎穿刺", "惊厥后意识没恢复或反复抽搐时排除颅内感染")], True),
    ("急性胃肠炎伴重度脱水", ["WHO"], _dehydration,
     [("电解质 + 血气分析", "判断脱水程度和酸中毒"), ("尿常规", "看尿量和尿比重"), ("大便常规", "区分感染性腹泻")], True),
    ("急性喉炎（喉梗阻）", ["G05", "GEN"], _croup, [("血氧饱和度", "判断是否缺氧"), ("医生查喉部", "判断喉梗阻程度")], True),
    ("气道异物", ["GEN"], _single("foreign_body", "异物呛咳"), [("胸片或胸部 CT", "找异物位置"), ("支气管镜", "确诊并取出异物")], True),
    ("肠套叠", ["GEN"], _intussusception, [("腹部 B 超", "确诊肠套叠")], True),
    ("消化道出血", ["GEN"], _gi_bleed, [("大便潜血 + 血常规", "判断出血量"), ("胃镜或肠镜", "找出血部位")], True),
    ("急性阑尾炎", ["GEN"], _appendicitis, [("腹部 B 超", "看阑尾"), ("血常规 + C 反应蛋白", "判断感染")], True),
    ("颅脑损伤", ["GEN"], _single("head_injury_redflags", "撞头后呕吐、嗜睡或抽搐"), [("头颅 CT", "排除颅内出血")], True),
    ("急性中毒", ["GEN"], _single("poisoning", "误服药物或化学品"), [("毒物检测", "明确毒物"), ("血气分析 + 肝肾功能", "判断器官损害")], True),
    ("大面积烧烫伤", ["GEN"], _single("burn_large", "大面积或特殊部位烫伤"), [("烧伤科评估", "判断面积和深度")], True),
    ("重症流感", ["G05"], _severe_flu, [("血氧饱和度", "判断是否缺氧"), ("胸片", "排除肺炎"), ("血常规", "判断感染程度")], True),
    ("新生儿重度高胆红素血症（胆红素脑病待排）", ["GEN"], _kernicterus, [("血清胆红素", "判断黄疸程度"), ("头颅 MRI", "排除胆红素脑病")], True),
    ("急性中耳炎", ["WHO"], _otitis, [("耳镜检查", "看鼓膜有没有充血、穿孔")], False),
    ("川崎病（需排除）", ["NICE"], _kawasaki, [("血常规 + C 反应蛋白 + 血沉", "判断炎症程度"), ("心脏彩超", "排除冠状动脉损害")], False),
    ("肺炎支原体肺炎", ["G03"], _mycoplasma, [("胸片", "看有没有肺炎"), ("肺炎支原体核酸或抗体", "明确病原")], False),
    ("急性尿路感染", ["NICE"], _uti, [("尿常规", "看白细胞和细菌"), ("尿培养", "明确病原")], False),
    ("化脓性关节炎或骨髓炎", ["NICE"], _bone_joint, [("血常规 + C 反应蛋白", "判断感染程度"), ("关节 B 超或 X 线", "看关节积液和骨质")], False),
]


def match(features: dict, age_months=None) -> list:
    """Conditions the child's findings point to: [{name, findings, sources, exams, serious}], serious ones first."""
    out = []
    for name, src, test, exams, serious in CONDITIONS:
        try:
            ev = test(features or {}, age_months)
        except (TypeError, ValueError):
            ev = []
        if ev:
            seen = []
            for x in ev:
                if x not in seen:
                    seen.append(x)
            out.append({"name": name, "findings": seen, "sources": src, "serious": serious,
                        "exams": [{"name": e, "why": w} for e, w in exams]})
    out.sort(key=lambda c: (not c["serious"], -len(c["findings"])))
    return out
