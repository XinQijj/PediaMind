"""The diagnosis, with probabilities, when the case goes beyond the 10 common diseases: a danger sign stopped the
consult, or the findings point to a condition the classifier does not know (ear discharge, nonblanching rash ...).

Candidates (the Harness, as for the follow-ups: grounded knowledge comes first, the model reasons on top of it):
  * the guideline conditions the findings point to (knowledge/critical_dx.py), each with its findings and source;
  * the common diseases, with the calibrated classifier's probabilities (what IMCS-21 says if it is one of them).
The cloud LLM gives the child's most likely diagnoses (at most 4) with probabilities. It may use a candidate's name
or a more specific / different diagnosis (流行性乙型脑炎 instead of 中枢神经系统感染), saying which candidate it
belongs to, with the findings that support it and at most 2 examinations to confirm it. The rest is "其他".
Checks: names and texts with treatment words are dropped, numbers renormalised to 1; the caller keeps every serious
guideline condition on the page even if the model leaves it out. Without an LLM the caller lists the guideline
conditions without numbers. Evaluated in training/eval_broad_dx.py (a closed candidate list did worse, §9.5).
"""
import re
import time

from .. import llm
from ..config import settings
from ..knowledge import SOURCES, inquiry
from ..knowledge.symptom_form import LABELS

FORBIDDEN = re.compile(r"布洛芬|对乙酰氨基酚|阿莫西林|头孢|抗生素|激素|输液|口服|注射|剂量|毫升|mg|\d\s*片|用药|服用")
SYSTEM = ("你是经验丰富的儿科急诊医生。根据家长提供的问诊信息，给出这个孩子最可能的诊断（最多 4 个）和每个诊断的概率，"
          "各诊断的概率加上“其他”合计为 1。下面附两组候选供参考：候选一是指南提示这些表现需要考虑的疾病（多为危重症），"
          "候选二是常见病诊断模型给出的概率。可以直接用候选的名称；如果能给出更具体的诊断（例如把“中枢神经系统感染”具体到"
          "“流行性乙型脑炎”），或者候选之外更可能的诊断，就写那个诊断，并在“对应候选”里写它属于哪个候选（不属于就写空字符串）。"
          "候选一里的危重症不能因为少见就忽略，也不要夸大：按本例的表现如实估计。只做诊断和检查，不写治疗和用药。"
          "只输出 JSON：{\"诊断\": [{\"名称\": \"诊断名称\", \"概率\": 0 到 1 的数, \"对应候选\": \"候选名称或空字符串\", "
          "\"依据\": \"本例支持这一诊断的表现，一句话\", \"检查\": [\"确认或排除它最需要的检查名称（不超过 12 个字），最多 2 项\"]}], "
          "\"其他\": 数, \"理由\": \"一句话\"}")


def symptom_name(entity: str) -> str:
    """How a symptom-level label reads in a list of probabilities."""
    return {"发热待查": "发热待查（病因暂不能确定）", "急性咳嗽": "急性咳嗽（病因暂不能确定）"}.get(entity, entity)


def facts(state, known) -> str:
    f = state["features"]
    lines = []
    if state.get("age_months") is not None:
        a = state["age_months"]
        lines.append(f"年龄：{a / 12:.1f} 岁" if a >= 24 else f"年龄：{a:g} 个月")
    has = [LABELS[k] for k, v in f.items() if k in LABELS and v is True]
    for k in ("temp_max", "fever_days", "cough_days", "symptom_days", "rr", "spo2", "vomit_times", "diarrhea_times"):
        if f.get(k) not in (None, "", False, True):
            has.append(f"{LABELS[k]}：{f[k]}")
    if has:
        lines.append("有：" + "；".join(has))
    pos = [s for s, l in known.items() if l == "1"]
    neg = [s for s, l in known.items() if l == "0"]
    if pos:
        lines.append("问诊确认有：" + "、".join(pos))
    if neg:
        lines.append("问诊确认没有：" + "、".join(neg))
    if state.get("free_text"):
        lines.append("家长原话：" + llm.quoted(state["free_text"][:300]))
    return "\n".join(lines)


def candidate_text(conds, common) -> str:
    out = ["候选一（指南：这些表现需要考虑的诊断）："]
    for c in conds:
        out.append(f"- {c['name']}：依据 {'、'.join(c['findings'])}；来源 {'、'.join(SOURCES.get(s, s) for s in c['sources'])}")
    out.append("候选二（常见病诊断模型：假如是这 10 种常见病之一，各自的可能性）：")
    for name, p in common:
        out.append(f"- {name}：{p:.0%}")
    return "\n".join(out)


def estimate(state, known, entity_probs: dict, conds: list):
    """{"items": [{"name", "p", "kind"}], "other": p, "why": str} or None (no LLM / unusable answer)."""
    if not settings.llm_ready():
        return None
    common = sorted(entity_probs.items(), key=lambda kv: -kv[1])[:6]
    names = {c["name"]: "guideline" for c in conds}
    for n, _ in common:
        names.setdefault(n, "common")
    msgs = [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": facts(state, known) + "\n\n" + candidate_text(conds, common)}]
    start = time.time()
    for attempt in range(4):                         # the provider is sometimes busy (429) or slow (> 60 s)
        try:
            est = parse(llm.chat_json(msgs, max_tokens=3000, timeout=90), names)
            if est:
                return est
            err = "无法使用的回答"
        except Exception as e:                       # network, timeout, quota, bad JSON
            err = type(e).__name__
        if time.time() - start > 150:
            break
        time.sleep(3 * (attempt + 1))
    state.setdefault("warnings", []).append(f"诊断概率估计失败：{err}")
    return None


def _base(name: str) -> str:
    return name.split("（")[0].split("(")[0].strip()


def _inner(name: str) -> str:
    m = re.search(r"[（(](.*)[）)]", name)
    return m.group(1) if m else ""


def _match(name: str, names: dict):
    """The candidate this name is: the same name, the candidate without its bracket, or the same words reordered in
    the bracket (脑膜炎或脑炎 = 脑炎或脑膜炎). None for a more specific name (中枢神经系统感染（流行性乙型脑炎）)."""
    if name in names:
        return name
    return next((k for k in names if _base(k) == name or (_base(k) == _base(name) and _inner(name)
                                                           and sorted(_inner(k)) == sorted(_inner(name)))), None)


def _link(name: str, said: str, names: dict):
    """The candidate a more specific diagnosis belongs to: what the model said, else the same name before the bracket."""
    return _match(said, names) if said else next((k for k in names if _base(k) == _base(name)), None)


def _clean(s, n) -> str:
    s = str(s or "").strip()
    return "" if not s or len(s) > n or FORBIDDEN.search(s) else s


def parse(out: dict, names: dict):
    """names: candidate name -> "guideline" | "common". Items: {"name", "p", "kind", "link", "basis", "exams"};
    kind "llm" = a diagnosis the model named itself, link = the candidate it belongs to (or None)."""
    items, seen = [], set()
    for x in (out.get("诊断") or [])[:4]:
        if not isinstance(x, dict):
            continue
        try:
            p = float(x.get("概率"))
        except (TypeError, ValueError):
            continue
        raw = str(x.get("名称", "")).strip()
        cand = _match(raw, names)
        if cand:
            n, kind, link = cand, names[cand], None
        else:
            n, kind = _clean(raw, 30), "llm"
            link = _link(raw, str(x.get("对应候选") or "").strip(), names)
        if not n or n in seen or p <= 0:
            continue
        seen.add(n)
        exams = [e for e in (_clean(e, 20) for e in (x.get("检查") or [])[:2] if isinstance(e, str)) if e]
        items.append({"name": n, "p": p, "kind": kind, "link": link, "basis": _clean(x.get("依据"), 80), "exams": exams})
    try:
        rest = max(0.0, float(out.get("其他") or 0))
    except (TypeError, ValueError):
        rest = 0.0
    tot = sum(x["p"] for x in items) + rest
    if not items or tot <= 0:
        return None
    for x in items:
        x["p"] = round(x["p"] / tot, 3)
    items.sort(key=lambda x: -x["p"])
    return {"items": items, "other": round(rest / tot, 3), "why": _clean(out.get("理由"), 120)}
