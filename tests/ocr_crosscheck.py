"""Cross-check Kimi's reading of public, real-world medical documents against a second reader.

  python tests/ocr_crosscheck.py

No ground truth exists for web images, so two independent readers are compared: the vision model
(reader 1) and a human-style transcription in tests/fixtures/web_records_reader2.json (reader 2).
Each check passes if every expected snippet appears in the model's field (after normalising
traditional/simplified punctuation and spaces). Anything the model reads where reader 2 could
not is listed for manual review instead of being counted as correct.
"""
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import settings  # noqa: E402
from app.plugins import ocr  # noqa: E402


def norm(s):
    s = json.dumps(s, ensure_ascii=False) if not isinstance(s, str) else s
    s = re.sub(r"(\d{4})[.年/-](\d{1,2})[.月/-](\d{1,2})日?", lambda m: f"{m[1]}-{int(m[2]):02d}-{int(m[3]):02d}", s)
    return re.sub(r"[\s，。；：、,.;:（）()“”\"']", "", s)


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if not settings.vlm_ready():
        print("OCR_PROVIDER=vlm 未配置")
        return 2
    spec = json.loads((ROOT / "tests/fixtures/web_records_reader2.json").read_text(encoding="utf-8"))
    reader = ocr.VLMOCR()
    report = []
    for name, ref in spec.items():
        if name.startswith("_"):
            continue
        img = ROOT / "data/raw/web_record_images" / name
        if not img.is_file():
            print(f"缺少图片 {img}")
            continue
        t0 = time.time()
        got = reader.read(img.read_bytes(), "image/jpeg")
        dt = time.time() - t0
        rows = []
        for field, want in ref["checks"].items():
            have = norm(got.get(field, ""))
            snippets = [want] if isinstance(want, str) else want
            ok = all(norm(w) in have for w in snippets)
            rows.append({"field": field, "agree": ok, "reader2": want, "kimi": got.get(field)})
        agree = sum(r["agree"] for r in rows)
        print(f"\n== {name}（{ref['kind']}）{dt:.1f}s  两位读者一致 {agree}/{len(rows)}")
        for r in rows:
            print(f"  {'一致' if r['agree'] else '不一致':<4} {r['field']:<11} 第二读者：{str(r['reader2'])[:40]:<42} Kimi：{str(r['kimi'])[:60]}")
        print(f"  第二读者认不出的部分：{ref['unreadable']}")
        print(f"  Kimi 标注不确定：{got.get('uncertain')}")
        print(f"  Kimi 的“处理/处方”栏（需人工判断是否在猜）：{str(got.get('treatment'))[:160]}")
        report.append({"image": name, "seconds": round(dt, 1), "agree": agree, "checks": rows,
                       "uncertain": got.get("uncertain"), "kimi_fields": got})
    dest = ROOT / "data/derived/ocr_crosscheck.json"
    dest.write_text(json.dumps({"model": settings.vlm_model, "results": report}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n结果已写入 {dest.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
