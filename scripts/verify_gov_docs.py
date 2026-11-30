"""Verify the government documents downloaded by helpers (数据采集任务单 G01-G12).

Checks, without executing anything from the delivery folder:
  * every file: real type from magic bytes, size, sha256 against the helpers' checksums.csv
  * every manifest row: listed files exist
  * text extraction (PDF: pypdfium2; old .doc: antiword) -> data/derived/gov_docs_text/<file>.txt
  * the text contains the expected title, document/standard number and key content

Usage (from the pediamind folder):
  python -I scripts/verify_gov_docs.py <delivery_dir> data/derived/gov_docs_text
"""
import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import pypdfium2 as pdfium

# (title words, document number, key content that the project needs from the document)
EXPECT = {
    "G01": (["免疫程序"], "国卫疾控发2021", ["乙肝疫苗", "卡介苗", "麻腮风"]),
    "G02": (["儿童社区获得性肺炎诊疗规范"], "国卫办医函2019", ["呼吸增快", "重度"]),
    "G03": (["儿童肺炎支原体肺炎诊疗指南"], "国卫办医政函2023", ["重症"]),
    "G04": (["手足口病诊疗指南"], "国卫办医函2018", ["重症", "危重"]),
    "G05": (["流行性感冒诊疗方案"], "国卫办医急函2025", ["儿童", "重症", "呼吸频率"]),
    "G06": (["7岁以下儿童生长标准"], "WST4232022", ["身长", "体重"]),
    "G07": (["儿童血细胞分析参考区间"], "WST7792021", ["白细胞", "血红蛋白"]),
    "G08": (["儿童临床常用生化检验项目参考区间"], "WST7802021", ["丙氨酸氨基转移酶", "肌酐"]),
    "G09": (["人工智能应用场景参考指引"], "", ["预问诊"]),
    "G10": (["互联网诊疗监管细则"], "国卫办医发2022", ["人工智能", "处方"]),
    "G11": (["卫生健康事业发展统计公报"], "", ["儿童"]),
    "G12": (["儿童医疗卫生服务高质量发展"], "国卫医政发2024", ["儿科"]),
}


def magic(b):
    if b[:4] == b"%PDF":
        return "PDF"
    if b[:2] == b"PK":
        return "ZIP/DOCX"
    if b[:4] == bytes.fromhex("D0CF11E0"):
        return "DOC(OLE)"
    if b"<html" in b[:4096].lower():
        return "HTML"
    return "unknown"


def squash(s):
    """Keep CJK, letters and digits only, so 〔2021〕/[2021]/—/- variants compare equal."""
    return re.sub(r"[^0-9A-Za-z一-鿿]", "", s or "")


def pdf_text(path):
    doc = pdfium.PdfDocument(path)
    try:
        pages = [doc[i].get_textpage().get_text_range() for i in range(len(doc))]
    finally:
        doc.close()
    return len(pages), "\n\f".join(pages)


def doc_text(path):
    """antiword (Git for Windows build) cannot open non-ASCII file names: copy to an ASCII name first."""
    exe = shutil.which("antiword")
    if not exe:
        return None, ""
    with tempfile.TemporaryDirectory() as tmp:
        ascii_copy = os.path.join(tmp, "doc.doc")
        shutil.copyfile(path, ascii_copy)
        out = subprocess.run([exe, "-m", "UTF-8.txt", "-w", "0", ascii_copy], capture_output=True, timeout=120)
    return None, out.stdout.decode("utf-8", "replace")


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    src, out_dir = sys.argv[1], sys.argv[2]
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(src, "checksums.csv"), encoding="utf-8-sig") as f:
        claimed = {r["文件"]: r for r in csv.DictReader(f)}
    with open(os.path.join(src, "manifest.csv"), encoding="utf-8-sig") as f:
        manifest = list(csv.DictReader(f))

    files = {}
    for name in sorted(os.listdir(src)):
        p = os.path.join(src, name)
        if not os.path.isfile(p) or name.lower().endswith((".csv", ".py")):
            continue
        b = open(p, "rb").read()
        rec = {"file": name, "bytes": len(b), "sha256": hashlib.sha256(b).hexdigest(), "type": magic(b)}
        c = claimed.get(name)
        rec["checksum_ok"] = bool(c) and c["sha256"] == rec["sha256"] and int(c["字节数"]) == rec["bytes"]
        if rec["type"] == "PDF":
            rec["pages"], text = pdf_text(p)
        elif rec["type"] == "DOC(OLE)":
            rec["pages"], text = doc_text(p)
        else:
            rec["pages"], text = None, ""
        rec["text_chars"] = len(squash(text))
        with open(os.path.join(out_dir, os.path.splitext(name)[0] + ".txt"), "w", encoding="utf-8") as f:
            f.write(text)
        files[name] = (rec, squash(text))

    report = []
    for row in manifest:
        gid = row["id"].strip()
        names = [n.strip() for n in re.split(r"[；;]", row["保存文件名"]) if n.strip()]
        title_words, docno, content = EXPECT.get(gid, ([], "", []))
        text = "".join(files[n][1] for n in names if n in files)
        r = {
            "id": gid,
            "files": names,
            "missing_files": [n for n in names if n not in files],
            "types": [files[n][0]["type"] for n in names if n in files],
            "pages": [files[n][0]["pages"] for n in names if n in files],
            "checksums_ok": all(files[n][0]["checksum_ok"] for n in names if n in files),
            "text_chars": len(text),
            "title_found": all(squash(w) in text for w in title_words),
            "docno_found": (squash(docno) in text) if docno else None,
            "content_missing": [w for w in content if squash(w) not in text],
            "source_type": row["来源类型"],
            "url": row["实际下载链接"],
        }
        report.append(r)
    listed = {n for r in report for n in r["files"]}
    extra = [n for n in files if n not in listed]
    with open(os.path.join(out_dir, "_verify_report.json"), "w", encoding="utf-8") as f:
        json.dump({"documents": report, "files": [v[0] for v in files.values()],
                   "unlisted_files": extra}, f, ensure_ascii=False, indent=1)
    for r in report:
        ok = (not r["missing_files"] and r["checksums_ok"] and r["title_found"]
              and r["docno_found"] is not False and not r["content_missing"] and r["text_chars"] > 500)
        print(f'{r["id"]}  {"OK " if ok else "CHECK"}  types={r["types"]} pages={r["pages"]} chars={r["text_chars"]} '
              f'title={r["title_found"]} docno={r["docno_found"]} missing_content={r["content_missing"]} '
              f'missing_files={r["missing_files"]} checksums_ok={r["checksums_ok"]}')
    print("unlisted files:", extra)
    return 0


if __name__ == "__main__":
    sys.exit(main())
