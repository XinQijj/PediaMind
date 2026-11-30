"""Body-region symptom checklist shown before the chat (parents tick, then answer a few follow-ups).

Every item maps to a feature key used by the triage engine (triage_rules.py) and by the text
extractor (agents/extract.py), so ticking a box and typing the same thing give the same result.
Items marked danger=True are the WHO / NICE / NHC danger signs; the UI shows them in red.
"""

FORM = [
    {"id": "general", "title": "全身情况", "icon": "🌡️", "items": [
        {"key": "fever", "label": "发热", "type": "check", "followups": [
            {"key": "temp_max", "label": "最高体温", "type": "number", "unit": "℃", "min": 35, "max": 43, "step": 0.1},
            {"key": "fever_days", "label": "已经烧了几天", "type": "number", "unit": "天", "min": 0, "max": 60, "step": 0.5}]},
        {"key": "rigors", "label": "寒战、发抖", "type": "check"},
        {"key": "low_energy", "label": "精神比平时差，但能叫醒、还能玩一会儿", "type": "check"},
        {"key": "drowsy_unrousable", "label": "叫不醒、一直昏睡、对周围没反应", "type": "check", "danger": True},
        {"key": "abnormal_cry", "label": "哭声微弱或尖叫样，哭闹不止哄不好", "type": "check", "danger": True},
        {"key": "poor_feeding", "label": "吃奶 / 吃饭明显比平时少", "type": "check"},
        {"key": "cannot_drink", "label": "完全喂不进奶或水", "type": "check", "danger": True},
        {"key": "pale_grey", "label": "面色苍白发灰、皮肤发花", "type": "check", "danger": True},
        {"key": "cold_sweat", "label": "出冷汗、手脚冰凉", "type": "check"},
    ]},
    {"id": "head", "title": "头颈与神经", "icon": "🧠", "items": [
        {"key": "seizure", "label": "抽搐、抽风、两眼上翻伴手脚抽动", "type": "check", "danger": True},
        {"key": "bulging_fontanelle", "label": "前囟（头顶软的地方）鼓起来", "type": "check", "danger": True},
        {"key": "neck_stiff", "label": "脖子发硬、低头困难", "type": "check", "danger": True},
        {"key": "limb_weakness", "label": "一侧手脚没力气或不能动", "type": "check", "danger": True},
        {"key": "startle_tremor", "label": "容易受惊、手脚抖动", "type": "check"},
        {"key": "headache", "label": "头痛", "type": "check"},
    ]},
    {"id": "breath", "title": "呼吸", "icon": "🫁", "items": [
        {"key": "cough", "label": "咳嗽", "type": "check", "followups": [
            {"key": "cough_days", "label": "咳了几天", "type": "number", "unit": "天", "min": 0, "max": 120, "step": 1}]},
        {"key": "wheeze", "label": "喘息、呼气时有呼噜声", "type": "check"},
        {"key": "stridor", "label": "吸气时有像鸡叫的高调声音（喉鸣）", "type": "check", "danger": True},
        {"key": "fast_breathing", "label": "感觉呼吸比平时快", "type": "check"},
        {"key": "breathing_difficulty", "label": "喘不上气、吸气时胸口或肋骨间凹进去、鼻翼一张一合", "type": "check", "danger": True},
        {"key": "cyanosis", "label": "嘴唇或脸色发紫、发青", "type": "check", "danger": True},
        {"key": "rr", "label": "安静时数 1 分钟呼吸次数（可选）", "type": "number", "unit": "次/分", "min": 5, "max": 120, "step": 1},
        {"key": "spo2", "label": "家里血氧仪读数（可选）", "type": "number", "unit": "%", "min": 50, "max": 100, "step": 1},
    ]},
    {"id": "ent", "title": "耳鼻喉与眼睛", "icon": "👂", "items": [
        {"key": "runny_nose", "label": "流鼻涕", "type": "check"},
        {"key": "nasal_congestion", "label": "鼻塞", "type": "check"},
        {"key": "sore_throat", "label": "嗓子疼", "type": "check"},
        {"key": "hoarse", "label": "声音嘶哑、犬吠样咳嗽", "type": "check"},
        {"key": "ear_pain", "label": "耳朵疼、总抓耳朵", "type": "check"},
        {"key": "ear_discharge", "label": "耳朵流脓或流水", "type": "check"},
        {"key": "red_eye", "label": "眼睛红、眼屎多", "type": "check"},
    ]},
    {"id": "gi", "title": "肚子与大便", "icon": "🍼", "items": [
        {"key": "vomiting", "label": "呕吐", "type": "check", "followups": [
            {"key": "vomit_times", "label": "一天吐几次", "type": "number", "unit": "次", "min": 0, "max": 50, "step": 1}]},
        {"key": "vomit_all", "label": "吃什么吐什么、喝水也吐", "type": "check", "danger": True},
        {"key": "projectile", "label": "喷射样呕吐", "type": "check"},
        {"key": "diarrhea", "label": "腹泻", "type": "check", "followups": [
            {"key": "diarrhea_times", "label": "一天拉几次", "type": "number", "unit": "次", "min": 0, "max": 50, "step": 1}]},
        {"key": "bloody_stool", "label": "大便带血丝", "type": "check"},
        {"key": "currant_jelly", "label": "果酱样大便、黑便或吐血", "type": "check", "danger": True},
        {"key": "abdominal_pain", "label": "肚子疼", "type": "check"},
        {"key": "severe_abd_pain", "label": "肚子剧烈疼痛、一阵一阵哭闹缩腿", "type": "check"},
        {"key": "constipation", "label": "便秘", "type": "check"},
    ]},
    {"id": "urine", "title": "小便与喝水", "icon": "💧", "items": [
        {"key": "low_urine", "label": "尿量明显比平时少", "type": "check"},
        {"key": "dehydration_signs", "label": "很久没尿、眼窝凹陷、哭时没眼泪、嘴唇很干", "type": "check", "danger": True},
        {"key": "dysuria", "label": "尿频、尿痛、尿的颜色异常", "type": "check"},
    ]},
    {"id": "skin", "title": "皮肤", "icon": "🩹", "items": [
        {"key": "rash", "label": "皮疹（按压会褪色）", "type": "check"},
        {"key": "rash_nonblanching", "label": "出血点、瘀斑，按压不褪色的皮疹", "type": "check", "danger": True},
        {"key": "rash_blisters", "label": "手、脚、嘴里或屁股上的小水疱（怀疑手足口病）", "type": "check"},
        {"key": "itching", "label": "瘙痒", "type": "check"},
        {"key": "jaundice", "label": "皮肤或眼白发黄", "type": "check"},
    ]},
    {"id": "injury", "title": "外伤与误食", "icon": "🚑", "items": [
        {"key": "head_injury", "label": "摔倒或撞到头", "type": "check"},
        {"key": "head_injury_redflags", "label": "撞头后呕吐、精神差、嗜睡或抽搐", "type": "check", "danger": True},
        {"key": "poisoning", "label": "误服药物、洗涤剂或其他化学品", "type": "check", "danger": True},
        {"key": "foreign_body", "label": "异物卡喉、呛咳后喘不上气", "type": "check", "danger": True},
        {"key": "burn", "label": "烫伤或烧伤", "type": "check", "followups": [
            {"key": "burn_large", "label": "面积大于孩子一个手掌，或伤在脸、手、会阴", "type": "check"}]},
    ]},
    {"id": "other", "title": "其他", "icon": "📝", "items": [
        {"key": "flu_confirmed", "label": "已经查出流感（甲流 / 乙流）", "type": "check"},
        {"key": "limb_swelling", "label": "手脚或关节肿、不敢走路或不敢用力", "type": "check"},
        {"key": "symptom_days", "label": "这次不舒服一共几天了", "type": "number", "unit": "天", "min": 0, "max": 365, "step": 0.5},
    ]},
]

FREE_TEXT_PROMPT = "还有没有上面没提到的情况？用自己的话说说（例如：什么时候开始、有什么变化、最担心什么）"


def all_keys() -> dict:
    """key -> label for every item and follow-up (used to render evidence and the record draft)."""
    out = {}
    for sec in FORM:
        for it in sec["items"]:
            out[it["key"]] = it["label"]
            for f in it.get("followups", []):
                out[f["key"]] = f["label"]
    return out


LABELS = all_keys()
