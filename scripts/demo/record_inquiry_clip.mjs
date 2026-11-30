// Records the short inquiry clip (data-driven follow-ups) and its screenshots; derived from record_demo.mjs.
// Original header:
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
const BUILD = path.resolve(process.argv[2] || path.join(os.tmpdir(), "pm-inquiry-build"));
const LOCAL = "http://127.0.0.1:8765";
const PORT = 9341;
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

// ------------------------------------------------------------------ the clip: data-driven follow-ups
// Screenshots (PNG, no captions or cursor) go to SHOTS; the screencast pauses while one is taken.
const SHOTS = path.resolve(process.argv[3] || path.join(ROOT, "..", "project-page", "assets", "img"));
const startCast = () => cdp.send("Page.startScreencast", { format: "jpeg", quality: 88, maxWidth: 1920, maxHeight: 1080, everyNthFrame: 1 });
async function shot(name) {
  fs.mkdirSync(SHOTS, { recursive: true });
  await cdp.send("Page.stopScreencast").catch(() => {});
  await ev(`["__cap", "__step", "__dc"].forEach((id) => { const e = document.getElementById(id); if (e) e.style.visibility = "hidden"; })`);
  await sleep(150);
  const r = await cdp.send("Page.captureScreenshot", { format: "png" });
  fs.writeFileSync(path.join(SHOTS, name + ".png"), Buffer.from(r.data, "base64"));
  await ev(`["__cap", "__step", "__dc"].forEach((id) => { const e = document.getElementById(id); if (e) e.style.visibility = ""; })`);
  await startCast();
  await sleep(150);
}
const lastA1 = () => ev(`(() => { const b = [...document.querySelectorAll("#chat .bubble.a1")].pop(); return b ? b.textContent : ""; })()`);
const qid = () => ev(`(document.querySelector("#opts") || { dataset: {} }).dataset.qid || ""`);
// the fictional child: fever 2 days + night cough; a runny / blocked nose and sneezing too, nothing else
const YES = /流鼻涕|鼻子堵|打喷嚏/;

async function demo() {
  // log in and open the form before the "begin" marker (not part of the clip)
  await go(LOCAL + "/");
  await waitFor(`document.querySelector("#lf")`, 15000, "login form");
  await type("#lf input[name=username]", USER, 5);
  await type("#lf input[name=password]", PASS, 5);
  await click("#lf button");
  await waitFor(`document.querySelector(".hero")`, 15000, "home");
  await nav("consult");
  await waitFor(`document.querySelector("#intake")`, 15000, "symptom form");
  await ev(`__demo.card("让真实儿科问诊数据提升 AI 问诊能力", "PediaMind · 数据驱动的追问 → 初步诊断 → 及时就医建议",
    ["家长开头平均只说 1 个症状，医生要靠追问才能知道更多", "A1 每答一题，就从 2,472 段真实儿科问诊里找最相似的，决定下一问",
     "本地问诊模型只能在有依据的候选里挑，危险信号永远先问"], "课程项目：儿科基座大模型与多智能体协同诊疗")`);
  await sleep(800);
  mark("begin");
  await sleep(5600);
  await ev(`__demo.hideCard()`);
  await sleep(600);

  // 1. the parent's description
  mark("chapter", { label: "家长描述" });
  await step("1 / 3　家长描述");
  await caption("家长勾选症状，再用自己的话补充", "演示账号里的孩子是虚构的");
  await click("#intake label.chip", "发热", true);
  await type("input[name=temp_max]", "38.6", 110);
  await type("input[name=fever_days]", "2", 110);
  await click("#intake label.chip", "咳嗽", true);
  await scrollToEl("textarea[name=free_text]", "third", 900);
  await type("textarea[name=free_text]", "昨天开始发烧，晚上咳得比较多，精神还可以，吃饭比平时少一点", 60);
  await sleep(700);
  await shot("01_intake");
  await click("#intake button[type=submit]");
  await caption("本地病历模型先读一遍家长原话：已经说过的症状，后面不再重复问", "规则 + 本地模型一起读：811 段测试问诊里，重复提问从 169 次降到 91 次");
  mark("fast_start", { factor: 3 });
  await waitFor(`document.querySelector("#opts")`, 60000, "questions");
  mark("fast_end");
  await sleep(1500);

  // 2. questions: fixed danger screen first, then data-driven follow-ups re-decided after every answer
  mark("chapter", { label: "数据驱动的追问" });
  await step("2 / 3　A1 追问 + A2 复核");
  let rounds = 0, follow = 0;
  while (await ev(`!!document.querySelector("#opts button:not([disabled])")`) && rounds < 40) {
    const text = await lastA1();
    const isFollow = (await qid()).startsWith("q_imcs");
    const quiet = isFollow ? follow + 1 > 2 : rounds > 0;      // rounds without a caption are sped up
    if (quiet) mark("fast_start", { factor: 3 });
    await scrollToEl("#opts", "third", 500);
    let pick = null;
    if (isFollow) {
      follow++;
      if (follow === 1) {
        await caption("这道追问由知识库 + 本地问诊模型决定：候选来自 IMCS-21 里与孩子情况最相似的真实儿科问诊",
          "家长只看到问题本身；问诊模型只能在候选里挑，危险信号永远先问");
        await sleep(4200);
        await shot("02_followup");
      } else if (follow === 2) {
        await caption("每答一题，A1 都重新计算下一问：换成和新情况最相似的问诊里常谈到的症状", "问几个因孩子而异：诊断有把握、又没有值得问的就停，拿不准就多问");
        await sleep(3800);
      } else {
        await sleep(1700);
      }
      pick = YES.test(text) ? "有" : "没有";
    } else {
      if (rounds === 0) {
        await caption("A1 先问精神、进食、呼吸、尿量等危险信号（固定题库）", "A2 每答一题就按国家卫健委指南、WHO、NICE 重新复核");
        await sleep(3000);
      } else {
        await sleep(1300);
      }
    }
    const before = await ev(`(document.querySelector(".card-head .muted.small") || {}).textContent || ""`);
    if (pick) await click("#opts button", pick, true); else await click("#opts button");
    await waitFor(`!document.querySelector("#opts") || ((document.querySelector(".card-head .muted.small") || {}).textContent || "") !== ${J(before)}`, 60000, "next question");
    await sleep(400);
    if (quiet) mark("fast_end");
    rounds++;
  }

  // 3. summary -> preliminary diagnosis -> record drafts -> finally the seek-care advice
  await waitFor(`document.querySelector(".banner")`, 60000, "consult result");
  mark("chapter", { label: "诊断与就医建议" });
  await step("3 / 3　问诊小结 → 诊断 → 就医建议");
  await scrollTo(0, 600);
  await caption("问诊结束：先给出问诊小结，这次问出了哪些“有”和“没有”", "");
  await sleep(3200);
  await scrollToEl("#dx-card", "start", 1200);
  await caption("诊断：主要诊断、诊断依据、鉴别诊断、建议检查和病情评估，按医生的写法给出",
    "诊断模型用 2,472 段真实儿科问诊训练；本地儿科大模型独立读整段问诊做复核");
  await sleep(6200);
  await shot("03_diagnosis");
  await scrollToEl("#draft-card", "start", 1300);
  await click("#draft-card label.small");
  await caption("给医生看的病历草稿：记下追问结果，最后写上诊断；打开“依据”每句话都能追溯来源", "A2 复核：不写用药建议");
  await sleep(3600);
  await shot("04_draft");
  await ev(`(() => { const h = [...document.querySelectorAll("h2")].find((x) => x.textContent.includes("本地儿科模型")); if (h) window.scrollTo({top: h.getBoundingClientRect().top + scrollY - 80, behavior: "smooth"}); })()`);
  await sleep(1300);
  await caption("本地儿科模型（Qwen3-4B，IMCS-21 微调）另写一份草稿", "数据不出本机");
  await sleep(3400);
  await shot("05_local_model");
  await ev(`(() => { const b = [...document.querySelectorAll(".banner")].pop(); if (b) window.scrollTo({top: b.getBoundingClientRect().top + scrollY - 80, behavior: "smooth"}); })()`);
  await sleep(1300);
  await caption("最后：及时就医建议——门诊就诊、挂小儿呼吸科，每条判断都标明依据", "分诊以国家卫健委等指南的规则为准；出现危险信号时，这一条会放在最前面");
  await sleep(4600);
  await shot("06_care");

  await caption("", "");
  await step("");
  await ev(`__demo.card("用了 IMCS-21 之后", "测试集（811 段真实儿科问诊，从未参与训练）上的结果",
    ["A1 追问：问 5 个能问出的症状 47.7% → 59.2%", "同一个 Kimi 加上知识库：39.0% → 66.4%",
     "诊断：主要诊断与医生一致约 58%，医生的诊断在列出的诊断里约 89%", "病历症状识别 F1：Kimi 57.9 → 本地微调模型 68.7"],
    "详见项目主页与 docs/问诊能力评测.md")`);
  await sleep(7000);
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
    await startCast();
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
