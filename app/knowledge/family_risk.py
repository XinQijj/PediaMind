"""Family-history items worth telling the pediatrician.

No risk percentages are computed: the system only reminds parents which relatives' conditions are
part of a standard pediatric family history, and why a doctor may ask about them.
"""

# keyword -> (group, why a pediatrician may want to know)
NOTABLE = [
    (("哮喘", "湿疹", "特应性皮炎", "过敏性鼻炎", "食物过敏", "荨麻疹", "过敏"), "过敏性疾病",
     "家族中有过敏性疾病时，医生评估孩子的喘息、皮疹或食物反应会参考这一点。"),
    (("热性惊厥", "高热惊厥", "癫痫", "抽搐"), "惊厥 / 癫痫",
     "孩子发热或出现抽搐样表现时，医生通常会询问家族惊厥史。"),
    (("G6PD", "蚕豆病"), "G6PD 缺乏症",
     "G6PD 缺乏症是 X 连锁遗传病，部分药物和蚕豆可诱发溶血。就诊、用药前请告知医生，必要时遵医嘱筛查。"),
    (("地中海贫血", "地贫"), "地中海贫血",
     "地中海贫血可遗传，孩子出现贫血时医生会参考家族史。"),
    (("血友病", "凝血"), "出血性疾病", "孩子有出血倾向时请告知医生。"),
    (("先天性心脏病", "先心病"), "先天性心脏病", "请告知医生，必要时遵医嘱做心脏检查。"),
    (("1型糖尿病", "I型糖尿病"), "1 型糖尿病", "孩子出现多饮多尿、体重下降时请告知医生家族史。"),
    (("甲状腺", "甲亢", "甲减"), "甲状腺疾病", "生长发育问题就诊时可告知医生。"),
    (("听力", "耳聋"), "听力障碍", "可提醒医生关注孩子的听力筛查结果。"),
    (("自闭症", "孤独症", "多动症", "抽动症"), "神经发育", "发育行为评估时可告知医生。"),
    (("高血压", "2型糖尿病", "高血脂", "肥胖"), "代谢相关",
     "成人常见慢病的家族史，与孩子的饮食和体重管理相关，可在儿童保健时告知医生。"),
]


def classify(condition_name: str):
    for keys, group, why in NOTABLE:
        if any(k.lower() in (condition_name or "").lower() for k in keys):
            return group, why
    return None, None
