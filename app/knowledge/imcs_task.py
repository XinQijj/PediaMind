"""The pre-consultation structuring task learned from IMCS-21 (shared by training, evaluation and the app).

Input : the parent's own description + the question-and-answer transcript.
Output: one JSON object
          {"症状": {"<standard symptom name>": "有" | "没有" | "不确定", ...},
           "病历": {"主诉": .., "现病史": .., "辅助检查": .., "既往史": .., "诊断": .., "建议": ..}}

These are the two official IMCS-21 tasks: symptom recognition (IMCS-SR, dialogue level, labels
1 = has, 0 = does not have, 2 = cannot tell) and medical report generation (IMCS-MRG, six fields).
IMCS-21: Chen et al., Bioinformatics 39(1) btac817, 2022; 4,116 pediatric consultations, 10 diseases.

Stdlib only, so the app, the training scripts and the Kimi baseline all import the same prompt.
"""
import json
import re
from pathlib import Path

FIELDS = ["主诉", "现病史", "辅助检查", "既往史", "诊断", "建议"]
PRECONSULT_FIELDS = FIELDS[:4]            # what a pre-consultation may write; 诊断/建议 belong to the doctor
LABEL2WORD = {"1": "有", "0": "没有", "2": "不确定"}
WORD2LABEL = {"有": "1", "没有": "0", "无": "0", "不确定": "2", "不清楚": "2", "1": "1", "0": "0", "2": "2"}

ROOT = Path(__file__).resolve().parents[2]
VOCAB_PATH = ROOT / "data" / "raw" / "imcs21" / "symptom_norm.csv"

INSTRUCTION = ("你是儿科预问诊助手。阅读家长自述和问诊对话，完成两件事："
               "1. 列出对话中涉及的症状（用标准症状名），并判断孩子有没有这个症状（有 / 没有 / 不确定）；"
               "2. 写一份结构化病历，包含主诉、现病史、辅助检查、既往史、诊断、建议六项。只输出 JSON。")


def vocab() -> list:
    """The 331 normalised symptom names of IMCS-21 (data/raw/imcs21/symptom_norm.csv)."""
    try:
        return [x.strip() for x in VOCAB_PATH.read_text(encoding="utf-8").split()[1:] if x.strip()]
    except OSError:
        return []


def format_dialogue(self_report: str, turns) -> str:
    """turns: iterable of (speaker, sentence); speaker is 医生 or 家长 (IMCS-21's 患者 is shown as 家长)."""
    lines = ["家长自述：" + (self_report or "（无）").strip(), "问诊对话："]
    for spk, sent in turns:
        sent = (sent or "").strip()
        if sent:
            lines.append(("家长" if spk in ("患者", "家长", "parent") else "医生") + "：" + sent)
    if len(lines) == 2:
        lines.append("（无）")
    return "\n".join(lines)


def target_json(symptoms: dict, report: dict) -> str:
    out = {"症状": {k: LABEL2WORD.get(str(v), "不确定") for k, v in symptoms.items()},
           "病历": {f: (report.get(f) or "").strip() for f in FIELDS}}
    return json.dumps(out, ensure_ascii=False)


def zero_shot_prompt(example_input: str, example_output: str) -> str:
    """Instruction for models that were NOT trained on IMCS-21 (base Qwen, Kimi): the task, the
    symptom vocabulary, the writing conventions and one worked example from the training split."""
    return (INSTRUCTION + "\n\n要求：\n"
            "- 症状名必须从下面的标准症状表中选，表外的名称不计分；疾病名（如肺炎、支气管炎、消化不良）若在表中也算。\n"
            "- 有 = 孩子有这个症状；没有 = 明确没有；不确定 = 提到了但无法确定（如医生怀疑、家长说不清）。\n"
            "- 病历用简洁的医学书面语，每项以句号结尾；没有信息时，辅助检查写“暂缺。”，既往史写“不详。”。\n"
            "- 诊断和建议只总结对话中医生说过的内容，不要自己编。\n"
            "- 输出格式：{\"症状\": {\"症状名\": \"有\"}, \"病历\": {\"主诉\": \"\", \"现病史\": \"\", \"辅助检查\": \"\", "
            "\"既往史\": \"\", \"诊断\": \"\", \"建议\": \"\"}}\n\n"
            "标准症状表：" + "、".join(vocab()) + "\n\n"
            "示例输入：\n" + example_input + "\n示例输出：\n" + example_output)


def parse_output(text: str) -> dict:
    """Model text -> {"symptoms": {name: "0"/"1"/"2"}, "report": {field: str}, "ok": bool}. Never raises."""
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    obj = None
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        try:
            obj = json.loads(m.group(0))
        except json.JSONDecodeError:
            obj = None
    if not isinstance(obj, dict):
        return {"symptoms": {}, "report": {}, "ok": False}
    syms = {}
    raw = obj.get("症状") or {}
    if isinstance(raw, list):                       # tolerate [{"名称": .., "状态": ..}] or ["咳嗽", ..]
        conv = {}
        for it in raw:
            if isinstance(it, dict):
                conv[str(it.get("名称") or it.get("症状") or it.get("name") or "")] = it.get("状态") or it.get("status") or "有"
            elif isinstance(it, str):
                conv[it] = "有"
        raw = conv
    if isinstance(raw, dict):
        for k, v in raw.items():
            k = str(k).strip()
            lab = WORD2LABEL.get(str(v).strip())
            if k and lab is not None:
                syms[k] = lab
    rep = obj.get("病历") or {}
    report = {f: str(rep.get(f) or "").strip() for f in FIELDS} if isinstance(rep, dict) else {}
    return {"symptoms": syms, "report": report, "ok": True}
