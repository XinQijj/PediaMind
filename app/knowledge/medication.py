"""What a parent reads about each drug class the medication model suggests: examples, dose, age limits, cautions.

Nothing here comes from a model. Doses are given only where an official or widely used source states them, and only
when the child's weight / age is known and plausible; otherwise the card says 按说明书 (over-the-counter) or
需医生开具 (prescription only: never a dose, never "buy it yourself"). Rules that are this system's own caution, not a
quoted source, are marked "PD" (PediaMind 保守规则).
"""
import json
import math
import re
from pathlib import Path

MODEL_PATH = Path(__file__).with_name("medication_model.json")
_model = None


def model() -> dict:
    global _model
    if _model is None:
        try:
            _model = json.loads(MODEL_PATH.read_text(encoding="utf-8"))
        except OSError:
            _model = {}
    return _model


def predict(known: dict, text: str):
    """How likely a doctor recommends each class for this child (training/train_medication.py), or None."""
    from .inquiry import canon, text_features
    m = model()
    if not m.get("w"):
        return None
    z = list(m["bias"])
    for f in [f"s:{canon(s)}={l}" for s, l in known.items()] + text_features(text):
        w = m["w"].get(f)
        if w:
            z = [x + y for x, y in zip(z, w)]
    return {c: 1 / (1 + math.exp(-v)) for c, v in zip(m["meta"]["classes"], z)}


def suggest(probs: dict, kmax=4) -> list:
    """The classes listed: probability above the threshold chosen on dev; prescription classes need rx_min.
    Something is always suggested: when no class passes, the most likely non-prescription class is listed."""
    if not probs:
        return []
    meta = model().get("meta", {})
    thr, rx_min = meta.get("threshold", 0.2), meta.get("rx_min", 0.5)
    ranked = sorted(probs.items(), key=lambda kv: -kv[1])
    out = [c for c, v in ranked if c in INFO and v >= thr and (not INFO[c]["rx"] or v >= rx_min)][:kmax]
    return out or [c for c, _ in ranked if c in INFO and not INFO[c]["rx"]][:1]

MED_SOURCES = {
    "G04": "国家卫健委《手足口病诊疗指南（2018 年版）》：布洛芬 5～10 mg/(kg·次)，对乙酰氨基酚 10～15 mg/(kg·次)，两次用药最短间隔 6 小时",
    "G05": "国家卫健委《流行性感冒诊疗方案（2025 年版）》：儿童忌用阿司匹林；避免盲目使用抗菌药物；抗病毒治疗由医生判断",
    "WHO_A": "WHO《儿童医院诊疗口袋书》（第 2 版，2013）腹泻家庭治疗方案 A：口服补液盐、补锌",
    "VD": "中华医学会儿科学分会《维生素 D 缺乏性佝偻病防治建议》：婴儿每日补充维生素 D 400 IU",
    "ABX": "国家卫健委《抗菌药物临床应用指导原则（2015 年版）》：病毒感染不使用抗菌药物",
    "FDA": "美国 FDA 2008 年公告：2 岁以下儿童不用非处方感冒、止咳药",
    "NICE": "NICE NG143《5 岁以下儿童发热》：不要同时服用两种退热药",
    "LABEL": "药品说明书",
    "PD": "PediaMind 保守规则（低于该年龄或体重不详时不给剂量，请医生决定）",
}

# class -> what a parent reads. rx: prescription only (no dose, no self-medication). min_months: below this age the
# card says "请医生决定" instead of how to use it at home.
INFO = {
    "退热药": {"for": "退热、缓解不适", "examples": ["对乙酰氨基酚（如泰诺林）", "布洛芬（如美林）"], "rx": False, "min_months": 3,
            "cautions": ["体温超过 38.5℃ 或孩子明显不舒服时再用", "两次用药至少间隔 6 小时，24 小时内不超过 4 次",
                         "不要同时吃两种退热药，也不要再吃含对乙酰氨基酚的复方感冒药", "儿童忌用阿司匹林"],
            "sources": ["G04", "NICE", "G05", "PD"]},
    "复方感冒药": {"for": "缓解鼻塞、流涕等感冒症状", "examples": ["小儿氨酚黄那敏颗粒", "小儿伪麻美芬滴剂"], "rx": False,
              "min_months": 24, "cautions": ["多数含对乙酰氨基酚，不要和退热药一起吃", "只缓解症状，不缩短病程"],
              "sources": ["FDA", "LABEL"]},
    "清热解毒中成药": {"for": "中医常用于感冒发热、咽痛", "examples": ["小儿豉翘清热颗粒", "蒲地蓝消炎口服液", "小儿柴桂退热颗粒"],
                "rx": False, "min_months": 0, "cautions": ["各品种成分不同，不要同时吃几种", "按说明书的年龄和用量"],
                "sources": ["LABEL"]},
    "止咳化痰药": {"for": "稀释痰液、缓解咳嗽", "examples": ["氨溴索口服溶液", "肺力咳合剂", "小儿止咳糖浆"], "rx": False,
              "min_months": 24, "cautions": ["咳嗽是在排痰，痰多时不要只用止咳药", "2 岁以下先问医生"],
              "sources": ["FDA", "LABEL"]},
    "益生菌": {"for": "调节肠道菌群（腹泻、消化不良时常用）", "examples": ["枯草杆菌二联活菌颗粒（如妈咪爱）", "双歧杆菌"],
            "rx": False, "min_months": 0, "cautions": ["用温水（不超过 40℃）冲服", "同时用抗生素时按说明书间隔"],
            "sources": ["LABEL"]},
    "蒙脱石散": {"for": "保护肠黏膜、减少腹泻次数", "examples": ["蒙脱石散（如思密达）"], "rx": False, "min_months": 0,
             "cautions": ["和其他药间隔 1～2 小时再吃", "腹泻好转后停用；大便干结时停用"], "sources": ["LABEL"]},
    "口服补液盐": {"for": "预防和纠正腹泻引起的脱水", "examples": ["口服补液盐 III"], "rx": False, "min_months": 0,
              "cautions": ["按说明书用足量的水冲开，不要冲得更浓", "少量多次地喂，呕吐后等 10 分钟再慢慢喂"],
              "sources": ["WHO_A", "LABEL"]},
    "锌剂": {"for": "腹泻时补锌，缩短病程", "examples": ["葡萄糖酸锌口服液"], "rx": False, "min_months": 0,
           "cautions": ["连续补 10～14 天"], "sources": ["WHO_A"]},
    "乳糖酶": {"for": "乳糖不耐受引起的腹泻、腹胀", "examples": ["乳糖酶"], "rx": False, "min_months": 0,
            "cautions": ["加在奶里或喂奶前服用，按说明书"], "sources": ["LABEL"]},
    "通便药": {"for": "缓解便秘", "examples": ["乳果糖口服溶液", "开塞露（偶尔使用）"], "rx": False, "min_months": 0,
            "cautions": ["开塞露不宜长期使用", "同时多喝水、多吃蔬菜水果"], "sources": ["LABEL"]},
    "助消化药": {"for": "中医常用于积食、消化不良", "examples": ["健胃消食口服液", "醒脾养儿颗粒"], "rx": False, "min_months": 0,
             "cautions": ["按说明书的年龄和用量"], "sources": ["LABEL"]},
    "维生素D": {"for": "日常补充维生素 D", "examples": ["维生素 D 滴剂", "维生素 AD 滴剂（如伊可新）"], "rx": False, "min_months": 0,
              "cautions": ["每天 400 IU，长期补充；不要同时吃几种含维生素 D 的产品"], "sources": ["VD"]},
    "洗鼻": {"for": "清洁鼻腔、缓解鼻塞", "examples": ["生理性海水鼻腔喷雾"], "rx": False, "min_months": 0,
           "cautions": ["小婴儿用滴剂或轻柔的喷雾"], "sources": ["LABEL"]},
    "抗过敏药": {"for": "过敏症状（皮疹、鼻痒、打喷嚏）", "examples": ["氯雷他定", "西替利嗪"], "rx": False, "min_months": 24,
             "cautions": ["2 岁以下先问医生"], "sources": ["LABEL", "PD"]},
    "抗生素": {"for": "细菌感染", "examples": ["阿莫西林", "阿奇霉素", "头孢类"], "rx": True,
            "cautions": ["普通感冒、多数支气管炎和腹泻是病毒引起的，抗生素无效", "需要医生面诊、必要时查血后决定；用了就按疗程吃完"],
            "sources": ["ABX", "G05"]},
    "抗病毒药": {"for": "流感等病毒感染", "examples": ["奥司他韦（流感）"], "rx": True,
             "cautions": ["普通感冒不需要抗病毒药", "流感是否用药由医生判断，发病 48 小时内用效果最好"], "sources": ["G05"]},
    "雾化药物": {"for": "喘息、咳嗽较重时缓解气道炎症和痉挛", "examples": ["布地奈德混悬液", "复方异丙托溴铵"], "rx": True,
             "cautions": ["需要医生开具，并在医生指导下雾化"], "sources": ["LABEL"]},
    "退黄药物": {"for": "新生儿黄疸", "examples": ["茵栀黄口服液"], "rx": True,
             "cautions": ["新生儿黄疸以监测胆红素、必要时光疗为主，是否用药由医生决定"], "sources": ["PD"]},
    "促胃肠动力药": {"for": "呕吐、腹胀", "examples": ["多潘立酮"], "rx": True,
               "cautions": ["儿童使用需要医生开具"], "sources": ["LABEL"]},
}

COMMON_VIRAL = {"上呼吸道感染", "小儿感冒", "小儿支气管炎", "小儿腹泻", "小儿发热", "小儿咳嗽"}


def parse_weight(text, age_months=None):
    """'12公斤' / '12kg' / '24斤' / '12' (the question asks for 公斤) -> kg, or None when unclear or implausible."""
    if text is None:
        return None
    t = str(text).replace(" ", "").lower()
    m = re.search(r"(\d+(?:\.\d+)?)(公斤|千克|kg|斤)?", t)
    if not m:
        return None
    v = float(m.group(1))
    kg = v / 2 if m.group(2) == "斤" else v
    lo, hi = 2, 90
    if age_months is not None:
        lo, hi = ((2, 15) if age_months < 12 else (6, 25) if age_months < 36 else (9, 45) if age_months < 84 else (14, 90))
    return round(kg, 1) if lo <= kg <= hi else None


def _rng(lo, hi, step=5):
    """A dose range rounded inward (never above the upper or below the lower bound of the source)."""
    if hi < 20:
        return math.ceil(lo * 10) / 10, math.floor(hi * 10) / 10
    return int(math.ceil(lo / step) * step), int(math.floor(hi / step) * step)


def _ml(lo_mg, hi_mg, per_ml):
    return f"{math.ceil(lo_mg / per_ml * 10) / 10:g}～{math.floor(hi_mg / per_ml * 10) / 10:g}"


def dose(cls: str, kg, age_months, allergies=()) -> list:
    """Dose lines for a class, from MED_SOURCES only; [] when there is no sourced dose or a needed value is missing."""
    out = []
    if cls == "退热药" and kg:
        para = _rng(min(10 * kg, 600), min(15 * kg, 600))
        ibu = _rng(min(5 * kg, 400), min(10 * kg, 400))
        if not _allergic(allergies, ["对乙酰氨基酚", "扑热息痛", "泰诺林"]):
            out.append(f"对乙酰氨基酚：每次 {para[0]}～{para[1]} mg（按体重 {kg:g} kg，10～15 mg/kg）；"
                       f"例如 3.2% 混悬液（每毫升 32 mg）约 {_ml(*para, 32)} 毫升。滴剂浓度更高，不能照搬毫升数")
        if (age_months is None or age_months >= 6) and not _allergic(allergies, ["布洛芬", "美林"]):
            out.append(f"布洛芬：每次 {ibu[0]}～{ibu[1]} mg（5～10 mg/kg）；例如 2% 混悬液（每毫升 20 mg）约 "
                       f"{_ml(*ibu, 20)} 毫升。6 个月以下不用布洛芬")
    elif cls == "口服补液盐" and age_months is not None:
        if age_months < 24:
            out.append("每次稀便后喂 50～100 毫升")
        elif age_months < 120:
            out.append("每次稀便后喂 100～200 毫升")
        else:
            out.append("每次稀便后想喝多少喝多少")
    elif cls == "锌剂" and age_months is not None:
        out.append(f"每天元素锌 {10 if age_months < 6 else 20} mg，连续 10～14 天（按所买药品的含锌量换算）")
    elif cls == "维生素D":
        out.append("每天 400 IU")
    return out


def _allergic(allergies, names) -> bool:
    return any(n in a for a in allergies for n in names)


URGENT_NOTE = "有危险信号，请立即就医；以下用药建议供参考，不要因为在家用药耽误就医。"


def card(classes: list, probs: dict, level: int, kg, age_months, allergies=(), diagnosis=None) -> dict:
    """The 用药建议 card. classes: what the model suggests (most likely first). Drugs are listed at every triage
    level; with danger signs (level 1) the card also carries a go-to-hospital-now reminder (urgent)."""
    items = []
    for c in classes:
        info = INFO[c]
        it = {"class": c, "p": round(probs.get(c, 0.0), 3), "for": info["for"], "examples": info["examples"],
              "rx": info["rx"], "cautions": list(info["cautions"]), "dose": [], "how": "",
              "sources": [MED_SOURCES[s] for s in info["sources"]]}
        hit = [e for e in info["examples"] if _allergic(allergies, [e.split("（")[0]])]
        if c == "抗生素" and _allergic(allergies, ["青霉素", "阿莫西林", "头孢", "阿奇霉素"]):
            it["cautions"].insert(0, "孩子有抗生素过敏史，一定要告诉医生")
        if hit:
            it["cautions"].insert(0, f"孩子对 {'、'.join(hit)} 过敏，不要使用")
        if info["rx"]:
            it["how"] = "处方药：需要医生面诊后开具，不要自行购买使用。"
            if c == "抗生素" and diagnosis in COMMON_VIRAL:
                it["cautions"].insert(0, "这次的诊断多为病毒感染，一般不需要抗生素")
        elif age_months is not None and age_months < info.get("min_months", 0):
            it["how"] = f"孩子不满 {info['min_months'] // 12 if info['min_months'] >= 12 else info['min_months']}" \
                        f"{'岁' if info['min_months'] >= 12 else '个月'}，请医生决定是否使用。"
        else:
            it["dose"] = dose(c, kg, age_months, allergies)
            if not it["dose"]:
                it["how"] = "按药品说明书的年龄和用量使用。" if c != "退热药" else \
                    "按体重给药：请填写孩子体重后显示剂量，或按说明书的体重/年龄用量。"
        items.append(it)
    urgent = level == 1
    return {"status": "ok" if items else "none", "items": items, "weight_kg": kg, "urgent": urgent,
            "urgent_note": URGENT_NOTE if urgent else "",
            "note": "" if items else "这次的情况医生一般不需要用药，以护理和观察为主。"}
