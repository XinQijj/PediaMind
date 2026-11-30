"""Collect the IMCS-21 metrics into one table (Markdown + JSON) for the report.

    python training/summarize_results.py

Reads data/derived/imcs21_eval/*.metrics.json written by eval_imcs21.py and writes
data/derived/imcs21_eval/summary.json and summary.md.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVAL = ROOT / "data" / "derived" / "imcs21_eval"
NAMES = {"kimi-k3.1-pro-highspeed": "Kimi k3.1（API，零样本 + 1 个示例）",
         "qwen3-4b-base": "Qwen3-4B 原版（本机，零样本 + 1 个示例）",
         "pediamind-imcs21": "Qwen3-4B + IMCS-21 微调（本机）"}
ORDER = list(NAMES)


def pct(x):
    return f"{100 * x:.1f}"


def ci(m, k):
    lo, hi = m["ci95"][k]
    return f"{pct(m[k])}（{pct(lo)}–{pct(hi)}）"


def main():
    rows = {}
    for f in sorted(EVAL.glob("*.metrics.json")):
        name, _, split = f.name[: -len(".metrics.json")].partition("__")
        rows.setdefault(split, {})[name] = json.loads(f.read_text(encoding="utf-8"))
    out = ["| 测试集 | 模型 | 症状识别 F1（官方） | 症状名 F1 | 有 / 没有 / 不确定 F1 | 病历 ROUGE（官方，6 项） | 预问诊 4 项 ROUGE | JSON 合格率 |",
           "|---|---|---|---|---|---|---|---|"]
    for split, label in (("test_subset200", "抽样 200 段"), ("full", "全部 811 段")):
        for name in sorted(rows.get(split, {}), key=lambda n: ORDER.index(n) if n in ORDER else 99):
            m = rows[split][name]
            lab = m["sr_label_f1"]
            out.append(f"| {label} | {NAMES.get(name, name)} | {ci(m, 'sr_f1')} | {pct(m['sr_entity_f1'])} | "
                       f"{pct(lab['有'])} / {pct(lab['没有'])} / {pct(lab['不确定'])} | {ci(m, 'mrg')} | {ci(m, 'mrg4')} | "
                       f"{pct(m['valid_json'])} |")
    md = "\n".join(out) + "\n\n括号里是 95% 置信区间（按对话自助抽样 1,000 次）。\n"
    (EVAL / "summary.md").write_text(md, encoding="utf-8")
    (EVAL / "summary.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(md)


if __name__ == "__main__":
    main()
