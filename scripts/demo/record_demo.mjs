// Records the PediaMind demo video: drives a headless Chrome through the whole site over the
// DevTools protocol (Node's built-in WebSocket; nothing to install) and saves screencast frames.
// Then run make_video.py to turn the frames into an MP4.
//
//   node scripts/demo/record_demo.mjs [buildDir]
//   python scripts/demo/make_video.py [buildDir] [out.mp4]
//
// Needs: the site running on http://127.0.0.1:8765, DEMO_USERNAME / DEMO_PASSWORD in pediamind/.env
// (a fictional demo family), Chrome or Edge, and for the photo step the fictional record in
// tests/fixtures/records/. The public link shown in the first scene is read from
// ../tools/cloudflared/public_link.txt when it exists.
import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, "..", "..");                 // .../pediamind
const BUILD = path.resolve(process.argv[2] || path.join(os.tmpdir(), "pm-demo-build"));
const LOCAL = "http://127.0.0.1:8765";
const PORT = 9339;
const W = 1280, H = 720, DSF = 1.5;                            // 1920 x 1080 frames

const env = Object.fromEntries(fs.readFileSync(path.join(ROOT, ".env"), "utf8").split(/\r?\n/)
  .filter((l) => /^[A-Z_]+=/.test(l)).map((l) => [l.slice(0, l.indexOf("=")), l.slice(l.indexOf("=") + 1).trim()]));
const USER = env.DEMO_USERNAME, PASS = env.DEMO_PASSWORD;
if (!USER || !PASS) throw new Error("DEMO_USERNAME / DEMO_PASSWORD missing in .env");
const linkFile = path.resolve(ROOT, "..", "tools", "cloudflared", "public_link.txt");
const PUBLIC = fs.existsSync(linkFile) ? fs.readFileSync(linkFile, "utf8").trim() : "";
const PHOTO = path.join(ROOT, "tests", "fixtures", "records", "record_handwritten.jpg");
const CHROME = ["C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"].find((p) => fs.existsSync(p));

// ------------------------------------------------------------------ overlay injected into every page
const OVERLAY = String.raw`(() => {
  if (window.__demo) return;
  const css = '#__dc{position:fixed;left:640px;top:360px;width:28px;height:28px;z-index:2147483647;pointer-events:none;transform:translate(-4px,-3px)}'
   + '#__dr{position:fixed;width:46px;height:46px;margin:-23px 0 0 -23px;border-radius:50%;border:3px solid rgba(47,111,237,.95);z-index:2147483646;pointer-events:none;opacity:0}'
   + '#__dr.go{animation:__dra .5s ease-out}@keyframes __dra{0%{opacity:1;transform:scale(.35)}100%{opacity:0;transform:scale(1.5)}}'
   + '#__cap{position:fixed;left:50%;bottom:20px;transform:translateX(-50%);width:max-content;max-width:90%;z-index:2147483645;pointer-events:none;'
   + 'background:rgba(15,23,42,.88);color:#fff;font:600 21px/1.45 "Microsoft YaHei","PingFang SC",sans-serif;padding:10px 22px;border-radius:12px;'
   + 'box-shadow:0 8px 28px rgba(0,0,0,.28);text-align:center;transition:opacity .3s}'
   + '#__cap small{display:block;font-weight:400;font-size:15.5px;opacity:.88;margin-top:3px}#__cap.off{opacity:0}'
   + '#__step{position:fixed;right:14px;top:58px;z-index:2147483645;pointer-events:none;background:rgba(47,111,237,.94);color:#fff;'
   + 'font:600 14px/1 "Microsoft YaHei",sans-serif;padding:8px 13px;border-radius:999px;box-shadow:0 4px 14px rgba(47,111,237,.3)}#__step.off{display:none}'
   + '#__card{position:fixed;inset:0;z-index:2147483640;display:flex;align-items:center;justify-content:center;flex-direction:column;'
   + 'background:linear-gradient(135deg,#1d4ed8,#5b8cff);color:#fff;font-family:"Microsoft YaHei",sans-serif;text-align:center;transition:opacity .6s;padding:0 60px}'
   + '#__card h1{font-size:50px;margin:0 0 12px;letter-spacing:1px}#__card h2{font-size:24px;font-weight:400;margin:0 0 28px;opacity:.96}'
   + '#__card ul{list-style:none;padding:0;margin:0;font-size:20px;line-height:2;opacity:.96}#__card li:before{content:"✓  ";opacity:.8}'
   + '#__card .foot{position:absolute;bottom:28px;font-size:15px;opacity:.82}#__card.off{opacity:0;pointer-events:none}'
   + '@media (max-width:600px){#__cap{font-size:15px;max-width:94%;padding:8px 12px;bottom:12px}#__cap small{font-size:12px}#__step{top:96px;font-size:12px}}';
  const SVG = '<svg width="28" height="28" viewBox="0 0 28 28"><path d="M4 2 L4 22 L9.5 17 L13.5 26 L17 24.5 L13 15.5 L20.5 15.5 Z" fill="#fff" stroke="#111827" stroke-width="1.6" stroke-linejoin="round"/></svg>';
  let cur, ring, cap, step, card;
  const mount = () => {
    const st = document.createElement('style'); st.textContent = css; document.head.appendChild(st);
    cur = document.createElement('div'); cur.id = '__dc'; cur.innerHTML = SVG;
    ring = document.createElement('div'); ring.id = '__dr';
    cap = document.createElement('div'); cap.id = '__cap'; cap.className = 'off';
    step = document.createElement('div'); step.id = '__step'; step.className = 'off';
    card = document.createElement('div'); card.id = '__card'; card.className = 'off';
    document.body.append(card, step, cap, ring, cur);
    if (window.__demoPos) { cur.style.left = window.__demoPos[0] + 'px'; cur.style.top = window.__demoPos[1] + 'px'; }
  };
  if (document.body) mount(); else document.addEventListener('DOMContentLoaded', mount);
  document.addEventListener('mousemove', (e) => { window.__demoPos = [e.clientX, e.clientY];
    if (cur) { cur.style.left = e.clientX + 'px'; cur.style.top = e.clientY + 'px'; } }, true);
  document.addEventListener('mousedown', (e) => { if (!ring) return; ring.style.left = e.clientX + 'px'; ring.style.top = e.clientY + 'px';
    ring.classList.remove('go'); void ring.offsetWidth; ring.classList.add('go'); }, true);
  const esc = (s) => String(s || '').replace(/[&<>]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]));
  window.__demo = {
    caption(t, sub) { cap.innerHTML = esc(t) + (sub ? '<small>' + esc(sub) + '</small>' : ''); cap.className = t ? '' : 'off'; },
    step(t) { step.textContent = t || ''; step.className = t ? '' : 'off'; },
    card(h1, h2, items, foot) { card.innerHTML = '<h1>' + esc(h1) + '</h1><h2>' + esc(h2) + '</h2><ul>' + (items || []).map((x) => '<li>' + esc(x) + '</li>').join('') + '</ul>' + (foot ? '<div class="foot">' + esc(foot) + '</div>' : ''); card.className = ''; cur.style.display = 'none'; },
    hideCard() { card.className = 'off'; cur.style.display = ''; },
    visible(e) { const r = e.getBoundingClientRect(), s = getComputedStyle(e); return (r.width > 0 || r.height > 0) && s.visibility !== 'hidden' && s.display !== 'none'; },
    find(sel, text, exact) {
      return [...document.querySelectorAll(sel)].find((e) => this.visible(e) && (!text || (exact
        ? (e.innerText || e.textContent || '').trim() === text : (e.innerText || e.textContent || '').includes(text)))) || null;
    },
    async target(sel, text, exact) {
      const e = this.find(sel, text, exact); if (!e) return null;
      let r = e.getBoundingClientRect();
      if (!e.closest('.topbar, #modal') && (r.top < 70 || r.bottom > innerHeight - 120)) { e.scrollIntoView({ behavior: 'smooth', block: 'center' }); await new Promise((ok) => setTimeout(ok, 750)); r = e.getBoundingClientRect(); }
      return { x: r.left + Math.min(r.width / 2, 160), y: r.top + r.height / 2 };
    },
  };
})();`;

// ------------------------------------------------------------------ tiny DevTools-protocol client
class CDP {
  constructor(url) { this.url = url; this.id = 0; this.pending = new Map(); this.handlers = {}; }
  open() {
    return new Promise((ok, bad) => {
      this.ws = new WebSocket(this.url);
      this.ws.onopen = () => ok();
      this.ws.onerror = (e) => bad(new Error("websocket error " + (e.message || "")));
      this.ws.onmessage = (ev) => {
        const m = JSON.parse(ev.data);
        if (m.id && this.pending.has(m.id)) {
          const p = this.pending.get(m.id); this.pending.delete(m.id);
          m.error ? p.bad(new Error(m.error.message)) : p.ok(m.result);
        } else if (m.method) (this.handlers[m.method] || []).forEach((h) => h(m.params));
      };
    });
  }
  send(method, params = {}) { const id = ++this.id; this.ws.send(JSON.stringify({ id, method, params })); return new Promise((ok, bad) => this.pending.set(id, { ok, bad })); }
  on(method, h) { (this.handlers[method] ||= []).push(h); }
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let cdp, pos = [W / 2, H / 2];
const frames = [], markers = [], problems = [];
const t = () => Date.now() / 1000;

async function ev(expr) {
  const r = await cdp.send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) throw new Error("page error: " + (r.exceptionDetails.exception?.description || r.exceptionDetails.text));
  return r.result.value;
}
const J = JSON.stringify;
async function caption(text, sub = "") { await ev(`window.__demo && __demo.caption(${J(text)}, ${J(sub)})`); }
async function step(text) { await ev(`window.__demo && __demo.step(${J(text)})`); }
async function waitFor(expr, timeout = 20000, what = expr) {
  const end = Date.now() + timeout;
  while (Date.now() < end) { if (await ev(`!!(${expr})`).catch(() => false)) return; await sleep(150); }
  throw new Error("timed out waiting for " + what);
}
async function moveTo(x, y, ms = 520) {
  const [x0, y0] = pos, n = Math.max(8, Math.round(ms / 22));
  for (let i = 1; i <= n; i++) {
    const k = i / n, e = k < 0.5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2;      // ease in-out
    await cdp.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: x0 + (x - x0) * e, y: y0 + (y - y0) * e });
    await sleep(ms / n);
  }
  pos = [x, y];
}
async function click(sel, text = "", exact = false, pause = 350) {
  const p = await ev(`__demo.target(${J(sel)}, ${J(text)}, ${exact})`);
  if (!p) throw new Error(`not found: ${sel} ${text}`);
  await moveTo(p.x, p.y);
  await sleep(pause);
  for (const type of ["mousePressed", "mouseReleased"]) {
    await cdp.send("Input.dispatchMouseEvent", { type, x: p.x, y: p.y, button: "left", clickCount: 1 });
    await sleep(70);
  }
}
async function type(sel, text, delay = 85) {
  await click(sel, "", false, 200);
  for (const ch of text) { await cdp.send("Input.insertText", { text: ch }); await sleep(delay + Math.random() * 40); }
}
async function scrollTo(y, wait = 1100) { await ev(`window.scrollTo({top: ${y}, behavior: "smooth"})`); await sleep(wait); }
async function scrollToEl(sel, block = "start", wait = 1100) {
  await ev(`(() => { const e = document.querySelector(${J(sel)}); if (e) { const y = e.getBoundingClientRect().top + scrollY - (${J(block)} === "start" ? 70 : innerHeight / 3); window.scrollTo({top: y, behavior: "smooth"}); } })()`);
  await sleep(wait);
}
async function go(url) {
  const loaded = new Promise((r) => cdp.on("Page.loadEventFired", r));
  const res = await cdp.send("Page.navigate", { url });
  if (res.errorText) throw new Error(`cannot open ${url}: ${res.errorText}`);
  if (res.loaderId) await Promise.race([loaded, sleep(20000)]);          // no loaderId = same-page hash change
  await sleep(600);
  await cdp.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: pos[0], y: pos[1] });
}
async function nav(route) { await click(`#nav a[data-route="${route}"]`); await sleep(900); }
const mark = (name, extra = {}) => markers.push({ name, t: t(), ...extra });

// ------------------------------------------------------------------ the demo
async function demo() {
  const N = 14;
  const S = (i, name) => { mark("chapter", { label: name }); return step(`${i} / ${N}　${name}`); };

  // 0. title card over the public login page (falls back to the local address if the link is down)
  let online = !!PUBLIC;
  try { await go(PUBLIC || LOCAL); await waitFor(`document.querySelector(".auth-card")`, 30000, "login page"); }
  catch (e) { online = false; console.log("public link not reachable, using the local address:", e.message); await go(LOCAL); }
  await waitFor(`document.querySelector(".auth-card")`, 30000, "login page");
  await ev(`__demo.card("PediaMind 儿童健康助手", "儿科预问诊与家庭健康 · 多智能体系统功能演示",
    ["每日状况：小变化先排查危险信号", "预问诊：A1 问诊 + A2 复核，规则优先分诊", "就医导航与两步挂号 · 病历识别与复查提醒",
     "每周膳食 · 家族健康图谱 · 保险提示 · 多账号网站"], "课程项目：儿科基座大模型与多智能体协同诊疗　·　录屏备用版")`);
  await sleep(800);
  mark("begin");
  await sleep(5200);
  await ev(`__demo.hideCard()`);
  await sleep(700);

  // 1. online
  await S(1, "网站上线");
  await caption("网站已经上线：用浏览器打开公网链接，登录就能使用",
    (online ? PUBLIC.replace("https://", "") + "　·　" : "") + "每个家庭一个账号，数据互相隔离");
  await moveTo(640, 300, 700);
  await sleep(4200);

  // 2. log in (local address of the same site)
  await go(LOCAL + "/");
  await waitFor(`document.querySelector("#lf")`, 15000, "login form");
  await S(2, "登录");
  await caption("家长用自己的账号登录", "这里用的是演示账号：家里的孩子和病史都是虚构的");
  await type("#lf input[name=username]", USER, 120);
  await type("#lf input[name=password]", PASS, 45);
  await sleep(400);
  await click("#lf button");
  await waitFor(`document.querySelector(".hero")`, 15000, "home");
  await sleep(600);

  // 3. home
  await S(3, "首页");
  await caption("首页：一屏看到孩子今天的情况", "每日状况 · 问诊入口 · 今日膳食 · 复查提醒 · 家族健康 · 保险提示");
  await sleep(2600);
  await scrollTo(520, 2200);
  await scrollTo(1000, 2400);
  await scrollTo(0, 1400);

  // 4. daily journal: a small change, then a danger sign
  await S(4, "每日状况");
  await caption("孩子有点小变化？先在首页记一笔", "系统先排查危险信号，再判断是不是常见情况");
  await click("#jtags .chip", "打喷嚏", true);
  await type("#jform textarea[name=text]", "今天打了几个喷嚏，流了点清鼻涕，精神很好，吃饭正常");
  await sleep(400);
  await click("#jform button");
  await waitFor(`document.querySelector("#jres .banner")`, 15000, "journal result");
  await sleep(500);
  await scrollToEl("#jres", "third");
  await caption("常见的小变化：讲清楚为什么、在家怎么做、出现什么情况要去医院", "避免家长为一点小事过度紧张，也不漏掉真正的危险");
  await sleep(5200);
  await scrollTo(0, 1000);
  await caption("再记一条：这次是危险信号", "");
  await type("#jform textarea[name=text]", "刚才抽了一下，两眼往上翻，叫他反应有点慢");
  await click("#jform button");
  await waitFor(`document.querySelector("#jres .banner.red")`, 15000, "danger result");
  await scrollToEl("#jres", "third");
  await caption("家长用口语说的危险信号也能识别", "“抽了一下、两眼往上翻” → 立即就医，不显示任何安抚内容");
  await sleep(4800);

  // 5. consult: symptom form -> A1 questions with A2 review
  await S(5, "预问诊");
  await nav("consult");
  await waitFor(`document.querySelector("#intake")`, 15000, "symptom form");
  await caption("孩子不舒服时做预问诊：先按身体部位勾选症状", "红框是危险信号，勾选后会立即提示就医；也可以用自己的话补充");
  await sleep(1500);
  await click("#intake label.chip", "发热", true);
  await sleep(500);
  await type("input[name=temp_max]", "38.6", 140);
  await type("input[name=fever_days]", "2", 140);
  await click("#intake label.chip", "咳嗽", true);
  await sleep(300);
  await scrollToEl("textarea[name=free_text]", "third", 900);
  await type("textarea[name=free_text]", "昨天开始发烧，晚上咳得比较多，精神还可以，吃饭比平时少一点", 75);
  await sleep(500);
  await click("#intake button[type=submit]");
  await caption("大模型从家长的原话里补充症状（真实调用，通常 5–20 秒，视频里已加速）", "分诊以规则为准：大模型只能补充，不能降低级别");
  mark("fast_start", { factor: 3 });
  await waitFor(`document.querySelector(".steps .on") && !document.querySelector(".steps .on").textContent.includes("①")`, 60000, "questions");
  mark("fast_end");
  await scrollTo(0, 600);
  let rounds = 0;
  while (await ev(`!!document.querySelector("#opts button:not([disabled])")`) && rounds < 40) {
    if (rounds === 0) await caption("问诊助手 A1 追问关键问题；复核助手 A2 每答一题就重新检查危险信号", "问几个因孩子而异，每题都有快捷选项，也可以直接打字回答");
    const before = await ev(`(document.querySelector(".card-head .muted.small") || {}).textContent || ""`);
    await sleep(rounds === 0 ? 2600 : 1300);
    await click("#opts button");
    await waitFor(`!document.querySelector("#opts") || ((document.querySelector(".card-head .muted.small") || {}).textContent || "") !== ${J(before)}`, 30000, "next question");
    await sleep(500);
    rounds++;
  }

  // 6. result + record draft
  await waitFor(`document.querySelector(".banner")`, 30000, "consult result");
  await S(6, "就医建议");
  await scrollTo(0, 500);
  await caption("就医建议：该不该去医院、多快去、挂什么科", "每条判断都标明依据（国家卫健委指南、WHO、NICE）");
  await sleep(4200);
  await scrollTo(420, 2400);
  await scrollToEl("#draft-card", "start", 1300);
  await click("#draft-card label.small");
  await caption("自动生成给医生看的病历草稿：打开“依据”，每句话都能追溯到家长原话", "家族史、过敏史自动带入；A2 复核：不写诊断，不写用药建议");
  await sleep(3600);
  await ev(`window.scrollBy({top: 380, behavior: "smooth"})`);
  await sleep(3200);

  // 7. hospitals + two-step booking
  await S(7, "找医院与挂号");
  await click("#demo-loc");
  await waitFor(`document.querySelector("#hosp li")`, 15000, "hospital list");
  await scrollToEl("#hosp", "third", 900);
  await caption("按位置列出附近医院，有对应科室的排在前面", "这里是演示数据；接入高德地图后显示真实医院和距离");
  await sleep(3600);
  await click("#hosp button[data-h]");
  await waitFor(`document.querySelector("#modal-body button[data-s]")`, 15000, "slots");
  await caption("挂号分两步：系统准备草稿，家长核对确认后才提交", "不保存身份证号，不代付款；演示模式不会真的挂号");
  await sleep(2400);
  await click("#modal-body button[data-s]");
  await waitFor(`document.querySelector("#ok")`, 15000, "confirm dialog");
  await sleep(2600);
  await click("#ok");
  await waitFor(`(document.querySelector("#modal-body") || {}).textContent.includes("挂号单号")`, 15000, "ticket");
  await sleep(2800);
  await click("#modal-x");
  await sleep(600);

  // 8. emergency: stop at once
  await S(8, "危险信号");
  await nav("consult");
  await waitFor(`document.querySelector("#intake")`, 15000, "symptom form");
  await caption("再看一个危险的例子：家长只用自己的话描述", "");
  await scrollToEl("textarea[name=free_text]", "third", 900);
  await type("textarea[name=free_text]", "孩子咳起来像小狗叫，晚上吸气的时候喉咙有呼呼的声音，有点喘", 70);
  await click("#intake button[type=submit]");
  mark("fast_start", { factor: 2 });
  await waitFor(`document.querySelector(".banner.red")`, 60000, "emergency result");
  mark("fast_end");
  await scrollTo(0, 500);
  await caption("发现危险信号，立即停止追问", "“像小狗叫、吸气时喉咙有声音” = 喉鸣 → 立即就医（儿科急诊）");
  await sleep(4200);
  await click("#demo-loc");
  await waitFor(`document.querySelector("#hosp li")`, 15000, "ER list");
  await scrollToEl("#hosp", "third", 900);
  await caption("只列出有 24 小时儿科急诊的医院", "危急情况请直接拨打 120");
  await sleep(4200);

  // 9. records: photo -> vision model -> check -> save -> reminders
  await S(9, "病历识别");
  await nav("records");
  await waitFor(`document.querySelector("#ocr")`, 15000, "records page");
  await caption("拍下病历本：视觉大模型照抄医生的手写字", "照片是虚构病历；看不清的字会标 [?]，不会自己猜");
  const { result: { objectId } } = await cdp.send("Runtime.evaluate", { expression: `document.querySelector('#ocr input[type=file]')` });
  await cdp.send("DOM.setFileInputFiles", { files: [PHOTO], objectId });
  await waitFor(`document.querySelector("#ocr-prev img") && document.querySelector("#ocr-prev img").complete`, 10000, "photo preview");
  await sleep(2600);
  await click("#ocr .row button", "识别", true);
  await caption("识别中：真实视觉大模型需要 30–40 秒（视频里已加速）", "");
  mark("fast_start", { factor: 8 });
  await waitFor(`document.querySelector("#rec")`, 180000, "OCR result");
  mark("fast_end");
  await sleep(400);
  await scrollToEl("#ocr-out", "start", 1000);
  await caption("识别结果逐项列出，家长对照照片核对、可以直接修改", "诊断、医嘱都照抄医生原话");
  await sleep(4600);
  await scrollToEl("#fu", "third", 1200);
  await caption("系统从医嘱里读出“5 天后复诊”，自动算好日期", "保存后生成提醒，可导入手机日历，也可以邮件提醒");
  await sleep(3800);
  await click("#save");
  await waitFor(`!document.querySelector("#rec")`, 15000, "saved");
  await scrollTo(0, 900);
  await caption("已保存：复诊提醒出现在待办里", "就诊记录按时间保存，下次看病可以直接给医生看");
  await sleep(4200);

  // 10. diet
  await S(10, "每周膳食");
  await nav("diet");
  await waitFor(`document.querySelector("table.week")`, 15000, "diet table");
  await caption("按年龄段生成一周膳食（三餐两点），自动避开过敏原：鸡蛋", "依据《中国居民膳食指南（2022）》；每周日自动发到家长邮箱");
  await sleep(4400);
  await click("#regen");
  await sleep(1400);
  await caption("点“换一换”重新搭配，菜品不重复", "");
  await sleep(2200);
  await scrollTo(560, 1800);
  await caption("同时给出每天的喂养要点和采购清单", "");
  await sleep(3200);

  // 11. family graph
  await S(11, "家族健康");
  await nav("family");
  await waitFor(`document.querySelector(".tree-wrap svg")`, 15000, "family tree");
  await caption("家族健康图谱：记住全家人的病史", "问诊时，需要告诉医生的家族史会自动写进病历草稿");
  await sleep(2600);
  await click(".node", "外公");
  await waitFor(`(document.querySelector("#detail h2") || {}).textContent.includes("外公")`, 10000, "member detail");
  await sleep(1800);                                     // let viewers see the selected node in the tree
  await scrollToEl("#detail", "third", 1000);
  await caption("例如外公有 G6PD 缺乏症（蚕豆病）", "系统提醒：孩子就诊时要告诉医生");
  await sleep(4400);

  // 12. insurance
  await S(12, "保险提示");
  await nav("insurance");
  await sleep(800);
  await caption("保险提示：讲清少儿医保、大病保险、惠民保等分别是什么", "并按家庭情况列出要问清楚的问题；不推荐任何保险产品");
  await sleep(3200);
  await scrollTo(600, 2600);
  await scrollTo(0, 900);

  // 13. privacy & security
  await S(13, "隐私与安全");
  await nav("settings");
  await waitFor(`[...document.querySelectorAll("h2")].some((h) => h.textContent.includes("插件与数据去向"))`, 15000, "settings");
  await caption("账号设置：修改密码、清空数据、注销账号（数据立即删除）", "");
  await sleep(3000);
  await caption("每个插件写明会用到哪些数据、会连接到哪里", "挂号、发邮件、保存病历等敏感操作全部记录在案");
  await ev(`(() => { const h = [...document.querySelectorAll("h2")].find((x) => x.textContent.includes("插件与数据去向")); window.scrollTo({top: h.getBoundingClientRect().top + scrollY - 80, behavior: "smooth"}); })()`);
  await sleep(1200);
  await sleep(4800);

  // 14. phone
  await caption("", "");
  await cdp.send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
  mark("phone_start", { side: "手机上同样可以使用" });
  await go(LOCAL + "/#/");
  await waitFor(`document.querySelector(".hero")`, 15000, "phone home");
  pos = [200, 420];
  mark("chapter", { label: "手机端" });
  await step(`14 / ${N}　手机端`);
  await caption("手机浏览器打开同一个网址就能用", "菜单在顶部，可以左右滑动");
  await sleep(2600);
  await ev(`document.querySelector("#nav").scrollTo({left: 400, behavior: "smooth"})`);
  await sleep(1600);
  await ev(`document.querySelector("#nav").scrollTo({left: 0, behavior: "smooth"})`);
  await sleep(900);
  await scrollTo(700, 2400);
  await scrollTo(1500, 2400);
  mark("phone_end");
  await cdp.send("Emulation.setDeviceMetricsOverride", { width: W, height: H, deviceScaleFactor: DSF, mobile: false });
  await go(LOCAL + "/#/");
  await waitFor(`document.querySelector(".hero")`, 15000, "home again");

  // end card
  await caption("", "");
  await step("");
  await ev(`__demo.card("PediaMind 儿童健康助手", "就医前的信息整理与分诊提示 · 不做诊断 · 紧急情况请拨打 120",
    ["规则优先分诊：大模型只能补充，不能降低级别", "A1 问诊 + A2 复核双智能体，每条结论都有依据",
     "已接入 Kimi 大模型与视觉模型、163 邮件", "多账号网站：登录即用，每个家庭的数据单独保存"], "谢谢观看")`);
  await sleep(6500);
  mark("end");
}

// ------------------------------------------------------------------ main
async function resetDemoFamily() {
  // clean, reproducible start (and a clean account for live demos afterwards): fictional demo family only
  const r = await fetch(LOCAL + "/api/auth/login", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username: USER, password: PASS }) });
  if (!r.ok) throw new Error(`demo account login failed (${r.status})`);
  const h = { "Content-Type": "application/json", Cookie: r.headers.get("set-cookie").split(";")[0] };
  const z = await fetch(LOCAL + "/api/reset", { method: "POST", headers: h, body: JSON.stringify({ seed_demo: true }) });
  if (!z.ok) throw new Error(`reset failed (${z.status})`);
  await fetch(LOCAL + "/api/auth/logout", { method: "POST", headers: h });
}

async function main() {
  if (!CHROME) throw new Error("Chrome / Edge not found");
  await resetDemoFamily();
  fs.rmSync(BUILD, { recursive: true, force: true });
  fs.mkdirSync(path.join(BUILD, "frames"), { recursive: true });
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), "pm-demo-chrome-"));
  // --force-device-scale-factor makes the screencast deliver real 1920x1080 frames (without it Chrome
  // sends 1280x720 even with an emulated scale factor); the page layout stays 1280x720 CSS pixels
  const chrome = spawn(CHROME, [`--remote-debugging-port=${PORT}`, `--user-data-dir=${profile}`, "--headless=new",
    `--force-device-scale-factor=${DSF}`,
    "--no-first-run", "--no-default-browser-check", "--hide-scrollbars", "--mute-audio", "--lang=zh-CN",
    `--window-size=${W},${H}`, "about:blank"], { stdio: "ignore" });
  try {
    let pages = [];
    for (let i = 0; i < 60 && !pages.length; i++) {
      await sleep(250);
      pages = await fetch(`http://127.0.0.1:${PORT}/json/list`).then((r) => r.json()).then((l) => l.filter((x) => x.type === "page")).catch(() => []);
    }
    if (!pages.length) throw new Error("Chrome did not start");
    cdp = new CDP(pages[0].webSocketDebuggerUrl);
    await cdp.open();
    for (const d of ["Page", "Runtime", "DOM", "Log"]) await cdp.send(`${d}.enable`);
    cdp.on("Runtime.exceptionThrown", (p) => problems.push({ t: t(), kind: "exception", text: p.exceptionDetails.exception?.description || p.exceptionDetails.text }));
    cdp.on("Runtime.consoleAPICalled", (p) => { if (p.type === "error") problems.push({ t: t(), kind: "console", text: p.args.map((a) => a.value ?? a.description).join(" ") }); });
    cdp.on("Log.entryAdded", (p) => { if (p.entry.level === "error") problems.push({ t: t(), kind: "log", text: p.entry.text + " " + (p.entry.url || "") }); });
    cdp.on("Page.javascriptDialogOpening", () => cdp.send("Page.handleJavaScriptDialog", { accept: true }));
    await cdp.send("Emulation.setDeviceMetricsOverride", { width: W, height: H, deviceScaleFactor: DSF, mobile: false });
    await cdp.send("Page.addScriptToEvaluateOnNewDocument", { source: OVERLAY });
    let n = 0;
    cdp.on("Page.screencastFrame", (p) => {
      const f = `${String(++n).padStart(6, "0")}.jpg`;
      fs.writeFileSync(path.join(BUILD, "frames", f), Buffer.from(p.data, "base64"));
      frames.push({ f, t: t() });
      cdp.send("Page.screencastFrameAck", { sessionId: p.sessionId }).catch(() => {});
    });
    await cdp.send("Page.startScreencast", { format: "jpeg", quality: 88, maxWidth: 1920, maxHeight: 1080, everyNthFrame: 1 });
    const t0 = Date.now();
    try {
      await demo();
    } finally {
      await cdp.send("Page.stopScreencast").catch(() => {});
      await sleep(300);
      fs.writeFileSync(path.join(BUILD, "frames.json"), JSON.stringify(frames));
      fs.writeFileSync(path.join(BUILD, "markers.json"), JSON.stringify(markers));
      fs.writeFileSync(path.join(BUILD, "problems.json"), JSON.stringify(problems, null, 1));
      console.log(`recorded ${frames.length} frames in ${((Date.now() - t0) / 1000).toFixed(0)} s; ${problems.length} page problem(s) -> ${BUILD}`);
    }
  } finally {
    chrome.kill();
    await sleep(800);
    fs.rmSync(profile, { recursive: true, force: true });
    await resetDemoFamily().catch((e) => console.log("could not reset the demo family:", e.message));
  }
}

main().catch((e) => { console.error("FAILED:", e.message); process.exit(1); });
