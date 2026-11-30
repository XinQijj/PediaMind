"""Rule-first triage: decides whether to watch at home or see a doctor, and how fast.

Levels
  1 立即就医   danger signs (WHO general danger signs, NICE NG143 red, NHC severe criteria)
  2 24 小时内  NICE amber features, persistent fever, fast breathing by age
  3 门诊就诊   needs a doctor but not urgently
  4 居家观察   none of the above; home care with a safety net

Thresholds were checked against the original documents in data/raw/gov_docs/:
  * fast breathing (G02, G05): <2 m >=60/min, 2-12 m >=50, 1-5 y >=40, >5 y >=30 (at rest, 1 min)
  * severe CAP (G02 table): RR >=70 (infants) / >=50 (>1 y); SpO2 <92%; hyperpyrexia
  * flu severe in children (G05): hyperpyrexia or high fever > 3 days, SpO2 <=93%, nasal flaring,
    chest indrawing, stridor or wheeze, altered consciousness or convulsion, feeding refusal with dehydration
  * persistent fever: most documents use >= 5 days (G02, G03, NICE); flu-specific > 3 days (G05)
  * HFMD early warning (G04): lethargy, startle, limb tremor, vomiting, unsteady sitting, persistent fever >39 C
The LLM never lowers a level produced by these rules.
"""
from . import SOURCES

LEVELS = {
    1: {"code": "emergency", "title": "立即就医", "color": "red",
        "action": "请立即带孩子去最近医院的儿科急诊。抽搐不停、呼吸困难、叫不醒等危急情况请直接拨打 120。"},
    2: {"code": "urgent", "title": "24 小时内就医", "color": "orange",
        "action": "建议今天或 24 小时内到儿科就诊；等待期间如出现下面的危险信号，立即就医。"},
    3: {"code": "clinic", "title": "门诊就诊", "color": "yellow",
        "action": "建议近 1–3 天内预约儿科门诊；观察期间如出现危险信号，立即就医。"},
    4: {"code": "home", "title": "居家观察", "color": "green",
        "action": "目前没有发现需要马上就医的情况，可以先在家护理观察；出现下面任一危险信号时立即就医。"},
}

DISCLAIMER = ("分诊级别只说明就医的紧急程度；用药建议只列医生常用的药类和说明书剂量，处方药须由医生开具。"
              "对孩子的情况拿不准时，请直接就医或拨打 120。")


def _b(f, k):
    return bool(f.get(k))


def _n(f, k):
    v = f.get(k)
    try:
        return float(v) if v not in (None, "", False) else None
    except (TypeError, ValueError):
        return None


def rr_threshold(age_m):
    """Fast-breathing threshold (breaths/min) by age, G02 / G05."""
    if age_m is None:
        return None
    if age_m < 2:
        return 60
    if age_m < 12:
        return 50
    if age_m < 60:
        return 40
    return 30


def _hfmd(f):
    return _b(f, "rash_blisters") or _b(f, "hfmd_mentioned")


# (id, level, test(features, age_months), reason, sources)
RULES = [
    # ---------------- level 1
    ("seizure", 1, lambda f, a: _b(f, "seizure"), "这次生病期间出现抽搐", ["G05", "G02", "WHO"]),
    ("unrousable", 1, lambda f, a: _b(f, "drowsy_unrousable"), "叫不醒、昏睡或意识不清", ["G05", "G02", "WHO", "NICE"]),
    ("abnormal_cry", 1, lambda f, a: _b(f, "abnormal_cry"), "哭声微弱或尖叫样、持续哭闹难以安抚", ["NICE"]),
    ("breathing", 1, lambda f, a: _b(f, "breathing_difficulty"), "呼吸困难、吸气时胸部凹陷或鼻翼扇动", ["G05", "G02"]),
    ("stridor", 1, lambda f, a: _b(f, "stridor"), "安静时出现喉鸣（喘鸣）", ["G05"]),
    ("cyanosis", 1, lambda f, a: _b(f, "cyanosis"), "嘴唇或面色发紫", ["G02", "NICE"]),
    ("pale_grey", 1, lambda f, a: _b(f, "pale_grey"), "面色苍白发灰或皮肤发花", ["G02", "NICE"]),
    ("cannot_drink", 1, lambda f, a: _b(f, "cannot_drink"), "完全不能喝水或吃奶", ["WHO", "G05", "G02"]),
    ("vomit_all", 1, lambda f, a: _b(f, "vomit_all"), "吃什么吐什么", ["WHO"]),
    ("dehydration", 1, lambda f, a: _b(f, "dehydration_signs"), "明显脱水：很久没尿、眼窝凹陷、哭时无泪", ["G05", "G02", "NICE"]),
    ("nonblanching", 1, lambda f, a: _b(f, "rash_nonblanching"), "按压不褪色的皮疹、出血点或瘀斑", ["NICE"]),
    ("fontanelle", 1, lambda f, a: _b(f, "bulging_fontanelle"), "前囟鼓起", ["NICE"]),
    ("neck_stiff", 1, lambda f, a: _b(f, "neck_stiff"), "脖子发硬", ["NICE"]),
    ("focal", 1, lambda f, a: _b(f, "limb_weakness"), "一侧手脚无力或不能动", ["NICE"]),
    ("spo2", 1, lambda f, a: (_n(f, "spo2") or 100) <= 93, "静息时血氧饱和度 ≤93%", ["G05", "G03"]),
    ("infant_fever", 1, lambda f, a: a is not None and a < 3 and (_n(f, "temp_max") or 0) >= 38,
     "不满 3 个月，体温 ≥38℃", ["NICE"]),
    ("hyperpyrexia", 1, lambda f, a: (_n(f, "temp_max") or 0) >= 41, "体温 ≥41℃（超高热）", ["G05", "G02"]),
    ("rr_severe", 1, lambda f, a: _n(f, "rr") is not None and a is not None and
     _n(f, "rr") >= (70 if a < 12 else 50), "呼吸次数达到重症标准（婴儿 ≥70 次/分，1 岁以上 ≥50 次/分）", ["G02"]),
    ("flu_fast_breathing", 1, lambda f, a: _b(f, "flu_confirmed") and _n(f, "rr") is not None and a is not None and
     _n(f, "rr") >= rr_threshold(a), "流感患儿呼吸急促", ["G05"]),
    ("flu_wheeze", 1, lambda f, a: _b(f, "flu_confirmed") and _b(f, "wheeze"), "流感患儿出现喘息", ["G05"]),
    ("hfmd_severe", 1, lambda f, a: _hfmd(f) and any(_b(f, k) for k in (
        "startle_tremor", "low_energy", "vomiting", "cold_sweat", "headache")),
     "手足口病患儿出现精神差、易惊、手脚抖动、呕吐或出冷汗等重症早期表现", ["G04"]),
    ("blood_gi", 1, lambda f, a: _b(f, "currant_jelly"), "果酱样大便、黑便或吐血", ["GEN"]),
    ("head_injury_red", 1, lambda f, a: _b(f, "head_injury_redflags"), "撞头后呕吐、精神差、嗜睡或抽搐", ["GEN"]),
    ("poisoning", 1, lambda f, a: _b(f, "poisoning"), "误服药物或化学品", ["GEN"]),
    ("foreign_body", 1, lambda f, a: _b(f, "foreign_body"), "异物卡喉或呛咳后喘不上气", ["GEN"]),
    ("burn_large", 1, lambda f, a: _b(f, "burn") and _b(f, "burn_large"), "大面积或特殊部位烫伤", ["GEN"]),
    # ---------------- level 2
    ("young_infant_fever", 2, lambda f, a: a is not None and 3 <= a < 6 and (_n(f, "temp_max") or 0) >= 39,
     "3–6 个月，体温 ≥39℃", ["NICE"]),
    ("fever_5d", 2, lambda f, a: (_n(f, "fever_days") or 0) >= 5, "发热持续 5 天及以上", ["G02", "G03", "NICE"]),
    ("flu_fever_3d", 2, lambda f, a: _b(f, "flu_confirmed") and (_n(f, "fever_days") or 0) > 3,
     "流感患儿发热超过 3 天", ["G05"]),
    ("rr_fast", 2, lambda f, a: _n(f, "rr") is not None and a is not None and _n(f, "rr") >= rr_threshold(a),
     "按年龄计呼吸增快（<2 月龄 ≥60、2–12 月龄 ≥50、1–5 岁 ≥40、>5 岁 ≥30 次/分）", ["G02", "G05"]),
    ("fast_breathing_reported", 2, lambda f, a: _b(f, "fast_breathing"), "家长觉得孩子呼吸变快，需要医生评估", ["G02"]),
    ("low_energy", 2, lambda f, a: _b(f, "low_energy"), "精神比平时差、活动减少", ["NICE"]),
    ("infant_poor_feeding", 2, lambda f, a: _b(f, "poor_feeding") and a is not None and a < 12,
     "1 岁以下婴儿吃奶明显减少", ["NICE"]),
    ("low_urine", 2, lambda f, a: _b(f, "low_urine"), "尿量明显减少", ["NICE"]),
    ("rigors", 2, lambda f, a: _b(f, "rigors"), "寒战", ["NICE"]),
    ("limb_swelling", 2, lambda f, a: _b(f, "limb_swelling"), "手脚或关节肿胀、不敢负重", ["NICE"]),
    ("wheeze", 2, lambda f, a: _b(f, "wheeze"), "喘息", ["G03", "G05"]),
    ("hfmd_high_fever", 2, lambda f, a: _hfmd(f) and (_n(f, "temp_max") or 0) > 39, "手足口病患儿体温超过 39℃", ["G04"]),
    ("startle", 2, lambda f, a: _b(f, "startle_tremor"), "容易受惊、手脚抖动", ["G04"]),
    ("cold_sweat", 2, lambda f, a: _b(f, "cold_sweat"), "出冷汗、手脚冰凉", ["G04"]),
    ("projectile", 2, lambda f, a: _b(f, "projectile"), "喷射样呕吐", ["GEN"]),
    ("bloody_stool", 2, lambda f, a: _b(f, "bloody_stool"), "大便带血", ["GEN"]),
    ("severe_abd_pain", 2, lambda f, a: _b(f, "severe_abd_pain"), "剧烈腹痛或阵发性哭闹", ["GEN"]),
    ("neonatal_jaundice", 2, lambda f, a: _b(f, "jaundice") and a is not None and a < 1, "新生儿皮肤或眼白发黄", ["GEN"]),
    ("infant_head_injury", 2, lambda f, a: _b(f, "head_injury") and a is not None and a < 12, "1 岁以下婴儿撞到头", ["GEN"]),
    # ---------------- level 3
    ("ear", 3, lambda f, a: _b(f, "ear_pain") or _b(f, "ear_discharge"), "耳痛或耳朵流液", ["GEN"]),
    ("eye", 3, lambda f, a: _b(f, "red_eye"), "眼红、眼屎多", ["GEN"]),
    ("rash", 3, lambda f, a: _b(f, "rash") or _b(f, "rash_blisters"), "出现皮疹", ["GEN"]),
    ("urinary", 3, lambda f, a: _b(f, "dysuria"), "尿频、尿痛或尿色异常", ["GEN"]),
    ("jaundice", 3, lambda f, a: _b(f, "jaundice"), "皮肤或眼白发黄", ["GEN"]),
    ("constipation", 3, lambda f, a: _b(f, "constipation"), "便秘", ["GEN"]),
    ("headache", 3, lambda f, a: _b(f, "headache"), "头痛", ["GEN"]),
    ("head_injury", 3, lambda f, a: _b(f, "head_injury"), "撞到头（目前没有危险表现）", ["GEN"]),
    ("burn", 3, lambda f, a: _b(f, "burn"), "小面积烫伤", ["GEN"]),
    ("hoarse", 3, lambda f, a: _b(f, "hoarse"), "声音嘶哑或犬吠样咳嗽", ["GEN"]),
    ("long_cough", 3, lambda f, a: (_n(f, "cough_days") or 0) >= 14, "咳嗽两周以上", ["GEN"]),
    ("long_course", 3, lambda f, a: (_n(f, "symptom_days") or 0) >= 7, "不舒服已经一周以上", ["GEN"]),
    ("poor_feeding", 3, lambda f, a: _b(f, "poor_feeding"), "进食明显减少", ["GEN"]),
]

SAFETY_NET = [
    "抽搐", "叫不醒、昏睡或精神极差", "呼吸困难、胸部凹陷、嘴唇发紫",
    "不能喝水或吃奶、吃什么吐什么", "很久没尿、哭时没眼泪", "按压不褪色的出血点或瘀斑",
    "不满 3 个月体温 ≥38℃", "发热持续 5 天及以上（已确诊流感的超过 3 天）",
]

HOME_CARE = {
    "fever": "发热：让孩子多休息，少量多次喝水，衣物不要捂得太厚；需要用退热药时，请按药品说明书或遵医嘱使用。",
    "cough": "咳嗽、流涕：保持室内空气流通和适当湿度，多喝温水，留意呼吸是否变快、费力。",
    "vomiting": "呕吐、腹泻：少量多次补充液体，继续正常喂养或母乳喂养，注意尿量是否减少。",
    "rash": "皮疹：避免抓挠，记录皮疹的变化；一旦按压不褪色，立即就医。",
    "general": "记录体温、精神、吃奶或进食、尿量的变化，就医时带上记录。",
}


def triage(features: dict, age_months=None) -> dict:
    hits = []
    for rid, level, test, reason, src in RULES:
        try:
            if test(features, age_months):
                hits.append({"rule": rid, "level": level, "text": reason, "sources": src})
        except (TypeError, ValueError):
            continue
    level = min([h["level"] for h in hits], default=4)
    # drop lower-priority reasons that are fully explained by a more urgent one
    hits.sort(key=lambda h: h["level"])
    info = dict(LEVELS[level])
    care = []
    if level >= 3:
        if features.get("fever"):
            care.append(HOME_CARE["fever"])
        if any(features.get(k) for k in ("cough", "runny_nose", "nasal_congestion", "sore_throat")):
            care.append(HOME_CARE["cough"])
        if any(features.get(k) for k in ("vomiting", "diarrhea")):
            care.append(HOME_CARE["vomiting"])
        if any(features.get(k) for k in ("rash", "rash_blisters", "itching")):
            care.append(HOME_CARE["rash"])
        care.append(HOME_CARE["general"])
    used = sorted({s for h in hits for s in h["sources"]})
    return {
        "level": level, **info,
        "reasons": hits,
        "watch_for": SAFETY_NET,
        "home_care": care,
        "sources": {k: SOURCES[k] for k in used},
        "disclaimer": DISCLAIMER,
    }
