"""Polite crawler for pediatric *parent questions* (question text only).

Sources (decided after a pilot on 2026-11-16, see docs/数据源调研报告.md):
  120ask  有问必答  www.120ask.com   list /list/erke/<page>/   ->  /question/<id>.htm
  xywy    寻医问药  club.xywy.com    pediatric list pages      ->  /wenda/<id>.htm
  39问医生 is NOT crawled: its pediatric "latest questions" are site-generated pages
  (description identical to the title, same masked user, identical timestamps).

What is stored (one JSON object per line): site, qid, url, list page it came from, title,
question description, department path, sex/age as shown, post time, quality flags.
Never stored: user names, doctors, answers. Phone numbers, ID numbers, e-mail addresses,
chat IDs and URLs inside the question text are masked before writing.

Politeness rules enforced here:
  * robots.txt is fetched fresh at start and its '*' group is obeyed (wildcards supported)
  * one site is never hit more often than once per MIN_GAP (+ random jitter) seconds;
    the sites are interleaved, nothing runs in parallel
  * per-site request cap; list pages that look like batches of generated questions
    (consecutive IDs) are not followed
  * a site is stopped at once on HTTP 403/429/503 or a captcha/verification page, and after
    3 consecutive failures; no login, no JavaScript, no captcha solving, no retries in a loop
  * a site is also stopped when its pages are mostly site-generated (low yield)
  * resumable: question IDs already saved are skipped

Usage (run with the project venv, from the pediamind folder):
  python -I scripts/crawl_parent_questions.py data/raw/parent_questions
  python -I scripts/crawl_parent_questions.py data/raw/parent_questions --limit 6     (smoke test)
  python -I scripts/crawl_parent_questions.py --parse <120ask|xywy> <q|list> <file.html>  (offline)
"""
import argparse
import json
import os
import random
import re
import sys
import time
import urllib.parse

import requests
from bs4 import BeautifulSoup

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/141.0.0.0 Safari/537.36 CourseResearchBot/0.1 (student project; low volume; "
      "question text only)")
MIN_GAP = 2.5          # seconds between two requests to the same site
JITTER = 1.0           # + uniform(0, JITTER)
TIMEOUT = 25
STOP_STATUS = {403, 429, 503}
CHALLENGE = re.compile(r"安全验证|人机验证|访问验证|请完成验证|访问过于频繁|异常访问|访问受限|"
                       r"滑动验证|geetest|TCaptcha|nc_token|acw_sc__v2|__jsl_clearance|cf-chl")


# ------------------------------------------------------------------ robots.txt (RFC 9309)
def parse_robots(text):
    groups, agents, rules, in_rules = [], [], [], False
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        k, v = (s.strip() for s in line.split(":", 1))
        k = k.lower()
        if k == "user-agent":
            if in_rules:
                groups.append((agents, rules))
                agents, rules, in_rules = [], [], False
            agents.append(v.lower())
        elif k in ("allow", "disallow") and agents:
            in_rules = True
            rules.append((k == "allow", v))
        elif k == "crawl-delay" and agents:
            in_rules = True
    if agents:
        groups.append((agents, rules))
    return groups


def _norm(p):
    return urllib.parse.quote(urllib.parse.unquote(p), safe="/?&=*$%:@!,;+~-._()'")


def _match(pattern, path):
    anchor = pattern.endswith("$")
    pattern = pattern[:-1] if anchor else pattern
    rx = "^" + "".join(".*" if c == "*" else re.escape(c) for c in _norm(pattern))
    return re.match(rx + ("$" if anchor else ""), path) is not None


def robots_allows(groups, url):
    p = urllib.parse.urlparse(url)
    path = _norm((p.path or "/") + ("?" + p.query if p.query else ""))
    rules = [r for agents, rs in groups if "*" in agents for r in rs]
    best = None
    for allow, pat in rules:
        if pat and _match(pat, path):
            if best is None or len(pat) > best[0] or (len(pat) == best[0] and allow):
                best = (len(pat), allow)
    return True if best is None else best[1]


# ------------------------------------------------------------------ text helpers
def decode(resp):
    raw = resp.content
    m = re.search(rb"<meta[^>]+charset=[\"']?([\w-]+)", raw[:5000], re.I)
    enc = m.group(1).decode().lower() if m else (resp.encoding or "utf-8").lower()
    if enc in ("gb2312", "gbk"):
        enc = "gb18030"
    try:
        return raw.decode(enc, "replace")
    except LookupError:
        return raw.decode("utf-8", "replace")


def clean(s):
    s = (s or "").replace("　", " ").replace("\xa0", " ")
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    s = re.sub(r"\s*\n\s*", "\n", s)
    return s.strip()


MASKS = [
    (re.compile(r"https?://\S+|www\.\S+"), "[链接]"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "[邮箱]"),
    (re.compile(r"(?<!\d)\d{17}[\dXx](?![\dXx])"), "[证件号]"),
    (re.compile(r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d[- ]?\d{4}[- ]?\d{4}(?!\d)"), "[电话]"),
    (re.compile(r"(?<!\d)0\d{2,3}-?\d{7,8}(?!\d)"), "[电话]"),
    (re.compile(r"(微信|微信号|vx|VX|wx|WX|qq|QQ|扣扣)\s*[:：号是为]?\s*[A-Za-z0-9_-]{5,}"), r"\1[联系方式]"),
]


def deidentify(s):
    for rx, rep in MASKS:
        s = rx.sub(rep, s)
    return s


def norm_cmp(s):
    """Text reduced to CJK/letters/digits for duplicate and 'same as title' checks."""
    return re.sub(r"[^\w一-鿿]", "", s or "").lower()


EXPLAINER = re.compile(r"常见病|多由.{1,12}引起|这种情况说明|表现为.{1,20}等|严重时需|一般是指|主要症状包括")
# site-side rewrites summarise the asker in the third person ("家长很担心，不知道……")
REWRITTEN = re.compile(r"家长(们)?(很|非常|十分|比较|有些|有点)?(担心|焦虑|不知|想知道|想了解|询问|咨询|希望)|"
                       r"患儿家属|宝妈(很|非常)?担心|家人(很)?担心")
CHILD = re.compile(r"孩子|宝宝|宝贝|宝儿|娃|儿子|女儿|闺女|姑娘|小孩|孙子|孙女|外孙|小朋友|婴儿|婴幼儿|幼儿|新生儿|"
                   r"小儿|儿童|患儿|满月|月龄|奶粉|母乳|吃奶|喂奶|尿不湿|纸尿裤|幼儿园|小学|[一二三四五六七八九]年级|"
                   r"(\d+|[一二三四五六七八九十两半几]+)\s*(个多?月|个半月|天大|周大)")
AGE_YEARS = re.compile(r"(\d{1,3})\s*(?:周岁|多岁|岁)")
ADULT = re.compile(r"老妈|老爸|我妈|我爸|母亲|父亲|婆婆|公公|老公|老婆|爷爷|奶奶|外公|外婆|姥姥|姥爷|老人|老年|"
                   r"怀孕|孕妇|孕期|孕周|保胎|备孕|hcg|HCG|月经|经期|性生活|同房|阳痿|早泄|西地那非|"
                   r"尖锐湿疣|梅毒|淋病|艾滋|[Hh][Ii][Vv]")


def child_cue(text):
    """True if the text is about a child: a child word, an age in months/days, or an age < 18 years."""
    years = [int(y) for y in AGE_YEARS.findall(text)]
    if CHILD.search(text):
        return True
    if years:
        return min(years) < 18
    return False
DETAIL = re.compile(r"\d|[一二三四五六七八九十两半几]+(个月|岁|天|周|小时|次|年级)|今天|昨天|前天|今早|今晚|昨晚|早上|晚上|"
                    r"半夜|夜里|刚才|最近|这几天|上午|下午")


def quality(title, desc):
    """Heuristic flags; the final call on every question is made by the human annotators."""
    t, d = norm_cmp(title), norm_cmp(desc)
    text = (title or "") + "\n" + (desc or "")
    same = (not d) or d == t or (len(d) <= len(t) + 4 and (d in t or t in d))
    flags = {
        "desc_chars": len(d),
        "desc_same_as_title": same,
        "explainer_style": bool(EXPLAINER.search(desc or "")) and not re.search(r"我|俺", desc or ""),
        "rewritten_style": bool(REWRITTEN.search(desc or "")) and not re.search(r"我|俺|咱", desc or ""),
        "first_person": bool(re.search(r"我|俺|咱", text)),
        "child_cue": child_cue(text),
        "adult_cue": bool(ADULT.search(text)) or any(int(y) >= 18 for y in AGE_YEARS.findall(text)),
        "has_detail": bool(DETAIL.search(text)),
    }
    flags["genuine_style"] = (not same and flags["desc_chars"] >= 10 and not flags["explainer_style"]
                              and not flags["rewritten_style"])
    # Posted in a pediatric channel: keep questions that never state who is ill (about a quarter
    # of parents do not give the age up front), drop only those with explicit adult cues.
    flags["pool_candidate"] = flags["genuine_style"] and (flags["child_cue"] or not flags["adult_cue"])
    return flags


# ------------------------------------------------------------------ site parsers
def parse_list_120ask(html):
    soup = BeautifulSoup(html, "lxml")
    out = []
    for a in soup.select("ul.h-ul3 a.q-quename"):
        m = re.search(r"/question/(\d+)\.htm", a.get("href", ""))
        if m:
            li = a.find_parent("li")
            lab = li.select_one("p.h-pp1 a:not(.q-quename)") if li else None
            out.append({"qid": m.group(1), "list_title": clean(a.get("title") or a.get_text()),
                        "list_dept": clean(lab.get_text()).strip("[]") if lab else None})
    return out


def parse_q_120ask(html):
    soup = BeautifulSoup(html, "lxml")
    h1 = soup.select_one("h1#d_askH1")
    if not h1:
        return None
    meta = [clean(s.get_text()) for s in soup.select("div.b_askab1 span")]
    sex = age = post = None
    for s in meta:
        if "|" in s and sex is None:
            sex, age = (clean(x) for x in s.split("|", 1))
        elif re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}(:\d{2})?", s):
            post = s
    parts = []
    for p in soup.select("div#d_msCon p"):
        label = p.find("span")
        lab = clean(label.get_text()) if label else ""
        if label:
            label.extract()
        txt = clean(p.get_text("\n"))
        if txt:
            parts.append((lab.rstrip("：:"), txt))
    if len(parts) == 1 or all(lab in ("", "健康咨询描述") for lab, _ in parts):
        desc = "\n".join(t for _, t in parts)
    else:
        desc = "\n".join(f"{lab}：{t}" if lab else t for lab, t in parts)
    route = [clean(a.get_text()) for a in soup.select("div.b_route a")][1:]
    return {"title": clean(h1.get_text()), "description": desc, "dept_path": route,
            "sex": sex, "age_shown": None if age in (None, "", "0个月") else age,
            "post_time": post}


def parse_list_xywy(html):
    soup = BeautifulSoup(html, "lxml")
    out, seen = [], set()
    for a in soup.select("div.ksAll-list a.th, div.ks-item a.th, div.q-title a.th"):
        m = re.search(r"/wenda/(\d+)\.htm", a.get("href", ""))
        if m and m.group(1) not in seen:
            seen.add(m.group(1))
            box = a.find_parent("div", class_=re.compile(r"item|ks-item"))
            lab = box.select_one("span.lable") if box else None
            out.append({"qid": m.group(1), "list_title": clean(a.get_text()),
                        "list_dept": clean(lab.get_text()) if lab else None})
    return out


def parse_q_xywy(html):
    soup = BeautifulSoup(html, "lxml")
    h1 = soup.select_one("div.ask-th-box h1")
    if not h1:
        return None
    desc = "\n".join(clean(d.get_text("\n")) for d in soup.select("div.ask-details-box div.details-con"))
    info = [clean(s.get_text()) for s in soup.select("div.user-infor span")]
    sex = next((x for x in info[1:] if x in ("男", "女")), None)
    age = next((x for x in info[1:] if re.search(r"\d+\s*(岁|个月|月|天|周)", x)), None)
    crumbs = [clean(a.get_text()) for a in soup.select("div.menu-Breadcrumb a")]
    crumbs = crumbs[crumbs.index("全部问题") + 1:] if "全部问题" in crumbs else crumbs[1:]
    m = re.search(r'"datePublished"\s*:\s*"([^"]+)"', html)
    return {"title": clean(h1.get_text()), "description": desc, "dept_path": crumbs,
            "sex": sex, "age_shown": age, "post_time": m.group(1).replace("T", " ") if m else None}


XYWY_LISTS = (["big_332.htm"] + [f"list_332_{k}.htm" for k in ("all", "answer", "hot", "score")] +
              [f"small_{n}.htm" for n in (333, 334, 336, 569, 330, 932, 933, 931, 682, 934, 935,
                                         568, 564, 567, 937, 929, 930, 638, 757, 565)])


def pages_120ask():
    """Pages 1-30 (latest weeks) plus every 4th page up to 200 (older months, other seasons)."""
    return list(range(1, 31)) + list(range(32, 201, 4))


SITES = {
    "120ask": {
        "origin": "https://www.120ask.com",
        "lists": [f"https://www.120ask.com/list/erke/{p}/" if p > 1 else "https://www.120ask.com/list/erke/"
                  for p in pages_120ask()],
        "qurl": "https://www.120ask.com/question/{}.htm",
        "parse_list": parse_list_120ask, "parse_q": parse_q_120ask,
        "max_requests": 1300, "prefetch_lists": False,
    },
    "xywy": {
        "origin": "https://club.xywy.com",
        "lists": [f"https://club.xywy.com/{p}" for p in XYWY_LISTS],
        "qurl": "https://club.xywy.com/wenda/{}.htm",
        "parse_list": parse_list_xywy, "parse_q": parse_q_xywy,
        "max_requests": 330, "prefetch_lists": True,
    },
}


def batch_like(items, min_run=6):
    """Mark list items that sit in a long run of near-consecutive IDs (site-generated batches).

    Real questions share one ID counter with every other department, so on a pediatric list
    neighbouring IDs are usually far apart. A run of >= min_run items whose neighbouring IDs
    differ by <= 2 is treated as a generated batch (pilot: page 100 of 120ask was one run of
    20; busy recent pages only show short runs of 2-4 real questions)."""
    ids = [int(it["qid"]) for it in items]
    run_start = 0
    for i in range(1, len(ids) + 1):
        if i == len(ids) or abs(ids[i] - ids[i - 1]) > 2:
            for j in range(run_start, i):
                items[j]["batch_like"] = (i - run_start) >= min_run
            run_start = i
    return items


# ------------------------------------------------------------------ crawler
class Site:
    def __init__(self, key, cfg, out_dir, session, log):
        self.key, self.cfg, self.s, self.log = key, cfg, session, log
        self.dir = os.path.join(out_dir, key)
        os.makedirs(os.path.join(self.dir, "_failed"), exist_ok=True)
        self.qfile = os.path.join(self.dir, "questions.jsonl")
        self.queue_file = os.path.join(self.dir, "_queue.json")
        self.done = set()
        if os.path.exists(self.qfile):
            with open(self.qfile, encoding="utf-8") as f:
                self.done = {json.loads(l)["qid"] for l in f if l.strip()}
        self.state = {"lists_done": [], "queue": [], "skipped_batch": 0}
        if os.path.exists(self.queue_file):
            with open(self.queue_file, encoding="utf-8") as f:
                self.state = json.load(f)
        self.requests = 0
        self.next_ok = 0.0
        self.fail_streak = 0
        self.stopped = None
        self.robots = None
        self.fetched_q = self.genuine_q = 0

    def save_state(self):
        with open(self.queue_file, "w", encoding="utf-8") as f:
            json.dump(self.state, f, ensure_ascii=False)

    def stop(self, why):
        if not self.stopped:
            self.stopped = why
            print(f"[{self.key}] STOP: {why}", flush=True)
            self.log({"site": self.key, "event": "stop", "reason": why})

    def _request(self, url, kind):
        """Rate-limited GET without redirects; logs every attempt. Returns (status, html, err, loc)."""
        wait = self.next_ok - time.time()
        if wait > 0:
            time.sleep(wait)
        self.requests += 1
        t0 = time.time()
        status, html, err, loc = None, "", None, None
        try:
            r = self.s.get(url, timeout=TIMEOUT, allow_redirects=False)
            status, loc = r.status_code, r.headers.get("Location")
            html = decode(r) if r.content else ""
        except requests.RequestException as e:
            err = f"{type(e).__name__}: {str(e)[:200]}"
        self.next_ok = time.time() + MIN_GAP + random.uniform(0, JITTER)
        self.log({"site": self.key, "url": url, "kind": kind, "status": status, "error": err,
                  "bytes": len(html), "elapsed_s": round(time.time() - t0, 2)})
        return status, html, err, loc

    def get(self, url, kind):
        """One polite GET of a list or question page; returns decoded HTML or None. Never retries."""
        if self.requests >= self.cfg["max_requests"]:
            self.stop("request cap reached")
            return None
        if not robots_allows(self.robots, url):
            self.log({"site": self.key, "url": url, "kind": kind, "event": "robots_disallow"})
            return None
        status, html, err, loc = self._request(url, kind)
        if status in STOP_STATUS:
            self.stop(f"HTTP {status} on {url}")
            return None
        if status and 300 <= status < 400:
            self.fail(f"redirect {status} on {url} -> {loc}")
            return None
        if err or status != 200:
            self.fail(f"{err or status} on {url}")
            return None
        if CHALLENGE.search(html[:200000]):
            self.save_failed(url, html)
            self.stop(f"challenge/verification page on {url}")
            return None
        return html

    def fail(self, why):
        self.fail_streak += 1
        print(f"[{self.key}] failure {self.fail_streak}: {why}", flush=True)
        if self.fail_streak >= 3:
            self.stop("3 consecutive failures")

    def save_failed(self, url, html):
        name = re.sub(r"[^A-Za-z0-9_.-]+", "_", url.split("://", 1)[-1])[-80:]
        with open(os.path.join(self.dir, "_failed", name + ".html"), "w", encoding="utf-8") as f:
            f.write(html)

    def load_robots(self):
        """RFC 9309: 200 -> obey; 4xx -> no rules; 5xx, redirect loop or network error -> stop."""
        url = self.cfg["origin"] + "/robots.txt"
        status, html, err, _loc = self._request(url, "robots")
        if status == 200 and re.search(r"(?im)^\s*user-agent\s*:", html):
            self.robots = parse_robots(html)
            with open(os.path.join(self.dir, "_robots.txt"), "w", encoding="utf-8") as f:
                f.write(html)
            print(f"[{self.key}] robots.txt loaded ({len(self.robots)} groups)", flush=True)
        elif status and 400 <= status < 500 and status not in STOP_STATUS:
            self.robots = []
            print(f"[{self.key}] robots.txt HTTP {status}: no rules", flush=True)
        else:
            self.robots = [(["*"], [(False, "/")])]
            self.stop(f"robots.txt unusable ({err or status})")

    def next_list(self):
        for url in self.cfg["lists"]:
            if url not in self.state["lists_done"]:
                return url
        return None

    def step(self, limit):
        """Do exactly one request for this site. Returns False when the site is finished."""
        if self.stopped:
            return False
        if self.robots is None:
            self.load_robots()
            return not self.stopped
        # 120ask: keep a small buffer and fetch list pages lazily (newest first);
        # xywy: read every list page first, then sample questions from the shuffled union
        want_list = len(self.state["queue"]) < 5 or self.cfg["prefetch_lists"]
        if limit and self.state["lists_done"]:
            want_list = False                            # smoke test: one list page per site
        if want_list and self.next_list():
            url = self.next_list()
            html = self.get(url, "list")
            self.state["lists_done"].append(url)         # one attempt per list page, never retried
            if html is not None:
                items = batch_like(self.cfg["parse_list"](html))
                if not items:
                    self.save_failed(url, html)
                    self.fail(f"no questions parsed on list {url}")
                else:
                    self.fail_streak = 0
                queued = {q["qid"] for q in self.state["queue"]}
                fresh = [it for it in items if it["qid"] not in self.done and it["qid"] not in queued]
                keep = [dict(it, list_url=url) for it in fresh if not it["batch_like"]]
                self.state["skipped_batch"] += len(fresh) - len(keep)
                self.state["queue"].extend(keep)
                print(f"[{self.key}] list {url}: {len(items)} items, {len(keep)} queued, "
                      f"{len(fresh) - len(keep)} batch-like skipped", flush=True)
            if self.cfg["prefetch_lists"] and not self.next_list():
                random.Random(20261116).shuffle(self.state["queue"])
            self.save_state()
            return not self.stopped
        if not self.state["queue"]:
            self.stop("finished (no more list pages)")
            return False
        if limit and self.fetched_q >= limit:
            self.stop(f"--limit {limit} reached")
            return False
        item = self.state["queue"].pop(0)
        url = self.cfg["qurl"].format(item["qid"])
        html = self.get(url, "question")
        if html is not None:
            rec = self.cfg["parse_q"](html)
            if rec is None:
                self.save_failed(url, html)
                self.fail(f"question page not parsed: {url}")
            else:
                self.fail_streak = 0
                rec["title"] = deidentify(rec["title"])
                rec["description"] = deidentify(rec["description"])
                q = quality(rec["title"], rec["description"])
                out = {"site": self.key, "qid": item["qid"], "url": url,
                       "list_url": item["list_url"], "list_dept": item.get("list_dept"),
                       **rec, "quality": q, "crawled_at": time.strftime("%Y-%m-%d %H:%M:%S")}
                with open(self.qfile, "a", encoding="utf-8") as f:
                    f.write(json.dumps(out, ensure_ascii=False) + "\n")
                self.done.add(item["qid"])
                self.fetched_q += 1
                self.genuine_q += q["pool_candidate"]
                if self.fetched_q % 25 == 0:
                    print(f"[{self.key}] {self.fetched_q} questions, {self.genuine_q} pool candidates, "
                          f"{self.requests} requests", flush=True)
                if self.fetched_q >= 80 and self.genuine_q / self.fetched_q < 0.10:
                    self.stop(f"low yield: {self.genuine_q}/{self.fetched_q} pool candidates")
        self.save_state()
        return not self.stopped


def crawl(out_dir, sites, limit):
    os.makedirs(out_dir, exist_ok=True)
    log_path = os.path.join(out_dir, "_crawl_log.jsonl")

    def log(rec):
        rec["ts"] = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9",
                      "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"})
    active = [Site(k, SITES[k], out_dir, s, log) for k in sites]
    log({"event": "start", "sites": sites, "limit": limit, "ua": UA, "min_gap": MIN_GAP})
    while active:
        site = min(active, key=lambda x: x.next_ok)    # the site that may be hit soonest
        if not site.step(limit):
            active.remove(site)
    for site in (Site(k, SITES[k], out_dir, s, log) for k in sites):
        print(f"[{site.key}] saved questions: {len(site.done)}", flush=True)
    log({"event": "end"})


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("out_dir", nargs="?")
    ap.add_argument("--sites", default="120ask,xywy")
    ap.add_argument("--limit", type=int, default=0, help="max question pages per site (smoke test)")
    ap.add_argument("--parse", nargs=3, metavar=("SITE", "KIND", "FILE"))
    a = ap.parse_args()
    if a.parse:
        site, kind, path = a.parse
        raw = open(path, "rb").read()
        m = re.search(rb"<meta[^>]+charset=[\"']?([\w-]+)", raw[:5000], re.I)
        enc = m.group(1).decode().lower() if m else "utf-8"
        html = raw.decode("gb18030" if enc in ("gbk", "gb2312") else enc, "replace")
        fn = SITES[site]["parse_list" if kind == "list" else "parse_q"]
        res = fn(html)
        if kind == "list":
            res = batch_like(res)
        elif res:
            res["quality"] = quality(res["title"], res["description"])
        print(json.dumps(res, ensure_ascii=False, indent=1))
        return 0
    if not a.out_dir:
        ap.error("out_dir is required")
    crawl(a.out_dir, [x for x in a.sites.split(",") if x], a.limit)
    return 0


if __name__ == "__main__":
    sys.exit(main())
