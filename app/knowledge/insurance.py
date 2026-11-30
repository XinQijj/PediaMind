"""General insurance information for families with children (education, not product advice).

The system is not a licensed insurance intermediary: it never names products or companies and
never says what to buy. Cards explain how the public and common commercial layers work; the
checklist turns the family graph into questions to ask a licensed agent or the local 医保 office.
Policy details (enrolment windows, contributions, reimbursement ratios) differ by city and year,
so the cards point to local official sources instead of quoting numbers.
"""

CARDS = [
    {"id": "basic", "title": "城乡居民基本医疗保险（少儿医保）",
     "points": ["孩子一般以居民身份参加当地的城乡居民医保，是看病报销的第一道保障。",
                "每年有集中参保缴费期；新生儿参保、出生后多久内办理，各地规定不同。",
                "缴费标准、起付线、报销比例和定点医院，都以当地医保局公布的为准。"],
     "where": "当地医保局官网 / 公众号、“国家医保服务平台”App、社区或街道服务窗口"},
    {"id": "serious", "title": "大病保险与医疗救助",
     "points": ["参加居民医保后，通常同时纳入大病保险：大额费用在基本医保报销后还能再报一部分。",
                "低保、特困等困难家庭还可以申请医疗救助。"],
     "where": "当地医保局、民政部门"},
    {"id": "huiminbao", "title": "城市定制型商业医疗保险（俗称“惠民保”）",
     "points": ["多地有政府指导、商业保险公司承保的普惠型补充医疗保险，保费较低。",
                "保障范围、免赔额、对既往症的限制差别很大，务必看清条款。"],
     "where": "当地医保部门或官方渠道公布的产品说明"},
    {"id": "school", "title": "学生 / 幼儿园意外险（学平险）",
     "points": ["通常通过学校或幼儿园渠道自愿参加，主要保意外伤害，部分含住院医疗。",
                "购买前看清保障期间、责任范围和理赔流程。"],
     "where": "学校或幼儿园通知"},
    {"id": "commercial", "title": "商业医疗险、重疾险、意外险",
     "points": ["医疗险报销看病花销，重疾险确诊符合条件的疾病后一次性给付，意外险保意外伤害，三者作用不同。",
                "投保时必须如实健康告知；孩子既往的住院、慢性病、过敏、早产等情况，可能影响能否投保或赔付。",
                "关注等待期、免赔额、续保条件、保障地区和医院范围。"],
     "where": "持牌保险机构或持牌保险从业人员；可通过金融监管部门公布的查询渠道核实资质"},
]

DISCLAIMER = ("以上只是一般性信息，不构成保险产品推荐或购买建议；本系统不是持牌保险中介。"
              "医保政策以当地医保部门公布为准，商业保险以合同条款为准，投保前请咨询持牌机构。")


def checklist(child, history) -> list:
    """Questions to prepare, derived from the family graph (no product advice)."""
    items = [
        {"q": f"{child['name']}今年的城乡居民医保是否已经缴费？", "why": "医保是报销的基础，断缴可能影响待遇。"},
        {"q": "家里是否保存了孩子的医保电子凭证、出生医学证明和户口信息？", "why": "就医结算、补办参保时都要用。"},
    ]
    own = history.get("own_history", []) + history.get("allergies", [])
    if own:
        names = "、".join(c["name"] for c in own)
        items.append({"q": f"投保商业保险时，健康告知里是否如实填写了：{names}？",
                      "why": "孩子既往的病史和过敏史属于常见告知项目，未如实告知可能导致拒赔。"})
    if (child.get("age_months") or 99) < 12:
        items.append({"q": "新生儿 / 婴儿是否已在当地规定时限内办理参保？",
                      "why": "很多城市对新生儿参保时限有专门规定，以当地医保局为准。"})
    rel = [x for x in history.get("relatives", []) if x.get("group")]
    if rel:
        items.append({"q": "部分产品会询问家族病史，家里的这些情况是否需要告知：" +
                           "、".join(f"{x['relation']}{x['condition']}" for x in rel[:4]) + "？",
                      "why": "健康告知以投保问卷的询问为准，如实回答问卷问到的问题。"})
    items.append({"q": "已有的保障是否重复（例如学平险与商业医疗险都含住院医疗）？",
                  "why": "医疗费用类保险通常按实际花费补偿，重复购买未必能重复报销。"})
    return items
