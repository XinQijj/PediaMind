"""Clean the crawled parent questions and draw the red-flag annotation sample (E3).

Steps
  1. load data/raw/parent_questions/<site>/questions.jsonl (written by crawl_parent_questions.py)
  2. recompute the quality flags, estimate the child's age from the text
  3. drop exact and near duplicates (character 3-gram Jaccard >= 0.8; users often post twice)
  4. pool = looks user-written (not identical to the title, not an encyclopedic or third-person
     rewrite) AND clearly about a child
  5. annotation sample from the pool of the --sheet-sites (default 120ask only; xywy text is
     mostly polished by the site), two strata (sampling weights kept in a separate key file):
       R  simple random sample, stratified by site                  -> unbiased prevalence,
                                                                       sensitivity, specificity
       K  extra questions with a strong danger-sign keyword          -> more positives for
                                                                       per-category estimates
     Annotators get one shuffled sheet without strata or keyword hits (blind).

Usage (from the pediamind folder):
  python -I scripts/build_parent_question_pool.py data/raw/parent_questions data/derived/parent_questions
         [--n-random 300] [--n-enriched 100] [--seed 20261116]
Outputs (contain question text: keep them out of any public repository):
  questions_clean.jsonl, annotation_sheet.csv, annotation_key.csv, stats.json
"""
import argparse
import collections
import csv
import importlib.util
import json
import os
import random
import re
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("crawler", os.path.join(HERE, "crawl_parent_questions.py"))
crawler = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(crawler)

NEG = re.compile(r"[没无不未否]")
# Strong danger-sign keywords used only to pick the enrichment stratum K (not labels).
# Categories follow docs/危险信号标注说明.md (NHC flu 2025 / CAP 2019 / MPP 2023 / HFMD 2018,
# WHO danger signs, NICE NG143). Plain "high fever" is excluded: it is common and not a danger
# sign by itself; fever lasting > 3 days or >= 41 C is covered by "持续高热".
STRONG = {
    "抽搐": r"抽搐|惊厥|抽风|(?<![腿脚])抽筋|一抽一抽|抽了(一下|几下|一阵|两下|一次)|抽起来|手脚(在)?抽|"
            r"翻白眼|(两|双)?眼(睛)?(往|向)?上翻|眼球上翻|眼睛发直|眼神发直|口吐白沫|牙关紧闭",
    "意识改变": r"嗜睡|昏睡|叫不醒|精神萎靡|精神差|精神不好|没精神|反应差|昏迷|意识不清",
    "呼吸困难": r"呼吸困难|喘不上|上不来气|气促|呼吸急促|喘憋|三凹|鼻翼扇动|憋气|喘鸣|喉鸣|呻吟|呼吸暂停|"
                r"血氧.{0,8}(8\d|9[0-3])(?!\d)",
    "发绀或循环差": r"发紫|发绀|青紫|嘴唇紫|面色(苍白|发灰|灰)|皮肤发花|花斑|出冷汗",
    "不能进食饮水": r"拒奶|不吃奶|吃不进|喂不进|不吃不喝|喝不进|什么都不吃|拒食",
    "频繁呕吐": r"吐了好几次|频繁呕吐|反复呕吐|呕吐不止|喷射|吃什么吐什么|一直吐",
    "脱水": r"尿少|没有尿|没尿|无尿|尿量少|眼窝凹陷|脱水|哭.{0,2}没.?眼泪",
    # day counts are handled in fever_days(); here only phrases and hyperpyrexia (>= 41 C)
    "持续高热": r"高烧不退|烧不退|持续高烧|持续高热|反复高烧|4[12](\.\d)?\s*(度|℃|°)",
    "瘀点瘀斑": r"瘀点|瘀斑|淤点|淤斑|出血点|紫癜",
    "神经系统": r"前囟.{0,3}(鼓|膨|凸|饱满)|脖子.{0,2}(硬|僵)|颈.{0,2}(强直|僵)|一侧.{0,4}(无力|不能动|不会动)",
    "便血呕血": r"血便|便血|大便带血|大便有血|果酱|黑便|呕血|吐血",
}
# Fever duration. A number right after 出生/生后 or followed by 大/的 is an age, not a duration.
_D = r"(\d{1,2}|[一二两三四五六七八九十]+)"
FEVER_DAYS = re.compile(r"(?:发烧|发热|高烧|高热|烧)[了到起]?.{0,4}?(?<![\d.])" + _D + r"\s*[天日](?![大的])|"
                        r"(?<!出生)(?<!生后)(?<![\d.])" + _D + r"\s*[天日](?![大的])了?.{0,4}(?:发烧|发热|高烧|高热|烧)|"
                        r"(?:发烧|发热|高烧|高热|烧).{0,6}?(一|1|两|2)\s*(?:个)?(?:星期|周)(?![大的])")
FLU = re.compile(r"流感|甲流|乙流")


def fever_days(text):
    """Longest fever duration stated in the text, in days (None if not stated)."""
    best = None
    for m in FEVER_DAYS.finditer(text):
        if m.group(1) or m.group(2):
            n = cn2num(m.group(1) or m.group(2))
        else:
            n = 7 * (cn2num(m.group(3)) or 1)
        if n is not None and (best is None or n > best):
            best = n
    return best


HFMD = re.compile(r"手足口")
HFMD_SEVERE = r"易惊|一惊一惊|惊跳|抖动|手脚抖|萎靡|没精神|精神差|呕吐|坐不稳|站不稳|吸吮无力|眼球"
FEVER = re.compile(r"发烧|发热|体温|烧到|(3[89]|4[01])(\.\d)?\s*(度|℃|°)")

CN_NUM = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10, "半": 0.5}
_N = r"(\d+(?:\.\d+)?|[一二两三四五六七八九十半]+)"
# "X天/X周" is an age only in an age context ("出生12天", "20天大", "24天的宝宝");
# otherwise it is usually an illness duration ("烧了四天").
AGE_RX = re.compile(_N + r"\s*(个半月|个多?月|月龄|月大|周岁|多?岁半?)|"
                    r"(?:出生|生下来|生后)\s*" + _N + r"\s*(天|周)|" +
                    _N + r"\s*(天|周)\s*(?=大|的(?:宝宝|宝贝|新生儿|婴儿|孩子|小孩|娃|宝))")


def cn2num(s):
    if re.fullmatch(r"\d+(\.\d+)?", s):
        return float(s)
    if s == "十":
        return 10
    if "十" in s:
        a, _, b = s.partition("十")
        return (CN_NUM.get(a, 1) if a else 1) * 10 + (CN_NUM.get(b, 0) if b else 0)
    return sum(CN_NUM.get(c, 0) for c in s) or None


def age_months(text):
    """First explicit age mention converted to months (rough; for descriptive statistics only)."""
    if re.search(r"新生儿|刚出生", text):
        return 0.5
    for m in AGE_RX.finditer(text):
        g = m.groups()
        num, unit = next((g[i], g[i + 1]) for i in (0, 2, 4) if g[i] is not None)
        n = cn2num(num)
        if n is None:
            continue
        if "岁" in unit:
            return n * 12 + (6 if unit.endswith("半") else 0)
        if "月" in unit:
            return n + (0.5 if unit.startswith("个半") else 0)
        if unit == "天":
            return n / 30
        if unit == "周":
            return n / 4.3
    if "满月" in text:
        return 1
    return None


def age_bin(m):
    if m is None:
        return "未提及"
    for hi, name in ((3, "<3月"), (12, "3-12月"), (36, "1-3岁"), (72, "3-6岁"), (144, "6-12岁"), (216, "12-18岁")):
        if m < hi:
            return name
    return ">=18岁"


CLAUSE_BREAK = re.compile(r"[，。！？；,.!?;、\s]")


def affirmed(rx, text):
    """A match without a negation word in the 3 preceding characters of the same clause."""
    for m in re.finditer(rx, text):
        prefix = text[max(0, m.start() - 3):m.start()]
        cut = [i for i, ch in enumerate(prefix) if CLAUSE_BREAK.match(ch)]
        if cut:
            prefix = prefix[cut[-1] + 1:]
        if not NEG.search(prefix):
            return True
    return False


def strong_hits(text, months):
    hits = [k for k, rx in STRONG.items() if affirmed(rx, text)]
    days = fever_days(text)
    # most official documents: >= 5 days (G02, G03, NICE); flu protocol G05: > 3 days
    if "持续高热" not in hits and days is not None and (days >= 5 or (days > 3 and FLU.search(text))):
        hits.append("持续高热")
    if months is not None and months < 3 and FEVER.search(text):
        hits.append("小月龄发热")
    if HFMD.search(text) and affirmed(HFMD_SEVERE, text):
        hits.append("手足口病重症征象")
    return hits


TEMPLATE = re.compile(r"病情描述(发病时间主要症状症状变化等)?|想得到怎样的帮助|曾经的治疗情况和效果|健康咨询描述|"
                      r"需要什么帮助|医生你好|医生您好|你好|您好|请问")


def shingles(s, k=3):
    s = TEMPLATE.sub("", s)
    return {s[i:i + k] for i in range(max(1, len(s) - k + 1))}


def near_dup(a, b):
    """Same question posted twice with small edits (pilot pair: Jaccard 0.45, overlap 0.73)."""
    inter = len(a & b)
    if not inter:
        return False
    jac = inter / len(a | b)
    return jac >= 0.8 or (jac >= 0.4 and inter / min(len(a), len(b)) >= 0.65)


def load(raw_dir):
    recs = []
    for site in sorted(os.listdir(raw_dir)):
        p = os.path.join(raw_dir, site, "questions.jsonl")
        if os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                for line in f:
                    try:
                        recs.append(json.loads(line))
                    except ValueError:          # a line still being written by a running crawl
                        pass
    return recs


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("raw_dir")
    ap.add_argument("out_dir")
    ap.add_argument("--n-random", type=int, default=300)
    ap.add_argument("--n-enriched", type=int, default=100)
    ap.add_argument("--seed", type=int, default=20261116)
    # xywy is kept in the cleaned data and statistics but not sampled for annotation: a manual
    # check on 2026-11-16 found most of its questions polished by the site or hospital-marketing seeds
    ap.add_argument("--sheet-sites", default="120ask", help="sites the annotation sample is drawn from")
    a = ap.parse_args()
    os.makedirs(a.out_dir, exist_ok=True)

    recs = load(a.raw_dir)
    seen, uniq = set(), []
    for r in recs:                              # same question fetched twice (resume) -> keep first
        if (r["site"], r["qid"]) not in seen:
            seen.add((r["site"], r["qid"]))
            uniq.append(r)
    recs = sorted(uniq, key=lambda r: (r["site"], int(r["qid"])))

    for r in recs:
        r["pq_id"] = f"PQ-{r['site']}-{r['qid']}"
        text = r["title"] + "\n" + r["description"]
        r["quality"] = crawler.quality(r["title"], r["description"])
        r["age_months_text"] = age_months(text)
        r["strong_keywords"] = strong_hits(text, r["age_months_text"])
        r["norm"] = crawler.norm_cmp(text)
        r["dup_of"] = None

    # exact, then near duplicates (only among records that are not already duplicates)
    first = {}
    for r in recs:
        if r["norm"] in first:
            r["dup_of"] = first[r["norm"]]
        else:
            first[r["norm"]] = r["pq_id"]
    cand = [r for r in recs if r["dup_of"] is None and len(r["norm"]) >= 20]
    sh = [shingles(r["norm"]) for r in cand]
    dup_pairs = []
    for i in range(len(cand)):
        if cand[i]["dup_of"]:
            continue
        for j in range(i + 1, len(cand)):
            if not cand[j]["dup_of"] and near_dup(sh[i], sh[j]):
                cand[j]["dup_of"] = cand[i]["pq_id"]
                dup_pairs.append((cand[i]["pq_id"], cand[j]["pq_id"]))
    with open(os.path.join(a.out_dir, "near_duplicates.txt"), "w", encoding="utf-8") as f:
        byid = {r["pq_id"]: r for r in recs}
        for x, y in dup_pairs:                  # for a manual check of the merge rule
            for pid in (x, y):
                desc = re.sub(r"\s+", " ", byid[pid]["description"])
                f.write(f"{pid}\t{byid[pid]['title']} || {desc}\n")
            f.write("\n")

    pool = [r for r in recs if r["dup_of"] is None and r["quality"]["pool_candidate"]]

    # ---- sampling
    rng = random.Random(a.seed)
    sheet_sites = {s for s in a.sheet_sites.split(",") if s}
    frame = [r for r in pool if r["site"] in sheet_sites]          # sampling frame
    by_site = collections.defaultdict(list)
    for r in frame:
        by_site[r["site"]].append(r)
    n_r = min(a.n_random, len(frame))
    alloc = {s: round(n_r * len(v) / len(frame)) for s, v in by_site.items()} if frame else {}
    while sum(alloc.values()) > n_r:
        alloc[max(alloc, key=alloc.get)] -= 1
    while sum(alloc.values()) < n_r:
        alloc[max(alloc, key=lambda s: len(by_site[s]) - alloc[s])] += 1
    sample_r = []
    for s, v in sorted(by_site.items()):
        sample_r += [dict(r, stratum="R", weight=len(v) / alloc[s]) for r in rng.sample(v, alloc[s])] if alloc[s] else []
    taken = {r["pq_id"] for r in sample_r}
    kw_left = [r for r in frame if r["strong_keywords"] and r["pq_id"] not in taken]
    n_k = min(a.n_enriched, len(kw_left))
    kw_pool_size = sum(1 for r in pool if r["strong_keywords"])
    sample_k = [dict(r, stratum="K", weight=len(kw_left) / n_k) for r in rng.sample(kw_left, n_k)] if n_k else []
    sheet = sample_r + sample_k
    rng.shuffle(sheet)

    # ---- outputs
    with open(os.path.join(a.out_dir, "questions_clean.jsonl"), "w", encoding="utf-8") as f:
        for r in recs:
            f.write(json.dumps({k: v for k, v in r.items() if k != "norm"}, ensure_ascii=False) + "\n")

    label_cols = ["有效提问(是/否)", "关于儿童(是/否/不确定)", "危险信号(有/无/不确定)",
                  "危险信号类别(可多选，用;分隔)", "依据(摘抄原文)", "备注"]
    with open(os.path.join(a.out_dir, "annotation_sheet.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["序号", "编号", "来源", "发布时间", "科室", "标题", "描述"] + label_cols)
        for i, r in enumerate(sheet, 1):
            w.writerow([i, r["pq_id"], {"120ask": "有问必答", "xywy": "寻医问药"}.get(r["site"], r["site"]),
                        (r.get("post_time") or "")[:10], "/".join(r.get("dept_path") or []),
                        r["title"], r["description"]] + [""] * len(label_cols))
    with open(os.path.join(a.out_dir, "annotation_key.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["编号", "抽样层", "抽样权重", "关键词命中(仅供分析，勿给标注员)", "文本年龄(月)", "url"])
        for r in sheet:
            w.writerow([r["pq_id"], r["stratum"], round(r["weight"], 3), ";".join(r["strong_keywords"]),
                        "" if r["age_months_text"] is None else round(r["age_months_text"], 1), r["url"]])

    def pct(n, d):
        return round(100 * n / d, 1) if d else None

    stats = {"raw_records": len(recs), "by_site": {}}
    for s in sorted({r["site"] for r in recs}):
        rs = [r for r in recs if r["site"] == s]
        ps = [r for r in pool if r["site"] == s]
        q = [r["quality"] for r in rs]
        months = collections.Counter((r.get("post_time") or "")[:7] for r in rs)
        stats["by_site"][s] = {
            "fetched_questions": len(rs),
            "desc_same_as_title_pct": pct(sum(x["desc_same_as_title"] for x in q), len(rs)),
            "explainer_style_pct": pct(sum(x["explainer_style"] for x in q), len(rs)),
            "rewritten_style_pct": pct(sum(x["rewritten_style"] for x in q), len(rs)),
            "genuine_style_pct": pct(sum(x["genuine_style"] for x in q), len(rs)),
            "child_cue_pct": pct(sum(x["child_cue"] for x in q), len(rs)),
            "duplicates": sum(1 for r in rs if r["dup_of"]),
            "pool": len(ps),
            "pool_pct_of_fetched": pct(len(ps), len(rs)),
            "post_month_range": [min(months), max(months)] if months else None,
            "post_months_top": months.most_common(8),
            "pool_desc_chars_median": statistics.median([r["quality"]["desc_chars"] for r in ps]) if ps else None,
            "pool_first_person_pct": pct(sum(r["quality"]["first_person"] for r in ps), len(ps)),
        }
    stats["pool_total"] = len(pool)
    stats["pool_age_bins"] = collections.Counter(age_bin(r["age_months_text"]) for r in pool).most_common()
    stats["pool_dept_top"] = collections.Counter("/".join(r.get("dept_path") or []) for r in pool).most_common(12)
    stats["pool_strong_keyword_any_pct"] = pct(kw_pool_size, len(pool))
    stats["pool_strong_keyword_counts"] = collections.Counter(k for r in pool for k in r["strong_keywords"]).most_common()
    stats["annotation_sheet"] = {"total": len(sheet), "sheet_sites": sorted(sheet_sites),
                                 "sampling_frame": len(frame), "R_random": len(sample_r),
                                 "K_enriched": len(sample_k), "R_allocation_by_site": alloc,
                                 "K_candidates": len(kw_left),
                                 "frame_strong_keyword_pct": pct(sum(1 for r in frame if r["strong_keywords"]), len(frame)),
                                 "seed": a.seed}
    with open(os.path.join(a.out_dir, "stats.json"), "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=1)
    print(json.dumps(stats, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
