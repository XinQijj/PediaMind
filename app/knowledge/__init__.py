"""Static knowledge: triage rules, intake form, departments, diet guidance, recipes, insurance notes.

Every clinical rule carries a source key (see SOURCES) pointing to the official document it was
taken from. The documents themselves are in data/raw/gov_docs/ (G01-G12).
"""

SOURCES = {
    "G02": "国家卫健委《儿童社区获得性肺炎诊疗规范（2019 年版）》",
    "G03": "国家卫健委《儿童肺炎支原体肺炎诊疗指南（2023 年版）》",
    "G04": "国家卫健委《手足口病诊疗指南（2018 年版）》",
    "G05": "国家卫健委《流行性感冒诊疗方案（2025 年版）》儿童重型标准",
    "WHO": "WHO《儿童医院诊疗口袋书》（第 2 版，2013）一般危险征象",
    "NICE": "NICE NG143《5 岁以下儿童发热》交通灯表（红色/黄色指标）",
    "CNS": "中国营养学会《中国居民膳食指南（2022）》（婴幼儿喂养指南、学龄前及学龄儿童膳食指南）",
    "GEN": "通用就医常识（非指南原文，仅作提示）",
}
