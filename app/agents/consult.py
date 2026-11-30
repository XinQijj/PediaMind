"""Pre-consultation session: symptom form -> A1 follow-up questions -> A2 safety veto -> record draft.

A1 问诊 Agent  picks the next question from a fixed, prioritised bank (danger screening first,
               then details, then history), each asked only when it applies and is not known yet, each
               with quick-reply options. After the details it adds data-driven follow-ups, re-decided after
               every answer: the symptoms most often discussed in the IMCS-21 consultations most similar to
               this child (knowledge/inquiry.py; danger signs first). How many is dynamic (inquiry.stop_reason,
               chosen on dev in training/eval_dynamic_stop.py): it stops once the diagnosis is settled and
               nothing likely is left, and keeps asking while it is not, up to STOP_RULES["max"]. The history
               questions (medicines, tests, allergy, weight) are always asked; no total cap cuts them. With the
               local models running, the record model first reads the parent's opening words (so A1 does not
               re-ask them) and the question model picks among the candidates (agents/imcs_model.py).
A2 复核 Agent  re-runs the rule-first triage after every answer and stops the interview as soon
               as a danger sign appears (veto); at the end it reviews the record draft: every
               sentence needs evidence, no diagnosis or medication advice, missing items listed.
With an LLM configured, the LLM may add features from free text (never remove danger signs) and
polish the narrative; the rules stay authoritative. With the local IMCS-21 model running
(agents/imcs_model.py), it writes a second record draft and may add symptoms, after which A2 re-runs triage.
"""
import json
import re

from .. import llm, storage
from ..config import settings
from ..knowledge import SOURCES, critical_dx, inquiry, medication
from ..knowledge.departments import recommend
from ..knowledge.symptom_form import LABELS
from ..knowledge.triage_rules import triage
from . import broad_dx, family, imcs_model, memory
from .extract import cn_num, extract

MAX_FOLLOWUPS = inquiry.STOP_RULES["max"]   # data-driven follow-ups q_imcs1..; when to stop: inquiry.stop_reason
FOLLOWUP_PICKER = "question_model"   # "question_model" (local model picks among candidates) or "kb" (top-1)
DANGER_KEYS = {"seizure", "drowsy_unrousable", "abnormal_cry", "breathing_difficulty", "stridor", "cyanosis",
               "pale_grey", "cannot_drink", "vomit_all", "dehydration_signs", "rash_nonblanching",
               "bulging_fontanelle", "neck_stiff", "limb_weakness", "currant_jelly", "head_injury_redflags",
               "poisoning", "foreign_body"}
RESP_KEYS = ("cough", "wheeze", "fast_breathing", "runny_nose", "nasal_congestion", "sore_throat", "hoarse")


def _f(s):
    return s["features"]


def _known(s, *keys):
    return any(k in _f(s) for k in keys)


def _opt(oid, label, updates=None, slot=None):
    return {"id": oid, "label": label, "updates": updates or {}, "slot": slot}


def _text(s) -> str:
    """The parent's words the models read; on a return visit of the same illness also last time's words."""
    t = s.get("free_text") or ""
    mem = s.get("memory") or {}
    if mem.get("same_illness") and mem["episode"].get("free_text"):
        t = (t + " 上次：" + mem["episode"]["free_text"]).strip()
    return t


def _inquiry_known(s):
    """Everything A1 knows, as IMCS-21 names: form + free text (rules), the local model's reading of the
    parent's words, and the answers to earlier follow-ups (these win)."""
    known = inquiry.known_from_features(s["features"])
    for sym, lab in (s.get("imcs_extracted") or {}).items():
        known.setdefault(sym, lab)
    for sym, lab in (s.get("memory_known") or {}).items():     # a return visit: what was learned last time
        known.setdefault(sym, lab)
    for sym, word in (s.get("imcs_answers") or {}).items():
        known[sym] = inquiry.LABEL.get(word, "2")
    return known


def _choose_followup(s):
    """Next data-driven follow-up: [symptom, question, feature, share, source] or None (enough asked).

    Candidates come from the similar-consultations knowledge base (inquiry.candidates; danger signs first).
    Whether to ask at all is decided first (inquiry.stop_reason: diagnosis settled and nothing likely left, or
    the bound reached); the reason is kept in state["imcs_stop"]. The question model may pick among the
    candidates (FOLLOWUP_PICKER); a danger sign is never overruled."""
    known = _inquiry_known(s)
    cands = inquiry.candidates(known, asked=list(s.get("imcs_answers") or {}), k=5, exclude=inquiry.BANK_COVERED)
    n = len(s.get("imcs_plan") or [])
    sig = inquiry.stop_signals(known, _text(s), cands)
    why = inquiry.stop_reason(sig, n)
    if why:
        s["imcs_stop"] = {"after": n, "reason": why, "diagnosis": sig["entity"], "p": sig["p"],
                          "best_share": round(sig["share"], 3)}
        return None
    sym, source, model_q = cands[0][0], "知识库", ""
    if FOLLOWUP_PICKER == "question_model" and sym not in inquiry.DANGER:
        pick = imcs_model.ask(_text(s), known, cands)
        if pick:
            sym, source, model_q = pick["symptom"], "本地问诊模型（从知识库候选中选）", pick["question"]
    share = next(c[1] for c in cands if c[0] == sym)
    q = inquiry.PHRASE.get(sym)
    if not q and model_q and len(model_q) <= 40 and not FORBIDDEN.search(model_q):
        q = model_q
    return [sym, q or inquiry.phrase(sym), inquiry.IMCS_FEATURE.get(sym), round(share, 3), source]


def _imcs_item(s, i):
    """Follow-up i, decided when it is first needed, i.e. after every earlier answer is in."""
    plan = s.setdefault("imcs_plan", [])
    if i < len(plan):
        return plan[i]
    if i > len(plan) or (plan and plan[-1] is None):
        return None
    plan.append(_choose_followup(s))
    return plan[i]


def _imcs_q(i):
    def text(s):
        return _imcs_item(s, i)[1]           # the question only; why it was chosen is logged in imcs_plan
    return {"id": f"q_imcs{i + 1}", "when": lambda s: _imcs_item(s, i) is not None, "text": text,
            "options": [_opt("no", "没有"), _opt("yes", "有"), _opt("unsure", "不确定")], "imcs": i}


# Each question: id, when(state) -> bool, text(state) -> str, options, slot (free-text answer target)
QUESTIONS = [
    {"id": "q_age", "when": lambda s: s.get("age_months") is None,
     "text": lambda s: "孩子多大了？（例如：8 个月、3 岁半、出生 20 天）", "options": [], "slot": "age"},
    # child memory (agents/memory.py): a recent consultation of this child -> same illness? -> re-check what it had
    {"id": "q_mem_same", "when": lambda s: (s.get("memory") or {}).get("episode") and "same_illness" not in s["memory"],
     "text": lambda s: _mem_same_text(s),
     "options": [_opt("same", "是，同一次生病（接着上次）"), _opt("new", "不是，这次是新的问题")]},
    {"id": "q_mem_recheck", "when": lambda s: (s.get("memory") or {}).get("recheck") and "rechecked" not in s["memory"],
     "text": lambda s: memory.recheck_text(s["memory"]["recheck"]),
     "options": [_opt("all", "都还有"), _opt("none", "都好了")]},
    {"id": "q_spirit", "when": lambda s: not _known(s, "drowsy_unrousable", "low_energy", "spirit_ok"),
     "text": lambda s: "孩子现在精神怎么样？",
     "options": [_opt("ok", "和平时差不多", {"spirit_ok": True}),
                 _opt("low", "比平时差，但能叫醒、能玩一会儿", {"low_energy": True}),
                 _opt("bad", "总是昏睡、叫不太醒", {"drowsy_unrousable": True})]},
    {"id": "q_feeding", "when": lambda s: not _known(s, "poor_feeding", "cannot_drink", "feeding_ok"),
     "text": lambda s: "吃奶 / 吃饭、喝水怎么样？",
     "options": [_opt("ok", "和平时差不多", {"feeding_ok": True}),
                 _opt("less", "比平时少", {"poor_feeding": True}),
                 _opt("none", "完全喂不进", {"cannot_drink": True})]},
    {"id": "q_breath",
     "when": lambda s: (any(_f(s).get(k) for k in RESP_KEYS) or _f(s).get("fever"))
     and not _known(s, "breathing_difficulty", "fast_breathing", "breath_ok"),
     "text": lambda s: "孩子呼吸怎么样？安静时有没有喘得快、吸气时胸口凹进去？",
     "options": [_opt("ok", "和平时一样", {"breath_ok": True}),
                 _opt("fast", "好像比平时快", {"fast_breathing": True}),
                 _opt("hard", "很费力、胸口凹陷或嘴唇发紫", {"breathing_difficulty": True})]},
    {"id": "q_urine",
     "when": lambda s: (any(_f(s).get(k) for k in ("vomiting", "diarrhea", "fever", "poor_feeding"))
                        or (s.get("age_months") or 99) < 12) and not _known(s, "low_urine", "dehydration_signs", "urine_ok"),
     "text": lambda s: "今天的尿量和平时比怎么样？",
     "options": [_opt("ok", "差不多", {"urine_ok": True}),
                 _opt("less", "明显少了", {"low_urine": True}),
                 _opt("none", "很久没尿、哭时没眼泪", {"dehydration_signs": True})]},
    {"id": "q_temp", "when": lambda s: _f(s).get("fever") and _f(s).get("temp_max") is None,
     "text": lambda s: "最高烧到多少度？（可以直接输入，例如 38.6）",
     "options": [_opt("t1", "37.5–38℃", {"temp_max": 37.8}), _opt("t2", "38–39℃", {"temp_max": 38.6}),
                 _opt("t3", "39–40℃", {"temp_max": 39.5}), _opt("t4", "40℃ 以上", {"temp_max": 40.3}),
                 _opt("unk", "没量过", {"temp_unknown": True})]},
    {"id": "q_fever_days", "when": lambda s: _f(s).get("fever") and _f(s).get("fever_days") is None,
     "text": lambda s: "已经烧了几天？",
     "options": [_opt("d0", "不到 1 天", {"fever_days": 0.5}), _opt("d1", "1–2 天", {"fever_days": 1.5}),
                 _opt("d3", "3–4 天", {"fever_days": 3.5}), _opt("d5", "5 天及以上", {"fever_days": 5})]},
    {"id": "q_vomit",
     "when": lambda s: _f(s).get("vomiting") and not _known(s, "vomit_times", "vomit_all"),
     "text": lambda s: "一天吐几次？喝水能喝下去吗？",
     "options": [_opt("v1", "1–2 次，能喝水", {"vomit_times": 2}), _opt("v3", "3 次以上，能喝少量", {"vomit_times": 4}),
                 _opt("all", "吃什么吐什么", {"vomit_all": True})]},
    {"id": "q_diarrhea",
     "when": lambda s: _f(s).get("diarrhea") and not _known(s, "diarrhea_times"),
     "text": lambda s: "一天拉几次？大便里有没有血？",
     "options": [_opt("lt5", "5 次以下，没有血", {"diarrhea_times": 3}), _opt("ge6", "6 次及以上，没有血", {"diarrhea_times": 7}),
                 _opt("blood", "有血丝", {"bloody_stool": True}), _opt("jelly", "果酱样或黑色大便", {"currant_jelly": True})]},
    {"id": "q_rash", "when": lambda s: (_f(s).get("rash") or _f(s).get("rash_blisters")) and not _known(s, "rash_nonblanching", "rash_blanch_ok"),
     "text": lambda s: "用手指按压皮疹，皮疹会褪色吗？",
     "options": [_opt("fade", "会褪色", {"rash_blanch_ok": True}),
                 _opt("nofade", "不褪色 / 有出血点", {"rash_nonblanching": True}),
                 _opt("unsure", "不确定", {"rash_blanch_unknown": True})]},
    {"id": "q_hfmd", "when": lambda s: (_f(s).get("rash_blisters") or _f(s).get("hfmd_mentioned"))
     and not _known(s, "startle_tremor", "hfmd_screen_ok"),
     "text": lambda s: "有没有容易受惊、手脚抖动、精神差或呕吐？",
     "options": [_opt("no", "都没有", {"hfmd_screen_ok": True}), _opt("yes", "有其中一项", {"startle_tremor": True})]},
    {"id": "q_onset", "when": lambda s: not _known(s, "symptom_days", "fever_days"),
     "text": lambda s: "这次不舒服是从什么时候开始的？",
     "options": [_opt("today", "今天", {"symptom_days": 0.5}), _opt("d2", "1–2 天", {"symptom_days": 1.5}),
                 _opt("d6", "3–6 天", {"symptom_days": 4}), _opt("w1", "一周及以上", {"symptom_days": 7})]},
    *[_imcs_q(i) for i in range(MAX_FOLLOWUPS)],
    {"id": "q_meds", "when": lambda s: "meds" not in s["slots"],
     "text": lambda s: (f"上次建议了：{'、'.join(s['memory']['episode']['meds'])}。这几天用了哪些药？效果怎么样？"
                        if (s.get("memory") or {}).get("same_illness") and s["memory"]["episode"].get("meds")
                        else "这次生病已经用过什么药吗？"),
     "options": [_opt("none", "没用过药", slot="未用药")], "slot": "meds"},
    {"id": "q_tests", "when": lambda s: "tests" not in s["slots"],
     "text": lambda s: "这次做过检查吗（比如血常规、拍片）？结果怎么样？",
     "options": [_opt("none", "没做过", slot="未做检查")], "slot": "tests"},
    {"id": "q_allergy", "when": lambda s: "allergy" not in s["slots"],
     "text": lambda s: (f"记录显示孩子有：{'、'.join(s['known_allergies'])}。还有其他药物或食物过敏吗？"
                        if s.get("known_allergies") else "孩子有没有药物或食物过敏？"),
     "options": [_opt("none", "没有（其他）过敏", slot="无（其他）过敏")], "slot": "allergy"},
    {"id": "q_weight", "when": lambda s: "weight" not in s["slots"],
     "text": lambda s: "孩子现在体重大约多少公斤？（退烧药等按体重算剂量，不清楚可以跳过）",
     "options": [_opt("unk", "不清楚", slot="不清楚")], "slot": "weight"},
]
QBANK = {q["id"]: q for q in QUESTIONS}


# ---------------------------------------------------------------- helpers
def parse_age(text):
    """'8 个月' / '3 岁半' / '出生 20 天' -> months."""
    t = text or ""
    m = re.search(r"(\d+(?:\.\d+)?|[一二两三四五六七八九十半]+)\s*(岁半?|周岁|个半月|个多?月|月|天|周)", t)
    if not m:
        return None
    n = cn_num(m.group(1))
    unit = m.group(2)
    if n is None:
        return None
    if "岁" in unit:
        return n * 12 + (6 if unit.endswith("半") else 0)
    if "月" in unit:
        return n + (0.5 if unit.startswith("个半") else 0)
    if unit == "天":
        return round(n / 30, 2)
    if unit == "周":
        return round(n / 4.3, 2)
    return None


def _add_evidence(state, key, src, text):
    state["evidence"].setdefault(key, []).append({"src": src, "text": text})


def _merge_extracted(state, text, src, use_llm=True):
    ex = extract(text)
    for k, v in ex["features"].items():
        if k not in state["features"] or (v is True and not state["features"].get(k)):
            state["features"][k] = v
            _add_evidence(state, k, src, ex["evidence"].get(k, text))
    if use_llm and settings.llm_ready():
        _llm_merge(state, text, src)


def _llm_merge(state, text, src):
    """Optional: LLM proposes extra features from free text; only additions are accepted."""
    allowed = sorted(LABELS)
    try:
        out = llm.chat_json([
            {"role": "system", "content": "你是儿科预问诊信息抽取器。只根据家长原文抽取症状，不推断诊断，不给建议。"
                                          "只输出 JSON：{\"features\": {键: true 或数字}}，键必须来自给定列表；否定的症状不要输出。"},
            {"role": "user", "content": f"可用键：{', '.join(allowed)}\n" + llm.quoted(text)}], max_tokens=400)
        for k, v in (out.get("features") or {}).items():
            if k in LABELS and k not in state["features"] and v not in (None, False, ""):
                state["features"][k] = v
                _add_evidence(state, k, src + "（LLM 抽取）", text[:60])
    except Exception as e:                         # network, quota, bad JSON: keep the rule result
        state.setdefault("warnings", []).append(f"LLM 抽取失败，已使用规则结果：{type(e).__name__}")


def _a2_check(state, after):
    t = triage(state["features"], state.get("age_months"))
    prev = state.get("triage", {}).get("level", 4)
    new = [r for r in t["reasons"] if r["rule"] not in {x["rule"] for x in state.get("triage", {}).get("reasons", [])}]
    state["triage"] = t
    state["a2_log"].append({"after": after, "level": t["level"], "new_reasons": [r["text"] for r in new]})
    if t["level"] == 1:
        state["phase"] = "emergency"
    return t["level"] < prev


def _next_question(state):
    if state["phase"] != "asking":
        return None
    for q in QUESTIONS:
        if q["id"] in state["asked"]:
            continue
        try:
            if q["when"](state):
                return q
        except (TypeError, KeyError):
            continue
    return None


def _question_payload(q, state):
    return {"qid": q["id"], "text": q["text"](state),
            "options": [{"id": o["id"], "label": o["label"]} for o in q["options"]],
            "free_text": True, "index": len(state["asked"]) + 1}


# ---------------------------------------------------------------- public API
def start(member_id, form: dict, free_text: str = "", age_months=None) -> dict:
    m = family.member(int(member_id)) if member_id else None
    hist = family.family_history(int(member_id)) if m else {"allergies": [], "own_history": [], "tell_doctor": []}
    state = {
        "member_id": m["id"] if m else None,
        "member_name": m["name"] if m else "孩子",
        "sex": m["sex"] if m else None,
        "age_months": age_months if age_months is not None else (m["age_months"] if m else None),
        "features": {}, "evidence": {}, "free_text": free_text or "",
        "asked": [], "transcript": [], "slots": {}, "a2_log": [], "phase": "asking",
        "known_allergies": [c["name"] for c in hist["allergies"]],
        "known_history": [c["name"] + ("（已好转）" if c["status"] == "resolved" else "") for c in hist["own_history"]],
    }
    _recall(state)
    for k, v in (form or {}).items():
        if k not in LABELS or v in (None, "", False):
            continue
        if isinstance(v, str):
            try:
                v = float(v)
            except ValueError:
                v = True
        state["features"][k] = v
        _add_evidence(state, k, "表格", LABELS[k] + (f"：{v}" if not isinstance(v, bool) else ""))
    if state["features"].get("temp_max", 0) >= 37.5:
        state["features"]["fever"] = True
    if free_text:
        _merge_extracted(state, free_text, "家长描述", use_llm=False)
        # the cloud LLM and the local model read the parent's words before A1 asks. When the rules already see a
        # danger sign the consult ends now: the local model is skipped (it only avoids re-asking) and the LLM reading
        # moves to the diagnosis step (estimate()), so the diagnosis list and "go to hospital now" come ~15-35 s sooner
        if triage(state["features"], state.get("age_months"))["level"] > 1:
            if settings.llm_ready():
                _llm_merge(state, free_text, "家长描述")
            ex = imcs_model.extract(free_text)
            if ex:
                state["imcs_extracted"] = ex
        elif settings.llm_ready():
            state["llm_merge_later"] = True
    _a2_check(state, "start")
    cid = storage.execute("INSERT INTO consults(member_id, state_json, created_at, updated_at) VALUES(?,?,?,?)",
                          (state["member_id"], "{}", storage.now(), storage.now()))
    state["consult_id"] = cid
    return _respond(state)


def answer(consult_id: int, qid: str, option_id: str = None, text: str = "") -> dict:
    rec = storage.row("SELECT * FROM consults WHERE id=?", (consult_id,))
    if not rec:
        raise KeyError("consult not found")
    state = json.loads(rec["state_json"])
    if state["phase"] != "asking":
        return _respond(state)
    q = QBANK.get(qid)
    if not q or qid in state["asked"]:
        return _respond(state)
    state["asked"].append(qid)
    opt = next((o for o in q["options"] if o["id"] == option_id), None)
    shown = opt["label"] if opt else (text or "（未回答）")
    state["transcript"] += [{"role": "a1", "qid": qid, "text": q["text"](state)}, {"role": "parent", "text": shown}]
    src = f"回答：{q['text'](state)[:18]}…"
    if qid == "q_mem_same":
        _mem_same(state, bool(opt and opt["id"] == "same"))
    if opt:
        for k, v in opt["updates"].items():
            state["features"][k] = v
            _add_evidence(state, k, src, opt["label"])
    if "imcs" in q:
        item = _imcs_item(state, q["imcs"])
        if item:
            sym, _, feat, _, _ = item
            state.setdefault("imcs_answers", {})[sym] = opt["label"] if opt else (text.strip() or "未回答")
            if opt and opt["id"] == "yes" and feat:
                state["features"][feat] = True
                _add_evidence(state, feat, src, f"{sym}：有")
    if opt and opt.get("slot") and q.get("slot"):
        state["slots"][q["slot"]] = opt["slot"]
    if text:
        if q.get("slot") == "age":
            a = parse_age(text)
            if a is not None:
                state["age_months"] = a
                _add_evidence(state, "age", src, text)
        elif q.get("slot"):
            state["slots"][q["slot"]] = text.strip()
            _merge_extracted(state, text, src)
        else:
            _merge_extracted(state, text, src)
    if q.get("slot") and q["slot"] not in state["slots"] and q["slot"] != "age":
        state["slots"][q["slot"]] = shown
    if qid == "q_mem_recheck":                  # after the words were read: what the parent says is gone wins
        _mem_recheck(state, opt["id"] if opt else None, text)
    _a2_check(state, qid)
    return _respond(state)


def skip_to_result(consult_id: int) -> dict:
    rec = storage.row("SELECT * FROM consults WHERE id=?", (consult_id,))
    state = json.loads(rec["state_json"])
    if state["phase"] == "asking":
        state["phase"] = "done"
    return _respond(state)


def _respond(state) -> dict:
    q = _next_question(state)
    if q is None and state["phase"] == "asking":
        state["phase"] = "done"
    result = None
    if state["phase"] in ("done", "emergency"):
        result = finalize(state)
    storage.execute("UPDATE consults SET state_json=?, result_json=?, updated_at=? WHERE id=?",
                    (json.dumps(state, ensure_ascii=False), json.dumps(result, ensure_ascii=False) if result else None,
                     storage.now(), state["consult_id"]))
    return {"consult_id": state["consult_id"], "phase": state["phase"],
            "triage_level": state["triage"]["level"], "triage_title": state["triage"]["title"],
            "question": _question_payload(q, state) if q and state["phase"] == "asking" else None,
            "a2_log": state["a2_log"][-1:], "result": result}


# ---------------------------------------------------------------- record draft + A2 review
def _ev(state, *keys):
    out = []
    for k in keys:
        for e in state["evidence"].get(k, []):
            out.append(f"{e['src']}：{e['text']}")
    return out


SYMPTOM_ORDER = ["fever", "cough", "wheeze", "vomiting", "diarrhea", "rash", "rash_blisters", "abdominal_pain",
                 "runny_nose", "nasal_congestion", "sore_throat", "ear_pain", "red_eye", "headache", "constipation",
                 "head_injury", "burn", "jaundice", "dysuria", "itching"]
SHORT = {"fever": "发热", "cough": "咳嗽", "wheeze": "喘息", "vomiting": "呕吐", "diarrhea": "腹泻", "rash": "皮疹",
         "rash_blisters": "疱疹", "abdominal_pain": "腹痛", "runny_nose": "流涕", "nasal_congestion": "鼻塞",
         "sore_throat": "咽痛", "ear_pain": "耳痛", "red_eye": "眼红", "headache": "头痛", "constipation": "便秘",
         "head_injury": "头部外伤", "burn": "烫伤", "jaundice": "皮肤发黄", "dysuria": "排尿不适", "itching": "瘙痒"}


def _fmt_days(d):
    if d is None:
        return ""
    return "不到 1 天" if d < 1 else f"{d:g} 天"


def draft_record(state) -> list:
    f = state["features"]
    sections = []
    syms = [k for k in SYMPTOM_ORDER if f.get(k)]
    days = f.get("fever_days") or f.get("symptom_days")
    chief = "、".join(SHORT[k] for k in syms[:3]) or "家长描述的不适"
    sections.append({"title": "主诉", "lines": [{"text": f"{chief}{(' ' + _fmt_days(days)) if days else ''}。",
                                                "evidence": _ev(state, *syms[:3], "fever_days", "symptom_days")}]})
    hpi = []
    if f.get("fever"):
        t = f.get("temp_max")
        hpi.append({"text": f"发热{('，已 ' + _fmt_days(f.get('fever_days'))) if f.get('fever_days') is not None else ''}"
                            f"{('，最高体温 ' + format(t, 'g') + '℃') if t else '，体温未测量'}。",
                    "evidence": _ev(state, "fever", "temp_max", "fever_days")})
    for k in syms:
        if k == "fever":
            continue
        extra = ""
        if k == "cough" and f.get("cough_days"):
            extra = f"，约 {f['cough_days']:g} 天"
        if k == "vomiting" and f.get("vomit_times"):
            extra = f"，每天约 {f['vomit_times']:g} 次"
        if k == "diarrhea" and f.get("diarrhea_times"):
            extra = f"，每天约 {f['diarrhea_times']:g} 次"
        hpi.append({"text": f"伴{SHORT[k]}{extra}。", "evidence": _ev(state, k, "cough_days", "vomit_times", "diarrhea_times")})
    for k in sorted(DANGER_KEYS | {"low_energy", "poor_feeding", "low_urine", "fast_breathing", "startle_tremor"}):
        if f.get(k) is True:
            hpi.append({"text": f"家长报告：{LABELS.get(k, k)}。", "evidence": _ev(state, k)})
    ans = state.get("imcs_answers") or {}
    if ans:
        groups = [("有", [s for s, w in ans.items() if w == "有"]), ("没有", [s for s, w in ans.items() if w == "没有"]),
                  ("不确定", [s for s, w in ans.items() if w == "不确定"])]
        bits = [f"{w}：{'、'.join(x)}" for w, x in groups if x]
        if bits:
            hpi.append({"text": "追问结果（" + "；".join(bits) + "）。", "evidence": ["回答：追问"]})
    general = []
    for pos, neg, name in (("low_energy", "spirit_ok", "精神"), ("poor_feeding", "feeding_ok", "进食"),
                           ("low_urine", "urine_ok", "尿量"), ("fast_breathing", "breath_ok", "呼吸")):
        if f.get(neg):
            general.append(f"{name}与平时相仿")
    if general:
        hpi.append({"text": "一般情况：" + "，".join(general) + "。",
                    "evidence": _ev(state, "spirit_ok", "feeding_ok", "urine_ok", "breath_ok")})
    if state.get("free_text"):
        hpi.append({"text": f"家长原话：“{state['free_text'][:200]}”", "evidence": ["家长描述"]})
    mem = state.get("memory") or {}
    if mem.get("same_illness"):                          # a return visit: the course of the illness
        ep, rc = mem["episode"], mem.get("rechecked") or {}
        had = "、".join(map(inquiry.show, ep["has"][:5])) or "不适"
        bits = [f"复诊：同一次生病的第 {mem.get('visit', 2)} 次问诊，上次 {ep['date'][:10]}（{had}"
                f"{('，当时考虑' + ep['diagnosis']) if ep.get('diagnosis') else ''}）"]
        for word, lab in (("仍有", "1"), ("已好转", "0"), ("不确定", "2")):
            xs = [inquiry.show(s) for s, v in rc.items() if v == lab]
            if xs:
                bits.append(f"{word}：{'、'.join(xs)}")
        hpi.append({"text": "；".join(bits) + "。", "evidence": ["上次问诊记录", "回答：复诊确认"]})
    sections.append({"title": "现病史", "lines": hpi or [{"text": "（家长未提供更多信息）", "evidence": []}]})
    hist = list(state.get("known_history") or [])
    if _wheeze_count(state) >= 2:
        hist.append(f"一年内第 {_wheeze_count(state)} 次因喘息问诊（PediaMind 问诊记录）")
    sections.append({"title": "既往史", "lines": [{"text": "；".join(hist) + "。" if hist else "家长未报告慢性病史（建议医生核实）。",
                                                 "evidence": ["家庭健康档案"] if hist else []}]})
    allergy = list(state.get("known_allergies") or [])
    if state["slots"].get("allergy") and state["slots"]["allergy"] not in ("无（其他）过敏",):
        allergy.append(state["slots"]["allergy"])
    sections.append({"title": "过敏史", "lines": [{"text": ("；".join(allergy) + "。") if allergy else "否认药物及食物过敏（家长自述）。",
                                                 "evidence": ["家庭健康档案", "回答：过敏"] if allergy else ["回答：过敏"]}]})
    if state.get("member_id"):
        fh = family.family_history(state["member_id"])["tell_doctor"]
        lines = [{"text": f"{x['relation']}：{x['condition']}{'（已好转）' if x['status'] == 'resolved' else ''}。",
                  "evidence": ["家庭健康图谱"]} for x in fh]
        sections.append({"title": "家族史", "lines": lines or [{"text": "家庭健康图谱中未记录需要特别告知的家族史。", "evidence": []}]})
    sections.append({"title": "用药情况（家长自述，仅记录）",
                     "lines": [{"text": state["slots"].get("meds", "未询问") + "。", "evidence": ["回答：用药"]}]})
    sections.append({"title": "已做检查", "lines": [{"text": state["slots"].get("tests", "未询问") + "。", "evidence": ["回答：检查"]}]})
    w = state["slots"].get("weight")
    if (state.get("memory") or {}).get("weight"):
        w = f"{w}（{state['memory']['weight']['date']} 记录）"
    sections.append({"title": "基本信息", "lines": [{"text": f"{state['member_name']}，{state.get('sex') or '性别未填'}，"
                                                         f"{storage.age_label(state.get('age_months'))}，体重：{w or '未提供'}。",
                                                 "evidence": ["家庭健康档案"]}]})
    return sections


FORBIDDEN = re.compile(r"诊断为|确诊|考虑为|建议(服用|口服|使用|吃).{0,12}(药|片|颗粒|糖浆|胶囊|滴剂)|每次.{0,4}(片|毫升|ml|mg)|毫克")


def a2_review(state, sections) -> dict:
    f = state["features"]
    checks, removed, missing = [], [], []
    for sec in sections:
        keep = []
        for line in sec["lines"]:
            generated = not line["text"].startswith("家长原话") and "家长自述" not in sec["title"]
            if generated and FORBIDDEN.search(line["text"]):
                removed.append(line["text"])
                continue
            if generated and not line["evidence"] and "未" not in line["text"]:
                line["text"] += "（缺少依据，请医生核实）"
            keep.append(line)
        sec["lines"] = keep
    if f.get("fever") and not f.get("temp_max"):
        missing.append("最高体温")
    if f.get("fever") and f.get("fever_days") is None:
        missing.append("发热天数")
    if state.get("age_months") is None:
        missing.append("年龄")
    if any(f.get(k) for k in RESP_KEYS) and not _known(state, "breath_ok", "fast_breathing", "breathing_difficulty", "rr"):
        missing.append("呼吸情况（建议医生数呼吸频率）")
    if state["slots"].get("weight") in (None, "不清楚"):
        missing.append("体重")
    if (state.get("age_months") or 99) < 3:
        checks.append("不满 3 个月的婴儿，任何发热都应尽快就医，已在分诊中按更严格标准处理。")
    checks.append(f"A2 共进行了 {len(state['a2_log'])} 次安全复核，最终分级：{state['triage']['title']}。")
    if removed:
        checks.append(f"已删除 {len(removed)} 句诊断性或用药建议的表述。")
    checks.append("草稿中每一句都标注了来源（表格勾选、家长回答或家庭健康档案），没有来源的句子已标记待核实。")
    return {"checks": checks, "removed": removed, "missing": missing}


def finalize(state) -> dict:
    if "ai_draft" not in state and state["phase"] != "emergency" and imcs_model.ready():
        ai = imcs_model.draft(state, FORBIDDEN)       # local model: a second draft, may add symptoms
        if ai and not ai.get("error"):
            ai["added"] = imcs_model.merge(state, ai)
            if ai["added"]:
                _a2_check(state, "local_model")      # rules decide; an added danger sign can only raise urgency
                if state["phase"] == "emergency":
                    ai["note"] = "本地模型补充的症状触发了危险信号，A2 已提高紧急程度。"
        state["ai_draft"] = ai
    t = state["triage"]
    state["known_final"] = _inquiry_known(state)     # remembered for later consultations (agents/memory.py)
    dx = _diagnosis(state)
    sections = draft_record(state)
    if dx["status"] == "ok":                         # a doctor's record ends with the diagnosis
        sections.append(_dx_section(dx))
    review = a2_review(state, sections)
    dept = recommend(state["features"], state.get("age_months"), t["level"])
    return {
        "consult_id": state.get("consult_id"),
        "medication": _medication(state, dx),
        "memory": _memory_result(state),
        "member": {"id": state.get("member_id"), "name": state["member_name"],
                   "age_label": storage.age_label(state.get("age_months"))},
        "summary": _summary(state),
        "diagnosis": dx,
        "triage": t,
        "department": dept,
        "record_draft": sections,
        "a2_review": review,
        "transcript": state["transcript"],
        "stopped_early": state["phase"] == "emergency",
        "questions_asked": len(state["asked"]),
        "ai_draft": state.get("ai_draft"),
    }


def _medication(state, dx) -> dict:
    """用药建议: the medication model says which drug classes a doctor would use; doses, age limits and cautions come
    from knowledge/medication.py (sourced), computed from the child's weight. Drugs are listed at every triage level;
    with danger signs the card also says to go to hospital now."""
    known = _inquiry_known(state)
    probs = medication.predict(known, _text(state)) or {}
    age = state.get("age_months")
    allergies = list(state.get("known_allergies") or [])
    said = state["slots"].get("allergy")
    if said and not said.startswith("无") and said not in ("没有", "无过敏"):
        allergies.append(said)
    classes = medication.suggest(probs)
    # guideline rail: oral rehydration for diarrhea (WHO plan A), which the online doctors in the data rarely mention
    guide = ["口服补液盐"] if known.get("腹泻") == "1" or state["features"].get("diarrhea") else []
    classes = [c for c in classes if c not in guide][:4 - len(guide)] + guide
    out = medication.card(classes, probs, state["triage"]["level"],
                          medication.parse_weight(state["slots"].get("weight"), age), age, allergies,
                          (dx.get("primary") or {}).get("disease") if dx.get("status") == "ok" else None)
    for it in out["items"]:
        it["guideline"] = it["class"] in guide
    out["method"] = "PediaMind 用药模型（学习真实儿科问诊里医生的用药）+ 指南和说明书的剂量"
    return out


def _dx_section(dx) -> dict:
    ev = [dx["method"] + "（问诊结束时）"] + (["本地儿科模型复核：" + dx["review"]["verdict"]] if dx.get("review") else [])
    names = [dx["primary"]["name"]] + [x["name"] for x in dx["others"]]
    lines = [{"text": f"{i + 1}. {n}", "evidence": ev} for i, n in enumerate(names)]
    if dx["differential"]:
        lines.append({"text": "鉴别诊断：" + "、".join(x["name"] for x in dx["differential"]) + "。", "evidence": ev})
    return {"title": "初步诊断", "lines": lines}


def estimate(consult_id: int) -> dict:
    """Second step of a diagnosis beyond the 10 common diseases: the page (diagnosis list + seek-care advice) is
    already shown, the cloud LLM's probabilities come now (it can take 10-60 s when the provider is busy)."""
    rec = storage.row("SELECT * FROM consults WHERE id=?", (consult_id,))
    if not rec or not rec["result_json"]:
        raise KeyError("consult not found")
    state, res = json.loads(rec["state_json"]), json.loads(rec["result_json"])
    if (res.get("diagnosis") or {}).get("pending"):
        if state.pop("llm_merge_later", False):     # the LLM reading of the parent's words skipped at the start
            _llm_merge(state, state.get("free_text") or "", "家长描述")
        dx = _diagnosis(state, llm_now=True)
        res["diagnosis"] = dx
        res["record_draft"] = [s for s in res["record_draft"] if s["title"] != "初步诊断"] + [_dx_section(dx)]
        storage.execute("UPDATE consults SET state_json=?, result_json=?, updated_at=? WHERE id=?",
                        (json.dumps(state, ensure_ascii=False), json.dumps(res, ensure_ascii=False), storage.now(), consult_id))
    return {"consult_id": consult_id, "diagnosis": res.get("diagnosis"), "record_draft": res["record_draft"]}


# how serious, by the final triage level (the seek-care advice at the end of the page says what to do)
SEVERITY = {1: "危重：有危险信号，需要立即就医", 2: "需要重视：有需要 24 小时内就医的表现", 3: "轻到中度：目前没有危险信号，需要门诊就诊",
            4: "轻症：目前没有危险信号，可以在家护理观察"}
GENERAL_OK = (("spirit_ok", "精神"), ("feeding_ok", "进食"), ("breath_ok", "呼吸"), ("urine_ok", "尿量"))
OK_COVERED = {"精神软", "食欲不振", "呼吸困难", "尿量减少"}      # said as "精神、进食与平时相仿" instead


# ---------------------------------------------------------------- child memory (agents/memory.py)
def _recall(state):
    """What is remembered about this child: a fresh weight, the last consultation (maybe the same illness), earlier
    wheezing illnesses. Danger signs are never carried over: the screening questions are asked again."""
    mid = state.get("member_id")
    if not mid:
        return
    mem = {"wheeze_before": memory.wheeze_illnesses(mid)}
    w = memory.weight(mid, state.get("age_months"))
    if w:
        state["slots"]["weight"] = f"{w['kg']:g} kg"
        mem["weight"] = w
    ep = memory.last_episode(mid)
    if ep:
        prev, res = ep["state"], ep["result"] or {}
        pm = prev.get("memory") or {}
        known = prev.get("known_final") or _inquiry_known(prev)
        f = prev.get("features") or {}
        mem["episode"] = {
            "consult_id": ep["consult_id"], "date": ep["created_at"][:16], "days_ago": ep["days_ago"],
            "visit": pm.get("visit", 1) if pm.get("same_illness") else 1,
            "known": known, "has": [s for s, lab in known.items() if lab == "1"],
            "diagnosis": ((res.get("diagnosis") or {}).get("primary") or {}).get("name"),
            "free_text": _text(prev),
            "durations": {k: f[k] for k in memory.DURATION_KEYS
                          if isinstance(f.get(k), (int, float)) and not isinstance(f.get(k), bool)},
            "meds": [it["class"] for it in (res.get("medication") or {}).get("items", [])],
            "allergy": (prev.get("slots") or {}).get("allergy"), "weight": (prev.get("slots") or {}).get("weight"),
        }
    state["memory"] = mem


def _mem_same_text(s) -> str:
    ep = s["memory"]["episode"]
    when = "今天早些时候" if ep["days_ago"] < 1 else f"{round(ep['days_ago'])} 天前"
    what = "、".join(inquiry.show(x) for x in ep["has"][:5]) or "孩子不舒服"
    dx = f"，当时考虑{ep['diagnosis']}" if ep.get("diagnosis") else ""
    return f"{when}（{ep['date'][5:10]}）问过一次：{what}{dx}。这次是同一次生病吗？"


def _mem_same(state, same: bool):
    """Same illness: start from what was learned last time (memory.carry); the days add up after the re-check."""
    mem = state["memory"]
    mem["same_illness"] = same
    if not same:
        return
    ep = mem["episode"]
    mem["visit"] = ep["visit"] + 1
    now = [s for s, lab in _inquiry_known(state).items() if lab == "1"]       # what the parent says now
    state["memory_known"], mem["recheck"] = memory.carry(ep["known"], main=now)
    for slot in ("allergy", "weight"):                                         # asked last time, still valid
        v = ep.get(slot)
        if v and slot not in state["slots"] and (slot != "weight" or medication.parse_weight(v, state.get("age_months"))):
            state["slots"][slot] = v
    if not mem["recheck"]:
        mem["rechecked"] = {}
        _mem_days(state)


def _mem_recheck(state, option, text):
    mem = state["memory"]
    rc = mem["recheck"]
    still = ({s: "1" for s in rc} if option == "all" else {s: "0" for s in rc} if option == "none"
             else memory.read_recheck(rc, text))
    memory.apply_recheck(state["memory_known"], rc, still)
    mem["rechecked"] = {s: state["memory_known"][s] for s in rc}
    for s in rc:                                       # still there: back into this visit's findings; gone: out
        feat = inquiry.IMCS_FEATURE.get(s)
        if not feat:
            continue
        if state["memory_known"][s] == "1" and not state["features"].get(feat):
            state["features"][feat] = True
            _add_evidence(state, feat, "上次问诊，家长确认仍有", inquiry.show(s))
        elif state["memory_known"][s] == "0" and state["features"].get(feat) is True:
            state["features"][feat] = False
    _mem_days(state)


def _mem_days(state):
    """How long the child has been ill = last time's days + the days since (fever days only while it goes on)."""
    ep = state["memory"]["episode"]
    fever = _inquiry_known(state).get("发热") == "1"
    for k, v in memory.add_days(ep["durations"], ep["days_ago"], fever).items():
        if k not in state["features"]:                 # what the parent says now wins
            state["features"][k] = v
            _add_evidence(state, k, "上次问诊 + 间隔天数",       # symptom_days may come from the longest symptom
                          f"上次 {round(v - ep['days_ago'], 1):g} 天，已过 {ep['days_ago']:g} 天")


def _wheeze_count(state):
    """This wheezing illness and the earlier ones within a year (a return visit is the same illness)."""
    mem = state.get("memory") or {}
    now = state["features"].get("wheeze") or _inquiry_known(state).get("喘息") == "1"
    if not now or mem.get("same_illness"):
        return 0
    return mem.get("wheeze_before", 0) + 1


def _memory_result(state):
    """The 孩子档案 card: return visit, recurrent wheeze, weight from the file, what can be remembered."""
    mem = state.get("memory") or {}
    if not state.get("member_id"):
        return None
    out = {}
    if mem.get("same_illness"):
        ep = mem["episode"]
        rc = mem.get("rechecked") or {}
        out["episode"] = {"visit": mem.get("visit", 2), "date": ep["date"], "days_ago": ep["days_ago"],
                          "diagnosis": ep.get("diagnosis"), "consult_id": ep["consult_id"],
                          "still": [inquiry.show(s) for s, lab in rc.items() if lab == "1"],
                          "gone": [inquiry.show(s) for s, lab in rc.items() if lab == "0"],
                          "unsure": [inquiry.show(s) for s, lab in rc.items() if lab == "2"],
                          "days": {k: state["features"].get(k) for k in memory.DURATION_KEYS
                                   if state["features"].get(k) is not None}}
    n = _wheeze_count(state)
    if n >= memory.RECURRENT_WHEEZE:
        out["wheeze"] = {"n": n, "text": f"记录里这是一年内第 {n} 次因为喘息问诊。反复喘息需要请儿科医生评估是否为哮喘，"
                                         "就诊时请把这几次的情况告诉医生。"}
    if mem.get("weight"):
        out["weight"] = mem["weight"]
    else:
        kg = medication.parse_weight(state["slots"].get("weight"), state.get("age_months"))
        if kg:
            out["remember"] = [{"key": "weight_kg", "value": kg, "label": f"体重 {kg:g} kg"}]
    return out or None


def remember(consult_id: int, key: str) -> dict:
    """The parent confirmed: keep this consultation's weight in the child's file (used while fresh)."""
    rec = storage.row("SELECT * FROM consults WHERE id=?", (consult_id,))
    if not rec:
        raise KeyError("consult not found")
    state = json.loads(rec["state_json"])
    if key != "weight_kg" or not state.get("member_id"):
        raise ValueError("nothing to remember")
    kg = medication.parse_weight(state["slots"].get("weight"), state.get("age_months"))
    if not kg:
        raise ValueError("no weight in this consultation")
    memory.remember_weight(state["member_id"], kg, f"consult:{consult_id}", rec["created_at"])
    return {"ok": True, "label": f"体重 {kg:g} kg", "date": rec["created_at"][:10]}


def _summary(state) -> dict:
    """What the consultation found out, in IMCS-21 standard names (for the 问诊小结 card)."""
    known = _inquiry_known(state)
    f = state["features"]
    facts = []
    if state.get("age_months") is not None:
        facts.append("年龄：" + storage.age_label(state["age_months"]))
    if f.get("temp_max"):
        facts.append(f"最高体温 {f['temp_max']:g}℃")
    days = f.get("fever_days") or f.get("symptom_days")
    if days:
        facts.append("病程 " + _fmt_days(days))
    return {"has": [s for s, l in known.items() if l == "1"], "not": [s for s, l in known.items() if l == "0"],
            "unsure": [s for s, l in known.items() if l == "2"], "facts": facts,
            "followups": len(state.get("imcs_answers") or {}), "questions": len(state["asked"]),
            "followup_stop": (state.get("imcs_stop") or {}).get("reason")}


def _basis(state, known, typ) -> list:
    """诊断依据 for the primary diagnosis: what the child has (typical findings first), the course, what is absent."""
    f, show = state["features"], inquiry.show
    pos = [s for s, l in known.items() if l == "1"]
    pos = typ + [s for s in pos if s not in typ]
    facts = []
    if f.get("temp_max"):
        facts.append(f"最高体温 {f['temp_max']:g}℃")
    days = f.get("fever_days") or f.get("symptom_days")
    if days:
        facts.append("病程 " + _fmt_days(days))
    if state.get("age_months") is not None:
        facts.append("年龄 " + storage.age_label(state["age_months"]))
    out = []
    if pos:
        out.append("症状：" + "、".join(map(show, pos[:6])) + ("（" + "，".join(facts) + "）" if facts else "") + "。")
    if typ:
        out.append(f"{'、'.join(map(show, typ))}是这一诊断的典型表现。")
    neg = [show(s) for s, l in known.items() if l == "0" and s not in OK_COVERED][:5]
    ok = [name for k, name in GENERAL_OK if f.get(k)]
    if neg or ok:
        out.append("阴性表现：" + "；".join(([f"没有{'、'.join(neg)}"] if neg else []) + ([f"{'、'.join(ok)}与平时相仿"] if ok else [])) + "。")
    return out


def _diagnosis(state, llm_now=False) -> dict:
    """The diagnosis after the follow-ups, as a doctor writes it, always with how likely each diagnosis is:
    primary diagnosis with its 诊断依据, other diagnoses, differential diagnoses with why each is less likely,
    suggested examinations, severity, and the local pediatric model's independent opinion as a cross-check.

    Within the 10 common diseases (no danger sign, nothing else indicated): inquiry.clinical on the trained
    classifier, probabilities calibrated on dev. Otherwise, a danger sign stopped the consult included: the guideline
    conditions the findings point to (critical_dx) plus the common diseases, weighed by broad_dx. The seek-care
    advice comes after the diagnosis on the page. The LLM step of the second path runs in estimate() (llm_now) so
    an emergency page is not held up by it."""
    known = _inquiry_known(state)
    f, text = state["features"], _text(state)
    probs, method = inquiry.classify(known, text), "PediaMind 诊断模型"
    if probs is None:
        probs, method = {x["disease"]: x["p"] for x in inquiry.diagnose(known, k=10)["top"]}, "PediaMind 相似病例推理"
    ent = inquiry.shown_probs(inquiry.calibrated(probs), None)
    conds = critical_dx.match(f, state.get("age_months"))
    if state["phase"] == "emergency" or conds or not inquiry.covered(known):
        return _broad_diagnosis(state, known, probs, ent, conds, llm_now)
    c = inquiry.clinical(probs, known, cough_days=f.get("cough_days"))
    p = c["primary"]
    P = lambda x: round(ent.get(x["entity"], 0.0), 3)  # noqa: E731
    primary = {"name": p["name"], "disease": p["disease"], "p": P(p), "basis": _basis(state, known, p["typical"])}
    others = [{"name": x["name"], "disease": x["disease"], "p": P(x),
               "basis": [f"孩子有{'、'.join(map(inquiry.show, x['typical']))}，是另一个需要处理的问题。"] if x["typical"] else []}
              for x in c["others"]]
    diff = [{"name": x["name"], "disease": x["disease"], "p": P(x), "reason": x["reason"]} for x in c["differential"]]
    review = _review(state, known, p["disease"], others, diff, ent)
    shown = {p["entity"]: p["name"]}
    rank = sorted(ent.items(), key=lambda kv: -kv[1])
    top = [{"name": shown.get(n, broad_dx.symptom_name(n)), "p": round(v, 3)} for n, v in rank[:4] if v >= 0.02]
    return {"status": "ok", "scope": "common", "method": method, "primary": primary, "others": others,
            "differential": diff, "exams": c["exams"], "severity": SEVERITY.get(state["triage"]["level"]),
            "review": review, "likelihood": top, "other_p": round(max(0.0, 1 - sum(x["p"] for x in top)), 3),
            "probs": {d: round(v, 3) for d, v in sorted(probs.items(), key=lambda kv: -kv[1])}}


def _review(state, known, d0, others, diff, ent):
    """The local pediatric model's own diagnosis, as a cross-check; added as a differential when it differs."""
    local = (state.get("ai_draft") or {}).get("diagnosis") or {}
    if not local.get("text"):
        return None
    cls = local.get("class")
    e = inquiry.CLINICAL.get(cls) if cls else None
    said = f"本地儿科大模型独立读了整段问诊，给出的诊断是“{local['text']}”"
    if e == inquiry.CLINICAL[d0]:
        return {"verdict": "一致", "text": said + "，与主要诊断一致。"}
    if e in [inquiry.CLINICAL[x["disease"]] for x in others]:
        return {"verdict": "与其他诊断一致", "text": said + "，与其他诊断一致。"}
    if e in [inquiry.CLINICAL[x["disease"]] for x in diff]:
        return {"verdict": "列为鉴别诊断", "text": said + "，已列在鉴别诊断中。"}
    if cls in inquiry.SYMPTOM_LEVEL and inquiry._same_problem(cls, d0):
        return {"verdict": "不矛盾", "text": said + "，是同一问题的另一种写法，与主要诊断不矛盾。"}
    if e:
        diff.append({"name": e, "disease": cls, "p": round(ent.get(e, 0.0), 3),
                     "reason": "本地儿科大模型倾向这一诊断；" + inquiry.diff_reason(cls, known)})
        return {"verdict": "列为鉴别诊断", "text": said + "，与主要诊断不同，已补充为鉴别诊断。"}
    return None


def _exam_parts(name: str) -> list:
    """血常规 + C 反应蛋白 + 血培养 -> [血常规, C反应蛋白, 血培养]: an exam whose first part is already listed is
    the same exam said differently (血常规及炎症指标, 血培养, 头颅CT或MRI评估脑部病变)."""
    parts = [x for x in re.split(r"[+＋/、，,及和与（）()]", re.sub(r"\s", "", name)) if x]
    return parts or [name]


def _broad_diagnosis(state, known, probs, ent, conds, llm_now=True) -> dict:
    """Danger signs, or findings beyond the 10 common diseases: the most likely diagnoses with probabilities
    (broad_dx: guideline conditions + common diseases as grounded candidates, specific diagnoses allowed);
    serious guideline conditions the estimate left out are kept as differentials to rule out."""
    by = {c["name"]: c for c in conds}
    pending = not llm_now and settings.llm_ready()   # the page first, the probabilities a moment later (estimate())
    est = broad_dx.estimate(state, known, ent, conds) if llm_now else None
    if est:
        items, other_p, method = est["items"], est["other"], "PediaMind 诊断模型 + 指南危重症知识 + 大模型推理"
    else:                                          # no LLM (yet): the guideline conditions first, then the common diseases
        items = [{"name": c["name"], "p": None, "kind": "guideline"} for c in conds]
        items += [{"name": n, "p": None, "kind": "common"} for n, v in sorted(ent.items(), key=lambda kv: -kv[1])[:2]]
        other_p = None
        method = "PediaMind 诊断模型 + 指南危重症知识" + ("（正在估计各诊断的可能性）" if pending else "（概率估计暂不可用）")
    ent_cls = {}
    for d, v in sorted((probs or {}).items(), key=lambda kv: kv[1]):
        ent_cls[inquiry.CLINICAL[d]] = d              # the most likely class behind each clinical entity
    for d in inquiry.DISEASES:
        ent_cls.setdefault(inquiry.CLINICAL[d], d)

    def guide(c):
        return {"basis": ["依据：" + "、".join(c["findings"]) + "。",
                          "来源：" + "；".join(SOURCES.get(s, s) for s in c["sources"]) + "。"],
                "reason": "依据：" + "、".join(c["findings"]) + "；" + ("属于危重情况，需要先排除" if c["serious"] else "需要医生检查确认")}

    def entry(x):
        n, kind = x["name"], x["kind"]
        out = {"name": broad_dx.symptom_name(n) if kind == "common" else n, "p": x["p"], "kind": kind, "disease": None,
               "entity": n if kind == "common" else x.get("link") if x.get("link") in ent else None}
        cond = by.get(n) if kind == "guideline" else by.get(x.get("link"))
        own = [x["basis"] + ("" if x["basis"].endswith("。") else "。")] if x.get("basis") else []
        if kind == "guideline":
            out.update(guide(cond))
        elif kind == "common":
            d = out["disease"] = ent_cls.get(n)
            out["basis"] = _basis(state, known, inquiry.typical(d, known) if d else [])
            out["reason"] = inquiry.diff_reason(d, known) if d else "需要医生当面检查确认"
        elif cond:                                   # a more specific form of a guideline condition
            g = guide(cond)
            out["basis"] = own + [f"属于指南提示需要考虑的“{cond['name']}”。", g["basis"][1]]
            out["reason"] = (x["basis"] or g["reason"]) + ("；属于危重情况，需要先排除" if cond["serious"] else "")
        else:
            out["basis"] = own or ["根据整段问诊的表现提出。"]
            out["reason"] = x.get("basis") or "需要医生检查确认"
        out["cond"] = cond
        # curated exams (guideline / knowledge base) when there are any; the model's own only for its own diagnoses
        out["exams"] = (cond["exams"] if cond else inquiry.exams(out["disease"]) if out["disease"] else []) or \
            [{"name": e, "why": f"确认或排除{n}"} for e in x.get("exams") or []]
        return out

    rows = [entry(x) for x in items]
    # every serious guideline condition stays on the page, even if the estimate left it out (no number then)
    named = {r["cond"]["name"] for r in rows if r["cond"]}
    rows += [{"name": c["name"], "p": None, "kind": "guideline", "disease": None, "cond": c, "exams": c["exams"], **guide(c)}
             for c in conds if c["serious"] and c["name"] not in named]
    # so does the diagnosis model's most likely common disease (the estimate may prefer another name for it)
    best = max(ent, key=ent.get) if ent else None
    if best and best not in {r.get("entity") for r in rows}:
        d = ent_cls.get(best)
        rows.append({"name": broad_dx.symptom_name(best), "p": None, "kind": "common", "disease": d, "entity": best, "cond": None,
                     "exams": inquiry.exams(d) if d else [], "basis": _basis(state, known, inquiry.typical(d, known) if d else []),
                     "reason": "常见病诊断模型在 10 种常见病里最倾向这一诊断" + ("；" + inquiry.diff_reason(d, known) if d else "")})
    primary = rows[0]
    # a second problem with its own clear finding (ear discharge -> otitis media) is an "other diagnosis"
    others = [r for r in rows[1:] if r["cond"] and not r["cond"]["serious"]][:1]
    diff = [r for r in rows[1:] if r not in others]
    diff = [r for r in diff if r["p"] is not None][:4] + [r for r in diff if r["p"] is None]
    ex, seen = [], []
    for r in [primary] + others + diff[:2]:
        for e in r["exams"]:
            parts = _exam_parts(e["name"])
            if len(ex) < 6 and not any(parts[0].startswith(s) or s.startswith(parts[0]) for s in seen):
                seen += parts
                ex.append(e)
    top = [{"name": r["name"], "p": r["p"]} for r in rows if est is None or r["p"] is not None][:5]
    return {"status": "ok", "scope": "broad", "method": method, "pending": pending,
            "primary": {"name": primary["name"], "disease": primary.get("disease"), "p": primary["p"],
                        "basis": primary["basis"]},
            "others": [{"name": r["name"], "disease": r.get("disease"), "p": r["p"], "basis": r["basis"][:1]} for r in others],
            "differential": [{"name": r["name"], "disease": r.get("disease"), "p": r["p"], "reason": r["reason"]} for r in diff],
            "exams": ex, "severity": SEVERITY.get(state["triage"]["level"]), "review": None,
            "likelihood": top, "other_p": other_p, "why": (est or {}).get("why", ""),
            "guideline_conditions": [c["name"] for c in conds],
            "probs": {d: round(v, 3) for d, v in sorted((probs or {}).items(), key=lambda kv: -kv[1])}}


def latest(member_id=None) -> dict:
    q = "SELECT * FROM consults WHERE result_json IS NOT NULL"
    args = ()
    if member_id:
        q += " AND member_id=?"
        args = (member_id,)
    rec = storage.row(q + " ORDER BY id DESC LIMIT 1", args)
    if not rec:
        return None
    res = json.loads(rec["result_json"])
    res["consult_id"] = rec["id"]
    res["created_at"] = rec["created_at"]
    return res
