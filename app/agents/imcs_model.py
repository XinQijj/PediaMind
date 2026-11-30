"""Local pediatric model fine-tuned on IMCS-21 (Qwen3-4B + QLoRA adapter), used at the end of a consult.

It reads the parent's description, the ticked form items and the A1 question-and-answer transcript, and
returns the two things it was trained for: the symptoms (有 / 没有 / 不确定, IMCS-21 standard names) and a
record draft. Only the four pre-consultation fields are shown (主诉 / 现病史 / 辅助检查 / 既往史); the
model's 诊断 / 建议 fields are dropped because diagnosis is the doctor's job.

Safety stays rule-first: the model may only ADD features (never remove one), the triage rules are re-run
afterwards, and every sentence goes through the same A2 filter as the rule-based draft.
The model runs on this computer behind an OpenAI-compatible endpoint (training/serve_local_model.cmd);
nothing leaves the machine. When the endpoint is not configured or not running, the consult works as before.

The same server also hosts the question model (second adapter, training/qlora_inquiry.yaml). A1 uses
extract() to understand the parent's opening words before asking, and ask() to let the question model
pick among the knowledge-base candidates (app/knowledge/inquiry.py) and word the question.
"""
import json
import re
import time

import requests

from ..config import settings
from ..knowledge import inquiry
from ..knowledge.imcs_task import INSTRUCTION, PRECONSULT_FIELDS, LABEL2WORD, WORD2LABEL, format_dialogue, parse_output
from ..knowledge.question_checklist import ASK
from ..knowledge.symptom_form import LABELS

# IMCS-21 names that map onto app features beyond the checklist (danger signs first)
EXTRA_FEATURES = {"抽搐": "seizure", "惊厥": "seizure", "呼吸困难": "breathing_difficulty", "呼吸急促": "fast_breathing",
                  "嗜睡": "drowsy_unrousable", "尿量减少": "low_urine", "食欲不振": "poor_feeding", "口周发青": "cyanosis",
                  "四肢厥冷": "cold_sweat", "脱水": "dehydration_signs", "高热": "fever", "低热": "fever",
                  "中等度热": "fever", "喘憋": "breathing_difficulty", "血便": "bloody_stool", "脓血便": "bloody_stool"}
FEATURE_OF = {s: f for s, (_, f) in ASK.items() if f} | EXTRA_FEATURES


def ready() -> bool:
    return bool(settings.local_llm_base_url)


def model_input(state) -> str:
    """The same text format the model was trained on: 家长自述 + 问诊对话 (A1 plays the 医生 role)."""
    parts = [state.get("free_text") or ""]
    ticked = []
    for key, evs in state.get("evidence", {}).items():
        for e in evs:
            if e["src"] == "表格":
                ticked.append(e["text"])
    if ticked:
        parts.append("（表格勾选：" + "；".join(dict.fromkeys(ticked)) + "）")
    turns = [("医生" if t["role"] == "a1" else "家长", re.sub(r"（数据依据：[^）]*）", "", t["text"]))
             for t in state.get("transcript", [])]
    return format_dialogue("".join(p for p in parts if p), turns)


_down_until = 0.0     # after a failed connection, skip the local server for a minute (Windows needs ~2 s to refuse)


def post(content: str, model=None, max_tokens=768, stop=None, n=1, timeout=120, prefill="") -> list:
    """One request to the local server; returns the n completions (beam search when n > 1), best first.
    prefill: text the answer must start with (returned as part of the answer)."""
    global _down_until
    if time.time() < _down_until:
        raise requests.ConnectionError("local model server recently unreachable")
    payload = {"model": model or settings.local_llm_model, "temperature": 0, "max_tokens": max_tokens,
               "messages": [{"role": "user", "content": content}], "n": n}
    if stop:
        payload["stop"] = stop
    if prefill:
        payload["prefill"] = prefill
    try:
        r = requests.post(settings.local_llm_base_url.rstrip("/") + "/chat/completions", json=payload,
                          timeout=timeout, headers={"Authorization": "Bearer local"})
    except requests.ConnectionError:
        _down_until = time.time() + 60
        raise
    r.raise_for_status()
    return [c["message"]["content"] for c in r.json()["choices"]]


def call(text: str, timeout=120) -> str:
    return post(INSTRUCTION + "\n" + text, timeout=timeout)[0]


def extract(free_text: str, timeout=30):
    """Symptoms in the parent's opening words (IMCS-21 names -> "1"/"0"/"2"), read by the record model before
    A1 asks anything; generation stops after the symptom part. None when the model is unavailable."""
    if not ready() or not (free_text or "").strip():
        return None
    try:
        out = post(INSTRUCTION + "\n" + format_dialogue(free_text, []), max_tokens=200, stop=['"病历"'],
                   timeout=timeout)[0]
        m = re.search(r'"症状"\s*:\s*(\{[^{}]*\})', out)
        raw = json.loads(m.group(1)) if m else {}
    except Exception:                                  # not running, timeout, bad output: A1 asks as before
        return None
    return {inquiry.canon(k): WORD2LABEL[str(v).strip()] for k, v in raw.items()
            if str(v).strip() in WORD2LABEL and str(k).strip()}


def ask(self_report: str, known: dict, cands: list, timeout=30):
    """Let the question model choose among the knowledge-base candidates: its first beam-search symptom that
    is a candidate, with its own wording. None when unavailable or when none of its beams is a candidate."""
    if not ready() or not cands:
        return None
    names = [c[0] for c in cands]
    content = inquiry.ASK_INSTRUCTION + "\n" + inquiry.state_text(self_report, known)
    try:                      # beams stop after the symptom line, so the 5 beams are 5 different symptoms
        beams = post(content, model=settings.local_ask_model, max_tokens=16, n=5, stop=["\n"], timeout=timeout)
    except Exception:
        return None
    for b in beams:
        sym, _ = inquiry.parse_ask(b)
        if sym in names:
            q = ""
            if sym not in inquiry.PHRASE:          # no reviewed wording: let the model word the question
                try:
                    q = inquiry.parse_ask(post(content, model=settings.local_ask_model, max_tokens=40, stop=["\n"],
                                               prefill=f"症状：{sym}\n问题：", timeout=timeout)[0])[1]
                except Exception:
                    q = ""
            return {"symptom": sym, "question": q}
    return None


def draft(state, forbidden: re.Pattern) -> dict:
    """Run the local model once for this consult. Returns a result dict (with "error" when it failed)."""
    if not ready():
        return None
    t0 = time.time()
    try:
        out = parse_output(call(model_input(state)))
    except Exception as e:                           # model not started, timeout, bad output: consult goes on
        return {"error": f"本地模型暂不可用（{type(e).__name__}），已使用规则草稿。"}
    if not out["ok"]:
        return {"error": "本地模型的输出无法解析，已使用规则草稿。"}
    report, removed = {}, []
    for f in PRECONSULT_FIELDS:
        keep = []
        for sent in re.split(r"(?<=[。；])", out["report"].get(f, "")):
            if sent.strip():
                (removed if forbidden.search(sent) else keep).append(sent.strip())
        report[f] = "".join(keep) or "（无）"
    symptoms = [{"name": s, "status": LABEL2WORD[l], "feature": FEATURE_OF.get(s)} for s, l in out["symptoms"].items()]
    # the model's own diagnosis opinion (its 诊断 field, learned from doctors' reports); shown in the diagnosis card,
    # never its 建议 field (which can contain medication). Only the first sentence, without any medication wording.
    dx_text = re.split(r"[。；;\n]", out["report"].get("诊断", "") or "")[0].strip()[:40]
    if forbidden.search(dx_text) and not inquiry.diag_class(dx_text):
        dx_text = ""
    return {"model": settings.local_llm_model, "seconds": round(time.time() - t0, 1),
            "symptoms": symptoms, "report": report, "removed": removed,
            "diagnosis": {"text": dx_text, "class": inquiry.diag_class(dx_text)} if dx_text else None}


def merge(state, result) -> list:
    """Conservative merge: features the model says the child HAS, if the app does not know them yet."""
    added = []
    for s in (result or {}).get("symptoms", []):
        f = s.get("feature")
        if s["status"] == "有" and f and f in LABELS and f not in state["features"]:
            state["features"][f] = True
            state["evidence"].setdefault(f, []).append({"src": "本地儿科模型", "text": f"{s['name']}：有"})
            added.append(LABELS[f])
    return added
