"""Turn a parent's free text into the same feature keys the symptom form uses.

Rule-based (regex + a short negation window), so it works without any LLM. When an LLM is
configured, consult.py may add features it finds, but it can only ADD danger signs, never remove
ones found here (conservative merge).
"""
import re

NEG = re.compile(r"[没无不未否]")

PATTERNS = {
    # colloquial forms matter: parents write "抽了一下，两眼往上翻" rather than "惊厥";
    # leg cramps (腿抽筋), blood draws (抽血) and tic disorder (抽动症) are excluded
    "seizure": r"抽搐|惊厥|抽风|(?<![腿脚])抽筋|一抽一抽|抽了(一下|几下|一阵|两下|一次)|抽起来|手脚(在)?抽|"
               r"翻白眼|(两|双)?眼(睛)?(往|向)?上翻|眼球上翻|眼睛发直|眼神发直|口吐白沫|牙关紧闭",
    "drowsy_unrousable": r"叫不醒|叫也不醒|叫不应|昏睡|昏迷|意识不清|没反应|反应很差|嗜睡|昏昏沉沉",
    "low_energy": r"精神差|精神不好|精神不佳|没精神|蔫|没力气|不爱动|精神萎靡|没劲|总想睡|一直想睡|老想睡|特别困",
    "abnormal_cry": r"尖叫|哭声(微弱|很弱|弱)|哭闹不止|一直哭|哄不好",
    "breathing_difficulty": r"呼吸困难|喘不上|喘不过气|上不来气|呼吸(很|特别)?(费劲|费力)|三凹|胸口.{0,4}凹|肋骨.{0,4}凹|"
                            r"吸气.{0,6}凹|鼻翼扇动|鼻翼煽动|鼻翼一张一合|憋气|呻吟",
    "stridor": r"喉鸣|喘鸣|鸡鸣|吸气.{0,8}(声音|响|呼呼|嘶嘶)",
    "wheeze": r"喘息|哮鸣|喘(?!不上)",
    "fast_breathing": r"呼吸(急促|很快|变快|加快|快)|气促|喘得快",
    "cyanosis": r"发紫|发绀|青紫|嘴唇.{0,2}[紫青]|口唇.{0,2}[紫青]|脸(色)?(发)?[紫青](?!春)",
    "pale_grey": r"面色(苍白|发灰|灰)|脸色(苍白|发灰|很白)|皮肤发花|花斑",
    "cold_sweat": r"出冷汗|手脚冰凉|四肢冰凉|手脚发凉",
    "cannot_drink": r"拒奶|不吃奶|喂不进|不吃不喝|喝不进|什么都不吃|什么都喝不进|一口(奶|水)?都不(喝|吃)|一口(奶|水)都",
    "poor_feeding": r"吃得少|吃的少|奶量(少|减少|下降)|不爱吃|食欲(差|不好)|胃口(差|不好)|吃奶少|不吃饭|不怎么吃|吃饭少",
    "vomit_all": r"吃什么吐什么|喝水也吐|喝什么吐什么|吐个不停|呕吐不止|一直吐",
    "vomiting": r"呕吐|吐了|吐奶|想吐|恶心",
    "projectile": r"喷射",
    "diarrhea": r"腹泻|拉肚子|拉稀|稀便|水样便|蛋花",
    "bloody_stool": r"血丝|便血|大便带血|大便有血|血便",
    "currant_jelly": r"果酱|黑便|呕血|吐血|柏油",
    "abdominal_pain": r"肚子疼|肚子痛|腹痛|肚痛",
    "severe_abd_pain": r"剧烈腹痛|疼得打滚|一阵一阵.{0,4}哭|阵发性哭闹",
    "constipation": r"便秘|拉不出|几天没大便|大便干",
    "low_urine": r"尿少|尿量少|尿量减少|尿不多|小便少|尿得少|(尿|小便).{0,5}比平时少",
    "dehydration_signs": r"(?<!没)没尿(?!床)|无尿|尿布.{0,4}干|眼窝凹陷|哭.{0,2}没.?眼泪|嘴唇(很|特别)?干",
    "dysuria": r"尿痛|尿频|尿急|小便疼|尿血",
    "rash": r"皮疹|疹子|红疹|红点|湿疹|起疹|荨麻疹|风团",
    "rash_nonblanching": r"出血点|瘀点|瘀斑|淤点|淤斑|紫癜|(按|压).{0,4}不褪色",
    "rash_blisters": r"疱疹|水疱|水泡",
    "hfmd_mentioned": r"手足口",
    "itching": r"痒",
    "jaundice": r"黄疸|皮肤.{0,2}黄|眼白.{0,2}黄|发黄",
    "bulging_fontanelle": r"(囟门|前囟).{0,4}(鼓|膨|凸|饱满)",
    "neck_stiff": r"脖子.{0,2}(硬|僵)|颈.{0,2}(强直|僵)",
    "limb_weakness": r"一侧.{0,6}(无力|不能动|不会动)|半边.{0,4}(无力|不能动)|(胳膊|腿).{0,4}(不能动|抬不起)",
    "startle_tremor": r"易惊|一惊一惊|惊跳|手脚抖|肢体抖",
    "rigors": r"寒战|打寒颤|发抖",
    "headache": r"头疼|头痛",
    "runny_nose": r"流鼻涕|流涕|鼻涕",
    "nasal_congestion": r"鼻塞|鼻子不通",
    "sore_throat": r"嗓子疼|喉咙疼|咽痛|嗓子痛|喉咙痛",
    "hoarse": r"嘶哑|声音哑|犬吠|(小)?狗叫",
    "cough": r"咳",
    "ear_pain": r"耳朵疼|耳痛|抓耳",
    "ear_discharge": r"耳朵流脓|耳流脓|耳朵流水",
    "red_eye": r"眼睛红|眼红|眼屎|结膜",
    "head_injury": r"摔|撞到头|磕到头|碰到头|撞头|磕头|磕到",
    "head_injury_redflags": r"(撞|磕|摔).{0,10}(吐|呕吐|嗜睡|精神差|抽)",
    "poisoning": r"误服|误食|吃了.{0,6}(药片|洗衣|消毒|化学|电池)|喝了.{0,6}(洗|消毒|农药)",
    "foreign_body": r"异物|卡(住|在)?(喉咙|嗓子)|呛.{0,6}喘不上",
    "burn": r"烫伤|烧伤|烫到",
    "flu_confirmed": r"流感|甲流|乙流",
    "limb_swelling": r"(关节|手|脚|腿).{0,4}肿|不敢走|不敢用力",
    "fever": r"发烧|发热|高烧|低烧|烧到|(3[7-9]|4[0-2])(\.\d)?\s*(度|℃|°)",
}

CN = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10, "半": 0.5}


def cn_num(s):
    if s is None:
        return None
    if re.fullmatch(r"\d+(\.\d+)?", s):
        return float(s)
    if s == "十":
        return 10.0
    if "十" in s:
        a, _, b = s.partition("十")
        return float((CN.get(a, 1) if a else 1) * 10 + (CN.get(b, 0) if b else 0))
    total = sum(CN.get(c, 0) for c in s)
    return float(total) if total else None


CLAUSE_BREAK = re.compile(r"[，。！？；,.!?;、\s]")


def affirmed(rx, text):
    """At least one match without a negation word in the three characters before it.

    The window stops at punctuation, so "退烧药不退，没精神" still counts 没精神."""
    for m in re.finditer(rx, text):
        prefix = text[max(0, m.start() - 3):m.start()]
        cut = [i for i, ch in enumerate(prefix) if CLAUSE_BREAK.match(ch)]
        if cut:
            prefix = prefix[cut[-1] + 1:]
        if not NEG.search(prefix):
            return m
    return None


_D = r"(\d{1,2}(?:\.\d)?|[一二两三四五六七八九十半]+)"
FEVER_DAYS = re.compile(r"(?:发烧|发热|高烧|高热|烧)[了到起]?.{0,4}?(?<![\d.])" + _D + r"\s*[天日](?![大的])|"
                        r"(?<!出生)(?<!生后)(?<![\d.])" + _D + r"\s*[天日](?![大的])了?.{0,4}(?:发烧|发热|高烧|高热|烧)|"
                        r"(?:发烧|发热|高烧|高热|烧).{0,6}?(一|1|两|2)\s*个?(?:星期|周)(?![大的])")


def fever_days(text):
    best = None
    for m in FEVER_DAYS.finditer(text):
        if m.group(1) or m.group(2):
            n = cn_num(m.group(1) or m.group(2))
        else:
            n = 7 * (cn_num(m.group(3)) or 1)
        if n is not None and (best is None or n > best):
            best = n
    return best


def numbers(text):
    out = {}
    temps = [float(t) for t in re.findall(r"((?:3[5-9]|4[0-3])(?:\.\d)?)\s*(?:度|℃|°)", text)]
    if temps:
        out["temp_max"] = max(temps)
    fd = fever_days(text)
    if fd is not None:
        out["fever_days"] = fd
    m = re.search(r"呼吸.{0,6}?(\d{2,3})\s*次", text)
    if m:
        out["rr"] = float(m.group(1))
    m = re.search(r"血氧.{0,8}?(\d{2,3})(?!\d)", text)
    if m and 50 <= int(m.group(1)) <= 100:
        out["spo2"] = float(m.group(1))
    m = re.search(r"吐了?" + _D + r"\s*次", text)
    if m:
        out["vomit_times"] = cn_num(m.group(1))
    m = re.search(r"(?:拉|泻|大便)了?" + _D + r"\s*次", text)
    if m:
        out["diarrhea_times"] = cn_num(m.group(1))
    m = re.search(r"咳.{0,6}?" + _D + r"\s*(天|周|个月)", text)
    if m:
        n = cn_num(m.group(1)) or 0
        out["cough_days"] = n * {"天": 1, "周": 7, "个月": 30}[m.group(2)]
    days = [cn_num(d) for d in re.findall(_D + r"\s*天了", text)]
    days = [d for d in days if d]
    if days:
        out["symptom_days"] = max(days)
    return out


# Reassuring statements; they only stop A1 from re-asking and never cancel a danger sign.
NORMAL = {
    "spirit_ok": r"精神(头)?(还|挺|很|也)?(可以|好|不错|正常)",
    "feeding_ok": r"(吃饭|吃奶|奶量|胃口|食欲|进食|喝水)(还|挺|也)?(可以|正常|挺好|好|不错)",
    "breath_ok": r"呼吸(还)?(正常|平稳|不快|不急)",
    "urine_ok": r"(尿量|小便|尿)(还)?(正常|可以|不少)",
}


def extract(text: str) -> dict:
    """Features (bool) and numbers found in free text, plus the snippet that supports each one."""
    text = text or ""
    feats, evidence = {}, {}
    for key, rx in PATTERNS.items():
        m = affirmed(rx, text)
        if m:
            feats[key] = True
            s, e = max(0, m.start() - 8), min(len(text), m.end() + 8)
            evidence[key] = text[s:e]
    for key, rx in NORMAL.items():
        m = re.search(rx, text)
        if m:
            feats[key] = True
            evidence[key] = m.group(0)
    for k, v in numbers(text).items():
        feats[k] = v
        evidence.setdefault(k, str(v))
    if feats.get("temp_max", 0) >= 37.5:
        feats["fever"] = True
    return {"features": feats, "evidence": evidence}
