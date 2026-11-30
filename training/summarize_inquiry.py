"""Summarise the inquiry evaluation on common sets of consultations (writes summary.md / summary.json).

    python training/summarize_inquiry.py

Every arm's per-consultation trajectory (traj_*.jsonl) is re-scored on the same consultations, so arms run
on different numbers of consultations (statistics on all 811, local models on 200, Kimi on 50) are compared
only where they overlap:  ALL = 811 test consultations, S200 = the fixed 200 subset, S50 = its first 50.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "training"))
from eval_inquiry import EVAL, boot, episodes, per_episode  # noqa: E402

SUBSET = ROOT / "data" / "derived" / "imcs21_sft" / "test_subset200.txt"
NAMES = {
    "random": "随机提问",
    "global_frequency": "固定顺序：全体问诊里最常谈到的症状",
    "checklist_A1_before": "改进前的 A1 清单（按主诉、固定不变）",
    "kb_similar_static": "知识库：相似问诊（开头算一次）",
    "kb_similar_dynamic": "知识库：相似问诊（每答一题重算）",
    "kb_similar_dynamic_danger_first": "知识库 + 危险信号优先（网站所用）",
    "kimi:free": "Kimi 自由提问（无知识库）",
    "kimi:kb": "Kimi + 知识库 Harness",
    "kimi:web": "Kimi + 网站完整 Harness（5 个候选，危险信号优先）",
    "local:base_free": "Qwen3-4B 原版 自由提问",
    "local:base_kb": "Qwen3-4B 原版 + 知识库 Harness",
    "local:ask": "问诊模型（IMCS-21 微调）",
    "local:ask_kb": "问诊模型 + 知识库 Harness",
}


def score(e, asked):
    """Recall after 3 / 5 / 10 questions (only as many as the run asked), with a 95 % CI for 5."""
    k = min(len(a) for a in asked)
    m = {"k": k, "wasted": sum(1 for a in asked for s in a if s is None)}
    for n in (3, 5, 10):
        if n <= k:
            rec, pos, prec = per_episode(e, asked, n)
            m[f"recall@{n}"] = round(100 * sum(rec) / len(rec), 1)
            m[f"pos_recall@{n}"] = round(100 * sum(pos) / len(pos), 1)
            m[f"precision@{n}"] = round(100 * sum(prec) / len(prec), 1)
            if n == 5:
                m["recall@5_ci"] = boot(rec)
    return m


def load_traj(path):
    return {r["id"]: r["asked"] for r in (json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip())}


def main():
    eps = {e["id"]: e for e in episodes("test")}
    order = SUBSET.read_text().split()
    sets = {"ALL": list(eps), "S200": order[:200], "S50": order[:50]}
    trajs = {}
    for name in NAMES:
        if ":" in name:
            backend, arm = name.split(":")
            files = sorted(EVAL.glob(f"traj_{backend}_*__{arm}.jsonl"), key=lambda p: -int(p.name.split("_")[2].split("__")[0]))
            if files:
                trajs[name] = load_traj(files[0])
        else:
            p = EVAL / f"traj_test__{name}.jsonl"
            if p.exists():
                trajs[name] = load_traj(p)
    out = {}
    lines = ["# 问诊能力评测汇总（模拟家长，IMCS-21 测试集）", ""]
    for set_name, ids in sets.items():
        rows = []
        for name, tr in trajs.items():
            if not all(i in tr for i in ids):
                continue
            e = [eps[i] for i in ids]
            asked = [tr[i] for i in ids]
            rows.append((name, score(e, asked)))
        if not rows:
            continue
        out[set_name] = {n: m for n, m in rows}
        lines += [f"## {set_name}（{len(ids)} 段问诊）", "",
                  "| 提问策略 | 问 3 个 | 问 5 个（95% CI） | 问 10 个 | 孩子确有的症状，问 5 个 | 无效提问 |",
                  "|---|---|---|---|---|---|"]
        for name, m in rows:
            r10 = f"{m['recall@10']}" if "recall@10" in m else "—"
            ci = m.get("recall@5_ci", "")
            lines.append(f"| {NAMES[name]} | {m['recall@3']} | {m['recall@5']} {ci} | {r10} | {m['pos_recall@5']} | {m['wasted']} |")
        lines.append("")
    stats = EVAL / "results_test__stats.json"
    if stats.exists():
        st = json.loads(stats.read_text(encoding="utf-8")).get("stopping", {})
        if st:
            lines += ["## 提前停止（相似问诊中谈到比例低于阈值就不再问；811 段，最多 10 个）", "",
                      "| 阈值 | 平均问几个 | 召回 | 孩子确有的症状 | 每问命中率 |", "|---|---|---|---|---|"]
            for th, m in st.items():
                lines.append(f"| {float(th):.0%} | {m['questions_mean']} | {m['recall']} | {m['pos_recall']} | {m['hit_per_question']}% |")
            lines.append("")
    for extra in ("extract_test.json", "nextq_test__kb.json", "nextq_test__ask.json", "results_kimi_50.json"):
        p = EVAL / extra
        if p.exists():
            d = json.loads(p.read_text(encoding="utf-8"))
            out[extra] = d if extra != "results_kimi_50.json" else d.get("usage")
    (EVAL / "summary.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    (EVAL / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
