"""Collect every number shown on the project page from the evaluation outputs (no hand-typed results).

    python scripts/build_project_page_data.py [../project-page/assets/data.js]

Reads data/derived/imcs21_eval/summary.json, data/derived/inquiry_eval/* (results, trajectories, extract
and next-question files) and the IMCS-21 test episodes; writes one JS file: window.PM_DATA = {...}.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "training"))
from eval_inquiry import EVAL, boot, episodes, per_episode  # noqa: E402

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT.parent / "project-page" / "assets" / "data.js"
SUBSET = ROOT / "data" / "derived" / "imcs21_sft" / "test_subset200.txt"
EXAMPLES = ["10541090", "10256123", "10316304"]


def traj(name):
    return {json.loads(l)["id"]: json.loads(l)["asked"] for l in (EVAL / name).read_text(encoding="utf-8").splitlines() if l.strip()}


def curve(eps, tr, ids, kmax=10):
    e = [eps[i] for i in ids]
    a = [tr[i] for i in ids]
    out = []
    for k in range(1, kmax + 1):
        if min(len(x) for x in a) < k:
            break
        rec, _, _ = per_episode(e, a, k)
        out.append(round(100 * sum(rec) / len(rec), 1))
    return out


def at5(eps, tr, ids):
    e = [eps[i] for i in ids]
    rec, pos, _ = per_episode(e, [tr[i] for i in ids], 5)
    return {"recall": round(100 * sum(rec) / len(rec), 1), "ci": boot(rec), "pos": round(100 * sum(pos) / len(pos), 1)}


def main():
    eps = {e["id"]: e for e in episodes("test")}
    order = SUBSET.read_text().split()
    s200, s50, full = order[:200], order[:50], list(eps)
    T = {
        "old": traj("traj_test__checklist_A1_before.jsonl"), "kb": traj("traj_test__kb_similar_dynamic.jsonl"),
        "kb_static": traj("traj_test__kb_similar_static.jsonl"), "freq": traj("traj_test__global_frequency.jsonl"),
        "random": traj("traj_test__random.jsonl"),
        "web": traj("traj_local_200__ask_kb.jsonl"), "ask": traj("traj_local_200__ask.jsonl"),
        "base_kb": traj("traj_local_200__base_kb.jsonl"), "base_free": traj("traj_local_200__base_free.jsonl"),
        "kimi_free": traj("traj_kimi_50__free.jsonl"), "kimi_kb": traj("traj_kimi_50__kb.jsonl"),
    }
    d = {}
    d["data_facts"] = json.loads((EVAL / "data_stats.json").read_text(encoding="utf-8"))

    # before / after: same asker, without and with IMCS-21
    d["dumbbell"] = [
        {"label": "A1 追问", "sub": "200 段 · 改进前清单 → 网站现在的做法", "before": at5(eps, T["old"], s200),
         "after": at5(eps, T["web"], s200)},
        {"label": "Kimi（云端大模型）", "sub": "50 段 · 自由提问 → 加知识库", "before": at5(eps, T["kimi_free"], s50),
         "after": at5(eps, T["kimi_kb"], s50)},
        {"label": "Qwen3-4B 原版", "sub": "200 段 · 自由提问 → 加知识库", "before": at5(eps, T["base_free"], s200),
         "after": at5(eps, T["base_kb"], s200)},
        {"label": "Qwen3-4B 微调", "sub": "200 段 · 自由提问 → 用医生提问微调", "before": at5(eps, T["base_free"], s200),
         "after": at5(eps, T["ask"], s200)},
    ]
    # recall after k questions, 200 consultations
    d["curves"] = {"k": list(range(1, 11)), "series": [
        {"key": "web", "name": "网站做法：问诊模型 + 知识库 Harness", "values": curve(eps, T["web"], s200)},
        {"key": "kb", "name": "知识库单独（每答一题重算）", "values": curve(eps, T["kb"], s200)},
        {"key": "old", "name": "改进前的 A1 清单", "values": curve(eps, T["old"], s200)},
        {"key": "base_free", "name": "Qwen3-4B 原版自由提问", "values": curve(eps, T["base_free"], s200)},
    ]}
    # full-test statistical arms (811)
    d["arms811"] = [{"name": n, **at5(eps, T[k], full)} for k, n in (
        ("random", "随机提问"), ("freq", "固定顺序：最常见症状"), ("old", "改进前的 A1 清单"),
        ("kb_static", "知识库（开头算一次）"), ("kb", "知识库（每答一题重算）"))]
    for a, k in zip(d["arms811"], ("random", "freq", "old", "kb_static", "kb")):
        a["k3"] = curve(eps, T[k], full, 3)[2]
        a["k10"] = curve(eps, T[k], full)[9]

    # record model (stage 1): official IMCS-21 metrics on the 200 subset
    s = json.loads((ROOT / "data" / "derived" / "imcs21_eval" / "summary.json").read_text(encoding="utf-8"))["test_subset200"]
    pick = {"qwen3-4b-base": "Qwen3-4B 原版", "kimi-k3.1-pro-highspeed": "Kimi k3.1", "pediamind-imcs21": "Qwen3-4B + IMCS-21 微调"}
    d["record_model"] = [{"name": pick[k], "sr_f1": round(100 * s[k]["sr_f1"], 1), "mrg": round(100 * s[k]["mrg"], 1),
                          "sr_ci": [round(100 * x, 1) for x in s[k]["ci95"]["sr_f1"]],
                          "mrg_ci": [round(100 * x, 1) for x in s[k]["ci95"]["mrg"]]} for k in pick]

    ex = json.loads((EVAL / "extract_test.json").read_text(encoding="utf-8"))
    names = {"none": "不读", "rules": "规则抽取", "model": "本地病历模型", "rules+model": "规则 + 本地模型（网站所用）",
             "gold": "完全读懂（上限）"}
    d["understand"] = [{"name": names[k], "precision": v["precision"], "recall": v["recall"],
                        "recall5": v["recall@5_of_hidden"], "repeats": v["re_asked_stated_symptoms"]} for k, v in ex.items()]
    d["nextq"] = json.loads((EVAL / "nextq_test__ask.json").read_text(encoding="utf-8"))

    # preliminary diagnosis (10 IMCS-21 diseases), test split
    dm = json.loads((EVAL / "diagnosis_model_eval.json").read_text(encoding="utf-8"))["test"]
    dk = json.loads((EVAL / "diagnosis_test.json").read_text(encoding="utf-8"))
    loc = json.loads((EVAL / "diag_local_k5.metrics.json").read_text(encoding="utf-8"))
    kb_all = dk["kb"]["ALL"]
    maj = next(v for k, v in kb_all.items() if k.startswith("总是猜"))
    d["diagnosis"] = {
        "rows": [
            {"name": "总是猜最常见的病", "top1": maj["top1"], "top3": None},
            {"name": "相似问诊知识库投票（只听开头）", "top1": kb_all["只听家长开头的话"]["top1"], "top3": kb_all["只听家长开头的话"]["top3"]},
            {"name": "诊断模型（只听开头）", **{k: dm["只听家长开头的话"][k] for k in ("top1", "top3", "top1_ci")}},
            {"name": "诊断模型（问 5 个后）", **{k: dm["知识库每答一题重算，问 5 个后"][k] for k in ("top1", "top3", "top1_ci")}},
            {"name": "诊断模型（问 10 个后）", **{k: dm["知识库每答一题重算，问 10 个后"][k] for k in ("top1", "top3", "top1_ci")}},
            {"name": "诊断模型（全部可问的都知道，上限）", **{k: dm["完美问诊（全部可问的症状，上限）"][k] for k in ("top1", "top3", "top1_ci")}},
        ],
        "doctor_agreement": dk["models_full_dialogue"]["ALL"]["医生写的病历（两份，作参照）"]["top1"],
        "local_model_website": loc["top1"], "local_model_ci": loc["top1_ci"],
        "classifier_s200_q5": dm["网站做法问 5 个后（200 段）"],
        "local_full_dialogue": dk["models_full_dialogue"]["ALL"]["本地病历模型（IMCS-21 微调）"]["top1"],
        "kimi_full_dialogue_s200": dk["models_full_dialogue"]["S200"]["Kimi k3.1"]["top1"],
    }
    # the diagnosis as the website writes it (primary / second / differential), training/eval_clinical_dx.py
    cx = json.loads((EVAL / "clinical_dx_eval.json").read_text(encoding="utf-8"))
    d["diagnosis"]["clinical"] = [{"name": k, **{f: v[f] for f in ("primary", "primary_ci", "listed", "n_listed", "n")}}
                                  for k, v in cx["test"][cx["chosen"]].items() if "改进前" not in k and "10 个后（200" not in k]
    # when to stop the follow-ups: old rule vs. the website's dynamic rule (training/eval_dynamic_stop.py), test split
    st = json.loads((EVAL / "dynamic_stop_eval.json").read_text(encoding="utf-8"))
    old, new = "现在：最多 5 个，没有值得问的就停", st["chosen"]
    label = {old: "原来：最多 5 个，候选都 < 20% 就停", "固定最多 3 个（同样的停止条件）": "同样条件，最多 3 个",
             "固定最多 10 个（同样的停止条件）": "20% 条件，最多 10 个",
             "最多 10 个，相似问诊里讨论过的 < 15% 就停": "15% 条件，最多 10 个",
             "最多 10 个，相似问诊里讨论过的 < 10% 就停": "10% 条件，最多 10 个", new: "现在：问到能下诊断为止（动态）"}
    d["stopping_dynamic"] = {
        "rows": [{"name": label[k], "chosen": k == new, **{f: st["test"][k][f] for f in
                  ("followups", "recall", "recall_ci", "pos_recall", "primary", "primary_ci", "listed")}} for k in label],
        "dist_old": st["test"][old]["followups_dist"], "dist_new": st["test"][new]["followups_dist"],
        "reasons": st["test"][new]["stop_reasons"], "rules": st["chosen_rules"]}
    d["diagnosis"]["clinical"].append({"name": "网站现在：动态追问，问到能下诊断为止", **{f: st["test"][new][f] for f in
                                       ("primary", "primary_ci", "listed", "n_listed", "n")}})
    # probabilities on the page: temperature scaling chosen on dev (training/calibrate_diagnosis.py), test reported
    cal = json.loads((EVAL / "calibration_eval.json").read_text(encoding="utf-8"))
    d["calibration"] = {"T": cal["T"], "dev_cv_gain": cal["dev_cv_gain"],
                        "rows": [{"name": n, **{k: cal["test"][key][k] for k in ("nll", "brier", "ece_shown")}}
                                 for n, key in (("原始概率", "raw"), ("校准后（T = %g，网站所用）" % cal["T"], "fit_T"))]}
    # danger signs / beyond the 10 common diseases (training/eval_broad_dx.py)
    bx = json.loads((EVAL / "broad_dx_eval.json").read_text(encoding="utf-8"))
    b0 = json.loads((EVAL / "broad_dx_eval_closed_list.json").read_text(encoding="utf-8"))
    i, x, i0, x0 = bx["imcs_test"], bx["exam_cases"], b0["imcs_test"], b0["exam_cases"]
    d["broad"] = {
        "imcs_n": i["n"], "exam_n": x["n"],
        "imcs": [{"name": "只用常见病诊断模型", "primary": i["common_primary"], "listed": i["common_listed"]},
                 {"name": "第一版：只能在候选里选", "primary": i0["website_primary"], "listed": i0["website_listed"]},
                 {"name": "网站现在：可写更具体的诊断", "primary": i["website_primary"], "listed": i["website_listed"],
                  "chosen": True}],
        "exam": [{"name": "第一版：只能在候选里选", "top1": x0["website"]["top1"], "top3": x0["website"]["top3"]},
                 {"name": "网站现在", "top1": x["website"]["top1"], "top1_ci": x["website"]["top1_ci"],
                  "top3": x["website"]["top3"], "chosen": True},
                 {"name": "参照：Kimi 单独作答（同样的信息，不给候选）", "top1": x["alone"]["top1"],
                  "top1_ci": x["alone"]["top1_ci"], "top3": x["alone"]["top3"]}]}

    # medication model (training/train_medication.py), test split after 5 follow-ups
    md = json.loads((EVAL / "medication_eval.json").read_text(encoding="utf-8"))
    ms = md["test"]["知识库每答一题重算，问 5 个后"]
    names = [("prior", "总是列最常见的 2 类（益生菌、抗生素）"), ("dx_pred", "先诊断，再列这种病医生最常用的药"),
             ("dx_gold", "参照：用医生自己的诊断，再列最常用的药"), ("model", "用药模型"),
             ("website", "网站现在：用药模型 + 处方药需 ≥50% 把握")]
    d["medication"] = {"rows": [{"name": n, "chosen": k == "website", **{f: ms[k][f] for f in
                                ("sample_f1", "sample_f1_ci", "first_right", "precision", "recall", "per_case")}}
                                for k, n in names],
                       "antibiotics": md["antibiotics_test"], "threshold": md["threshold"], "rx_min": md["rx_min"],
                       "ece": md["reliability_test"]["ece"], "ors_doctor": md["per_class_test"]["口服补液盐"]["doctor"]}

    # replay examples (simulated parent): what each asker asked first, with the parent's answers
    def answers(e, asked):
        out = []
        for sym in asked[:5]:
            if not sym:
                out.append({"s": "（无效提问）", "a": "", "hit": False})
                continue
            lab = e["target"].get(sym) or e["explicit"].get(sym) or "0"
            out.append({"s": sym, "a": {"1": "有", "0": "没有", "2": "不确定"}[lab], "hit": sym in e["target"]})
        return out
    d["examples"] = []
    for i in EXAMPLES:
        e = eps[i]
        d["examples"].append({"id": i, "self_report": e["self_report"], "explicit": list(e["explicit"]),
                              "target": [{"s": k, "a": {"1": "有", "0": "没有", "2": "不确定"}[v]} for k, v in e["target"].items()],
                              "old": answers(e, T["old"][i]), "web": answers(e, T["web"][i])})
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("// generated by pediamind/scripts/build_project_page_data.py from the evaluation outputs\nwindow.PM_DATA = "
                   + json.dumps(d, ensure_ascii=False, indent=1) + ";\n", encoding="utf-8")
    print("wrote", OUT, f"({OUT.stat().st_size // 1024} KB)")
    print(json.dumps(d["dumbbell"], ensure_ascii=False))
    print(json.dumps(d["curves"], ensure_ascii=False))


if __name__ == "__main__":
    main()
