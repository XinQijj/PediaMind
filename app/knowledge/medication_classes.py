"""Drug classes the medication model predicts, and how the drug names doctors use in IMCS-21 map to them.

The model learns WHICH classes a doctor recommends for a child (training/train_medication.py); everything a parent
reads about a class (examples, dose, age limits, cautions, source) comes from app/knowledge/medication.py, never from
a model. Order matters when matching: compound cold medicines and Chinese patent medicines come before the generic
words they contain (氨酚, 消炎, 抗病毒, 感冒).
"""
import re

# class -> aliases (substrings of a drug or drug-class name, as written in the dialogues and reports)
CLASSES = [
    ("复方感冒药", ["氨酚黄那敏", "氨酚那敏", "氨酚黄纳米", "氨酚黄那", "伪麻美芬", "护彤", "小快克", "好娃娃", "感冒药"]),
    ("清热解毒中成药", ["蒲地蓝", "双黄连", "豉翘", "柴桂", "清开灵", "蓝芩", "清热解毒", "抗病毒口服液", "抗病毒合剂",
                     "抗病毒颗粒", "板蓝根", "小儿感冒颗粒", "小儿感冒冲剂", "感冒清热", "开喉剑", "清火宝", "猴耳环", "百蕊",
                     "金振", "小儿清热", "四季抗病毒", "银翘", "连花清瘟", "热炎宁", "小儿宝泰康", "馥感啉", "芩香清解"]),
    ("止咳化痰药", ["氨溴索", "沐舒坦", "易坦静", "氨溴特罗", "乙酰半胱氨酸", "富露施", "羧甲司坦", "肺力咳", "止咳橘红",
                  "小儿肺热咳喘", "肺热咳喘", "小儿化痰止咳", "止咳糖浆", "急支糖浆", "桔贝", "川贝", "枇杷", "止咳化痰", "化痰止咳",
                  "止咳药", "止咳祛痰", "祛痰", "化痰", "小儿咳喘灵", "清宣止咳", "小儿消积止咳"]),
    ("退热药", ["布洛芬", "美林", "对乙酰氨基酚", "泰诺林", "百服宁", "退烧药", "退热药", "退烧药物", "退热药物", "退热栓"]),
    ("益生菌", ["妈咪爱", "双歧杆菌", "益生菌", "培菲康", "金双歧", "枯草杆菌", "思连康", "亿活", "布拉氏", "乳酶生",
              "肠道微生态", "活菌", "合生元", "整肠生", "酪酸梭菌", "乳酸菌", "BB12", "拜奥", "常乐康"]),
    ("蒙脱石散", ["蒙脱石", "思密达", "必奇", "肯特令"]),
    ("口服补液盐", ["补液盐", "口服补液", "电解质"]),
    ("锌剂", ["锌"]),
    ("乳糖酶", ["乳糖酶"]),
    ("通便药", ["开塞露", "乳果糖", "杜密克", "小麦纤维素", "聚乙二醇", "福松", "通便"]),
    ("助消化药", ["健胃消食", "醒脾养儿", "鸡内金", "四磨汤", "健脾散", "肠胃散", "助消化", "消食", "保赤丸", "七星茶",
                "多酶片", "胃蛋白酶", "调节脾胃", "小儿化食", "健儿消食", "启脾", "肥儿", "山麦健脾", "龙牡壮骨"]),
    ("抗生素", ["阿奇霉素", "阿奇", "阿莫西林", "头孢", "罗红霉素", "红霉素", "克拉霉素", "青霉素", "抗生素", "消炎药",
              "抗感染", "希舒美", "克拉维酸", "奥格门汀", "安灭菌", "力百汀", "世福素", "希刻劳", "抗菌药"]),
    ("抗病毒药", ["奥司他韦", "达菲", "可威", "抗病毒药", "利巴韦林", "阿昔洛韦", "更昔洛韦", "干扰素", "玛巴洛沙韦"]),
    ("雾化药物", ["布地奈德", "普米克", "可必特", "沙丁胺醇", "万托林", "博利康尼", "特布他林", "异丙托溴铵", "爱全乐", "雾化"]),
    ("退黄药物", ["茵栀黄", "退黄"]),
    ("维生素D", ["维生素D", "维生素d", "VD", "鱼肝油", "伊可新", "D3", "维D", "星鲨"]),
    ("抗过敏药", ["氯雷他定", "开瑞坦", "西替利嗪", "仙特明", "扑尔敏", "氯苯那敏", "抗过敏", "孟鲁司特", "顺尔宁", "酮替芬"]),
    ("洗鼻", ["生理海水", "海水喷雾", "海水鼻", "洗鼻", "海盐水", "鼻腔护理"]),
    ("促胃肠动力药", ["多潘立酮", "吗丁啉"]),
]
NAMES = [c for c, _ in CLASSES]
NEG = re.compile(r"(不|别|无需|不用|不要|没必要|避免|不建议|不需要|不必|停|暂时不)[^，。,；;！!？?]{0,4}$")


def classes_in(text: str, negation=True) -> list:
    """Drug classes named in a piece of text (an utterance or the report's 建议), skipping negated mentions
    (不用吃抗生素). Each position is assigned to the first class whose alias matches there."""
    found, taken = [], [False] * len(text)
    for cls, aliases in CLASSES:
        for a in aliases:
            for m in re.finditer(re.escape(a), text):
                i, j = m.span()
                if any(taken[i:j]):
                    continue
                for k in range(i, j):
                    taken[k] = True
                if negation and NEG.search(text[max(0, i - 8):i]):
                    continue
                if cls not in found:
                    found.append(cls)
    return found
