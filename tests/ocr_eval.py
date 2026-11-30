"""Evaluate medical-record reading on the fictional fixtures (needs OCR_PROVIDER=vlm in .env).

  python tests/ocr_eval.py            -> per-field character similarity + follow-up dates

Similarity = difflib ratio on text with spaces and punctuation removed (1.0 = identical).
Results are written to data/derived/ocr_eval.json.
"""
import difflib
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.agents.records import parse_follow_ups  # noqa: E402
from app.config import settings  # noqa: E402
from app.plugins import ocr  # noqa: E402

FIELDS = ["visit_date", "hospital", "department", "doctor", "chief_complaint", "diagnosis", "treatment", "advice",
          "follow_up"]


def norm(s):
    s = str(s or "")
    s = re.sub(r"(\d{4})[.年/](\d{1,2})[.月/](\d{1,2})日?", lambda m: f"{m[1]}-{int(m[2]):02d}-{int(m[3]):02d}", s)
    return re.sub(r"[\s，。；：、,.;:（）()]", "", s)


def sim(a, b):
    a, b = norm(a), norm(b)
    if not a and not b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if not settings.vlm_ready():
        print("OCR_PROVIDER=vlm 未配置，跳过")
        return 2
    reader = ocr.VLMOCR()
    out = []
    for truth_file in sorted((ROOT / "tests/fixtures/records").glob("*.json")):
        truth = json.loads(truth_file.read_text(encoding="utf-8"))
        img = next(p for p in truth_file.parent.glob(truth_file.stem + ".*") if p.suffix in (".jpg", ".png"))
        t0 = time.time()
        try:
            got = reader.read(img.read_bytes(), "image/jpeg" if img.suffix == ".jpg" else "image/png")
            err = None
        except Exception as e:                         # keep going: report the failure
            got, err = {}, f"{type(e).__name__}: {str(e)[:160]}"
        dt = time.time() - t0
        scores = {f: round(sim(got.get(f), truth.get(f)), 2) for f in FIELDS}
        fu = parse_follow_ups("；".join([got.get("follow_up", ""), got.get("advice", "")]), got.get("visit_date"))
        dates = [(x["due_date"], x["what"]) for x in fu["dated"]]
        hit = sum(any(d == e[0] and e[1] in w for d, w in dates) for e in truth["expected_reminders"])
        row = {"image": img.name, "seconds": round(dt, 1), "error": err, "field_similarity": scores,
               "mean_similarity": round(sum(scores.values()) / len(scores), 3),
               "reminders_expected": len(truth["expected_reminders"]), "reminders_correct": hit,
               "reminders_found": dates, "uncertain": got.get("uncertain"),
               "got": {f: got.get(f) for f in FIELDS}}
        out.append(row)
        print(f"\n== {img.name}  {dt:.1f}s  平均相似度 {row['mean_similarity']}  复诊提醒 {hit}/{len(truth['expected_reminders'])}"
              + (f"  ERROR {err}" if err else ""))
        for f in FIELDS:
            mark = "  " if scores[f] >= 0.95 else "!!"
            print(f"  {mark} {f:<16} {scores[f]:.2f}  识别：{str(got.get(f) or '')[:40]!s:<42} 标准：{str(truth.get(f) or '')[:40]}")
        if got.get("uncertain"):
            print("     模型标注不确定：", got.get("uncertain"))
    dest = ROOT / "data/derived/ocr_eval.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps({"model": settings.vlm_model, "results": out}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n结果已写入 {dest.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
