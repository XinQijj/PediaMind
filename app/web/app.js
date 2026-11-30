/* PediaMind dashboard — plain JS, no build step. All text from users, OCR or models is escaped. */
const S = { account: null, members: [], memberId: null, schema: null, consult: null, result: null, hospitals: null };
const $ = (sel, root = document) => root.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const LV = { 1: "red", 2: "orange", 3: "yellow", 4: "green" };
const browserISO = (d = new Date()) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const localISO = () => S.today || browserISO();       // the site's date (server clock), not this device's

async function api(path, opts = {}) {
  const o = { headers: {}, ...opts };
  if (o.body && !(o.body instanceof FormData)) { o.headers["Content-Type"] = "application/json"; o.body = JSON.stringify(o.body); }
  const r = await fetch(path, o);
  const isJson = (r.headers.get("content-type") || "").includes("json");
  const data = isJson ? await r.json() : await r.text();
  if (r.status === 401 && data && data.login_required) { showLogin(); throw new Error("请先登录"); }
  if (!r.ok) throw new Error((data && (data.error || data.detail)) || r.statusText);
  return data;
}
function toast(msg) { const t = $("#toast"); t.textContent = msg; t.classList.remove("hidden"); clearTimeout(t._h); t._h = setTimeout(() => t.classList.add("hidden"), 2600); }
function modal(html) { $("#modal-body").innerHTML = html; $("#modal").classList.remove("hidden"); }
function closeModal() { $("#modal").classList.add("hidden"); }
$("#modal-x").onclick = closeModal;
$("#modal").onclick = (e) => { if (e.target.id === "modal") closeModal(); };
const view = () => $("#view");
const member = () => S.members.find((m) => m.id === S.memberId) || {};
const fail = (e) => { view().innerHTML = `<div class="card"><h2>出错了</h2><p class="muted">${esc(e.message)}</p></div>`; };

/* ---------------------------------------------------------------- boot + routing */
const memberKey = () => `pm_member_${S.account ? S.account.id : 0}`;
async function init() {
  api("/api/health").then((h) => { S.today = h.today; }).catch(() => {});
  const me = await api("/api/auth/me");
  if (!me.account) return showLogin();
  S.account = me.account;
  document.body.classList.remove("logged-out");
  $("#account").innerHTML = `<span class="small">${esc(S.account.username)}${S.account.is_admin ? `<span class="tag">管理员</span>` : ""}</span><a href="#" id="logout" class="small">退出</a>`;
  $("#logout").onclick = async (e) => { e.preventDefault(); await api("/api/auth/logout", { method: "POST" }); location.hash = "#/"; showLogin(); };
  const d = await api("/api/members");
  S.members = d.members;
  const kids = S.members.filter((m) => m.is_child);
  S.memberId = Number(localStorage.getItem(memberKey())) || (kids[0] || S.members[0] || {}).id;
  if (!S.members.some((m) => m.id === S.memberId)) S.memberId = (kids[0] || S.members[0] || {}).id;
  const sel = $("#member");
  sel.innerHTML = kids.map((m) => `<option value="${m.id}">${esc(m.name)}（${esc(m.age_label)}）</option>`).join("") ||
    `<option value="">（请先在“家族健康”里添加孩子）</option>`;
  sel.value = S.memberId || "";
  sel.onchange = () => { S.memberId = Number(sel.value); localStorage.setItem(memberKey(), S.memberId); route(); };
  const p = await api("/api/providers");
  const mock = p.providers.filter((x) => x.is_mock).length;
  $("#mode").innerHTML = mock ? `<span class="badge gray">演示模式：${mock} 个插件使用演示数据</span>` : `<span class="badge green">已连接真实服务</span>`;
  route();
}
window.addEventListener("hashchange", route);
// a link to the page you are already on (e.g. "重新问诊" or the 问诊 menu on a consult result) fires no
// hashchange, so render that page again ourselves
document.addEventListener("click", (e) => {
  const a = e.target.closest && e.target.closest('a[href^="#/"]');
  if (a && a.getAttribute("href") === location.hash) { e.preventDefault(); route(); }
});
function route() {
  if (!S.account) return;
  const r = location.hash.replace(/^#\/?/, "").split("?")[0];
  document.querySelectorAll("#nav a").forEach((a) => a.classList.toggle("active", a.dataset.route === r));
  if (!S.memberId && ["journal", "diet", "records", "insurance"].includes(r)) { view().innerHTML = noChild(); window.scrollTo(0, 0); return; }
  const fn = { "": home, consult: consultPage, journal: journalPage, diet: dietPage, records: recordsPage, family: familyPage, insurance: insurancePage, settings: settingsPage }[r] || home;
  fn().catch(fail);
  window.scrollTo(0, 0);
}

/* ---------------------------------------------------------------- log in / sign up */
async function showLogin(tab) {
  S.account = null;
  document.body.classList.add("logged-out");
  $("#account").innerHTML = "";
  const c = await api("/api/auth/config");
  const su = c.signup;
  tab = tab || (su.has_accounts || su.mode === "closed" ? "login" : "register");
  view().innerHTML = `<div class="auth-wrap"><div class="card auth-card stack">
    <div><h1>PediaMind 儿童健康助手</h1>
    <p class="muted small">孩子不舒服时先做个预问诊：判断该观察还是该就医、挂什么号；还能记录每日变化、病历复查和每周膳食。每个家庭的数据单独保存，别人看不到。</p></div>
    <div class="tabs"><button class="tab ${tab === "login" ? "on" : ""}" data-t="login">登录</button>${su.mode !== "closed" ? `<button class="tab ${tab === "register" ? "on" : ""}" data-t="register">注册</button>` : ""}</div>
    ${tab === "login" ? `<form id="lf" class="stack">
      <input name="username" placeholder="用户名" autocomplete="username" required>
      <input name="password" type="password" placeholder="密码" autocomplete="current-password" required>
      <button class="btn">登录</button></form>
      ${su.mode === "closed" ? `<p class="small muted">本站暂不开放注册，请联系管理员开通账号。</p>` : ""}`
    : `<form id="rf" class="stack">
      <input name="username" placeholder="用户名（2–32 个字符，可以用中文）" autocomplete="username" required>
      <input name="password" type="password" placeholder="密码（至少 8 位）" autocomplete="new-password" minlength="8" required>
      <input name="password2" type="password" placeholder="再输一次密码" autocomplete="new-password" minlength="8" required>
      ${su.mode === "invite" ? `<input name="invite_code" placeholder="邀请码（向网站管理员要）" autocomplete="off" required>` : ""}
      ${su.legacy_data ? `<p class="notice">这是本站第一个账号：它会成为管理员，并接管这台电脑上已有的数据。</p>`
        : `<label class="check"><input type="checkbox" name="demo" checked> 先放一个虚构的演示家庭，方便体验（之后可在“设置”里清空）</label>`}
      <details class="small"><summary>隐私说明</summary><p>${esc(c.privacy)}</p></details>
      <label class="check"><input type="checkbox" name="consent" required> 我是孩子的父母或监护人，已阅读并同意隐私说明</label>
      <button class="btn">注册并登录</button></form>`}
    </div></div>`;
  view().querySelectorAll(".tab").forEach((b) => b.onclick = () => showLogin(b.dataset.t));
  const lf = $("#lf"), rf = $("#rf");
  if (lf) lf.onsubmit = async (e) => {
    e.preventDefault(); const f = e.target;
    try { await api("/api/auth/login", { method: "POST", body: { username: f.username.value, password: f.password.value } }); await init(); }
    catch (er) { toast(er.message); }
  };
  if (rf) rf.onsubmit = async (e) => {
    e.preventDefault(); const f = e.target;
    if (f.password.value !== f.password2.value) return toast("两次输入的密码不一样");
    try {
      const r = await api("/api/auth/register", { method: "POST", body: { username: f.username.value, password: f.password.value,
        invite_code: f.invite_code ? f.invite_code.value : "", demo: f.demo ? f.demo.checked : false, consent: f.consent.checked } });
      toast(r.adopted_local_data ? "注册成功，已接管本机原有数据" : "注册成功");
      location.hash = "#/"; await init();
    } catch (er) { toast(er.message); }
  };
}

/* ---------------------------------------------------------------- home (sandbox) */
const noChild = () => `<div class="card stack"><h2>先添加孩子</h2>
  <p>这个账号里还没有孩子的档案。到 <a href="#/family">家族健康</a> 点“添加孩子”，填个昵称和出生日期就行；之后可以再加爸爸妈妈和祖辈，以及他们的过敏、慢性病。</p>
  <p class="small muted">不必填真实姓名。孩子不舒服又来不及建档时，也可以直接 <a href="#/consult">问诊</a>，系统会先问年龄。</p>
  <div><a class="btn" href="#/family">去添加孩子</a></div></div>`;
async function home() {
  if (!S.memberId) { view().innerHTML = noChild(); return; }
  const d = await api(`/api/dashboard?member_id=${S.memberId}`);
  const m = d.member;
  const lc = d.latest_consult;
  const today = d.today_diet && d.today_diet.day;
  view().innerHTML = `
  <div class="hero">
    <div><h1>${esc(m.name)}，${esc(m.age_label)}</h1><p>孩子不舒服时先做个预问诊：判断该观察还是该就医、挂什么号、去哪家医院。</p></div>
    <a class="btn" href="#/consult">开始问诊 →</a>
  </div>
  <div class="card" id="jbox" style="margin-bottom:16px"></div>
  <div class="grid">
    <div class="card click" onclick="location.hash='#/consult'">
      <div class="card-head"><h2><span class="icon">🩺</span>问诊与分诊</h2>${lc ? `<span class="badge ${LV[lc.level]}">${esc(lc.title)}</span>` : ""}</div>
      ${lc ? `<p>最近一次：${esc(lc.created_at.slice(0, 16))}<br>建议科室：<b>${esc(lc.department)}</b></p>` : `<p class="muted">还没有问诊记录。勾选症状，回答几个问题，就能得到就医建议。</p>`}
    </div>
    <div class="card click" onclick="location.hash='#/diet'">
      <div class="card-head"><h2><span class="icon">🥣</span>今日膳食</h2><span class="badge">${esc(d.today_diet ? d.today_diet.band.title : "")}</span></div>
      ${today ? `<ul class="list">${today.meals.map((x) => `<li><span class="muted small">${esc(x.meal)}</span>　${esc(x.dish)}</li>`).join("")}</ul>`
        : `<p class="muted">${esc(d.today_diet ? (d.today_diet.band.note || "这个年龄段以奶为主，查看喂养要点") : "")}</p>`}
    </div>
    <div class="card click" onclick="location.hash='#/records'">
      <div class="card-head"><h2><span class="icon">📅</span>复查提醒</h2><span class="badge">${d.reminders.length} 项待办</span></div>
      ${d.reminders.length ? `<ul class="list">${d.reminders.map((r) => `<li>${esc(r.title)}<br><span class="small ${r.days_left <= 1 ? "" : "muted"}">${esc(r.due_date)}　${dueText(r.days_left)}</span></li>`).join("")}</ul>`
        : `<p class="muted">没有待办。拍一下病历本，系统会读出“几天后复诊”并提醒你。</p>`}
    </div>
    <div class="card click" onclick="location.hash='#/family'">
      <div class="card-head"><h2><span class="icon">🌳</span>家族健康</h2><span class="badge">${d.family.members} 位家人</span></div>
      ${d.family.allergies.length ? `<p>过敏：<b>${d.family.allergies.map(esc).join("、")}</b></p>` : ""}
      ${d.family.tell_doctor.length ? `<p class="small muted">就诊时建议告知医生：</p><ul class="dots small">${d.family.tell_doctor.map((x) => `<li>${esc(x.relation)}：${esc(x.condition)}</li>`).join("")}</ul>` : `<p class="muted">还没有需要特别告知医生的家族史。</p>`}
    </div>
    <div class="card click" onclick="location.hash='#/insurance'">
      <div class="card-head"><h2><span class="icon">🛡️</span>保险提示</h2><span class="badge gray">一般信息</span></div>
      <ul class="dots small">${d.insurance.map((x) => `<li>${esc(x.q)}</li>`).join("")}</ul>
    </div>
  </div>`;
  journalBox($("#jbox"), d.quick_tags, d.journal_today);
}

/* ---------------------------------------------------------------- daily journal window */
function journalBox(el, tags, today, onSaved) {
  el.innerHTML = `
    <div class="card-head"><h2><span class="icon">📝</span>今天有什么新变化？</h2>
      ${today && today.count ? `<span class="badge ${today.color}">今天已记 ${today.count} 条 · ${esc(today.title)}</span>` : `<a class="small" href="#/journal">查看每日状况记录 →</a>`}</div>
    <p class="small muted">孩子出现一点小变化时，先在这里记一笔：系统先查有没有危险信号，再告诉你是不是常见情况、在家怎么做、什么时候需要就医。</p>
    <div class="chips" id="jtags">${tags.map((t) => `<label class="chip"><input type="checkbox" value="${esc(t.text)}">${esc(t.label)}</label>`).join("")}</div>
    <form id="jform" class="stack" style="margin-top:10px">
      <textarea name="text" placeholder="用自己的话说说，例如：今天拉了一次稀便，精神很好，吃奶正常"></textarea>
      <div class="row"><label class="numfield">体温（可选）<input type="number" name="temp" min="34" max="43" step="0.1"> ℃</label>
        <label class="numfield">日期 <input type="date" name="entry_date" value="${localISO()}"></label>
        <button class="btn">记录并看看要不要紧</button></div>
    </form>
    <div id="jres"></div>`;
  el.querySelectorAll("#jtags input").forEach((cb) => cb.onchange = () => cb.closest(".chip").classList.toggle("on", cb.checked));
  $("#jform", el).onsubmit = async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const body = { member_id: S.memberId, text: fd.get("text") || "", entry_date: fd.get("entry_date") || null,
      tags: [...el.querySelectorAll("#jtags input:checked")].map((x) => x.value), temp: fd.get("temp") ? Number(fd.get("temp")) : null };
    try {
      const r = await api("/api/journal", { method: "POST", body });
      $("#jres", el).innerHTML = journalResult(r);
      e.target.reset(); el.querySelectorAll("#jtags .chip").forEach((c) => c.classList.remove("on"));
      if (onSaved) onSaved(r);
    } catch (er) { toast(er.message); }
  };
}
function journalResult(r) {
  const urgent = r.outcome === "danger" || r.outcome === "urgent";
  return `<div class="banner ${r.color}" style="margin-top:14px"><h2 style="margin:0 0 4px">${esc(r.title)}</h2>
      <p style="margin:0">${esc(r.lead)} ${esc(r.action || "")}</p>
      ${r.notes.map((n) => `<p class="small" style="margin:6px 0 0"><b>${esc(n)}</b></p>`).join("")}</div>
    ${r.reasons.length ? `<p class="small">依据：${r.reasons.map((x) => esc(x.text) + " " + x.sources.map((s) => `<span class="tag">${esc(s)}</span>`).join("")).join("；")}</p>` : ""}
    ${urgent ? `<div class="row"><a class="btn" href="#/consult">去问诊并找医院</a><span class="small muted">危急情况直接拨打 120</span></div>` : ""}
    ${r.common.map((c) => `<div class="card" style="box-shadow:none;border:1px solid var(--line);margin-top:10px">
      <h3>${esc(c.title)}${c.days_seen > 1 ? ` <span class="badge yellow">最近 7 天第 ${c.days_seen} 天</span>` : ""}</h3>
      <p class="small">${esc(c.why)}</p>
      <p class="small"><b>在家可以这样做：</b>${c.home.map(esc).join("；")}</p>
      <p class="small"><b>出现这些情况就去看医生：</b>${c.see_doctor.map(esc).join("；")}</p></div>`).join("")}
    ${!urgent ? `<details style="margin-top:10px"><summary class="small">任何时候出现这些危险信号，都要立即就医</summary><ul class="dots small">${r.watch_for.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></details>
      <p class="small muted">仍然不放心？相信自己的感觉，可以 <a href="#/consult">做一次完整问诊</a>。</p>` : ""}
    <p class="small muted">${esc(r.source_note)}</p>`;
}
async function journalPage() {
  const d = await api(`/api/journal?member_id=${S.memberId}&days=14`);
  const OUT = { danger: "立即就医", urgent: "24h 内就医", clinic: "建议门诊", watch: "先观察", calm: "先观察" };
  view().innerHTML = `<h1>${esc(member().name || "")}的每日状况</h1>
  <div class="card" id="jbox2" style="margin-bottom:16px"></div>
  <div class="card" style="margin-bottom:16px"><h2>最近 7 天</h2><div class="timeline">
    ${d.timeline.map((x) => `<div class="tl-day"><span class="dot ${x.color || "empty"}" title="${esc(x.title)}"></span><span class="small muted">${esc(x.date.slice(5))}</span><span class="small">${x.count ? x.count + " 条" : ""}</span></div>`).join("")}</div>
    <p class="small muted">颜色表示当天最需要注意的一条：绿色先观察，黄色建议门诊，橙色 24 小时内就医，红色立即就医。同一个小问题连续出现 3 天，或者连续几天发热，系统会自动提高提醒级别。</p></div>
  <div class="card"><h2>记录（最近 14 天）</h2>
    ${d.entries.length ? `<ul class="list">${d.entries.map((x) => `<li class="row" style="justify-content:space-between;align-items:flex-start">
      <span><span class="badge ${x.color}">${esc(OUT[x.outcome] || x.title)}</span> <span class="muted small">${esc(x.entry_date)}</span><br>
        ${esc(x.text || "")}${x.tags.length ? ` <span class="small muted">[${x.tags.map(esc).join("、")}]</span>` : ""}${x.temp ? ` <span class="small">${x.temp}℃</span>` : ""}
        ${x.notes.length ? `<br><span class="small">${x.notes.map(esc).join(" ")}</span>` : ""}</span>
      <button class="btn plain" data-del="${x.id}">删除</button></li>`).join("")}</ul>` : `<p class="muted">还没有记录。</p>`}</div>`;
  journalBox($("#jbox2"), d.quick_tags, null, () => setTimeout(() => journalPage().catch(fail), 2500));
  view().querySelectorAll("[data-del]").forEach((b) => b.onclick = async () => { await api(`/api/journal/${b.dataset.del}`, { method: "DELETE" }); journalPage().catch(fail); });
}
function dueText(n) { return n < 0 ? `已过期 ${-n} 天` : n === 0 ? "今天" : `${n} 天后`; }

/* ---------------------------------------------------------------- consult: form -> chat -> result */
async function consultPage() {
  S.schema = S.schema || (await api("/api/intake/schema"));
  const m = member();
  view().innerHTML = `
  <div class="steps"><span class="on">① 勾选症状</span><span>② 补充问答</span><span>③ 诊断与就医建议</span></div>
  <div class="card" style="margin-bottom:16px"><div class="row"><b>${esc(m.name || "孩子")}</b><span class="muted">${esc(m.age_label || "")}</span>
    <span class="muted small">只勾选这次生病出现的情况；红框是危险信号，勾选后会立即提示就医。</span></div></div>
  <form id="intake" class="grid">
    ${S.schema.sections.map((sec) => `
      <div class="card section"><h3><span>${sec.icon}</span>${esc(sec.title)}</h3><div class="chips">
        ${sec.items.map(itemHtml).join("")}
      </div></div>`).join("")}
    <div class="card section" style="grid-column:1/-1"><h3><span>💬</span>还有没有没提到的情况？</h3>
      <textarea name="free_text" placeholder="${esc(S.schema.free_text_prompt)}"></textarea>
      <div class="row" style="margin-top:12px"><button class="btn" type="submit">提交，开始补充问答</button>
      <span class="muted small">提交后，问诊助手会根据孩子的情况继续追问，问到能下诊断为止（问几个因孩子而异），然后给出诊断和就医建议。</span></div></div>
  </form>`;
  view().querySelectorAll(".chip input").forEach((cb) => cb.addEventListener("change", () => {
    cb.closest(".chip").classList.toggle("on", cb.checked);
    view().querySelectorAll(`[data-parent="${cb.name}"]`).forEach((f) => f.classList.toggle("show", cb.checked));
  }));
  $("#intake").onsubmit = async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const form = {};
    for (const [k, v] of fd.entries()) {
      if (k === "free_text") continue;
      if (v === "on") form[k] = true; else if (v !== "") form[k] = Number(v);
    }
    const btn = e.target.querySelector("button[type=submit]");
    btn.disabled = true; btn.textContent = "正在分析（接入大模型时约需 5–20 秒）…";
    try {
      const r = await api("/api/consult/start", { method: "POST", body: { member_id: S.memberId, form, free_text: fd.get("free_text") || "" } });
      S.consult = { id: r.consult_id, log: [] };
      showChat(r);
    } catch (er) { btn.disabled = false; btn.textContent = "提交，开始补充问答"; toast(er.message); }
  };
}
function itemHtml(it) {
  if (it.type === "number") return `<label class="numfield">${esc(it.label)} <input type="number" name="${it.key}" min="${it.min}" max="${it.max}" step="${it.step}"> ${esc(it.unit || "")}</label>`;
  const fu = (it.followups || []).map((f) => f.type === "check"
    ? `<label class="followup" data-parent="${it.key}"><input type="checkbox" name="${f.key}"> ${esc(f.label)}</label>`
    : `<label class="followup" data-parent="${it.key}">${esc(f.label)} <input type="number" name="${f.key}" min="${f.min}" max="${f.max}" step="${f.step}"> ${esc(f.unit || "")}</label>`).join("");
  return `<label class="chip ${it.danger ? "danger" : ""}"><input type="checkbox" name="${it.key}">${esc(it.label)}</label>${fu}`;
}

function showChat(r) {
  if (r.result) { S.result = r.result; return showResult(r.result); }
  const q = r.question;
  S.consult.log.push({ role: "a1", text: q.text });
  view().innerHTML = `
  <div class="steps"><span>① 勾选症状</span><span class="on">② 补充问答</span><span>③ 诊断与就医建议</span></div>
  <div class="grid-2">
    <div class="card"><div class="card-head"><h2>问诊助手（A1）</h2><span class="muted small">第 ${q.index} 问</span></div>
      <div class="chat" id="chat">${S.consult.log.map((b) => `<div class="bubble ${b.role}">${esc(b.text)}</div>`).join("")}</div>
      <div class="opts" id="opts" data-qid="${esc(q.qid)}">${q.options.map((o) => `<button class="btn ghost" data-o="${o.id}">${esc(o.label)}</button>`).join("")}</div>
      <form id="free" class="row" style="margin-top:10px"><input name="t" placeholder="也可以直接输入回答" style="flex:1"><button class="btn plain">发送</button></form>
    </div>
    <div class="card"><div class="card-head"><h2>安全复核（A2）</h2><span class="badge ${LV[r.triage_level]}">${esc(r.triage_title)}</span></div>
      <p class="small muted">家长每回答一次，A2 就按国家卫健委指南、WHO 和 NICE 的危险信号重新检查一遍；一旦发现危险信号，会立即停止提问并提示就医。</p>
      ${(r.a2_log || []).map((x) => x.new_reasons.length ? `<p class="small">新发现：${x.new_reasons.map(esc).join("；")}</p>` : "").join("")}
      <button class="btn plain" id="skip">跳过剩下的问题，直接看建议</button>
    </div>
  </div>`;
  const send = async (option_id, text, label) => {
    S.consult.log.push({ role: "parent", text: label || text });
    view().querySelectorAll("#opts button, #free button").forEach((b) => (b.disabled = true));
    $("#opts").insertAdjacentHTML("beforeend", `<span class="muted small">处理中…</span>`);
    const nr = await api(`/api/consult/${S.consult.id}/answer`, { method: "POST", body: { qid: q.qid, option_id, text } });
    showChat(nr);
  };
  view().querySelectorAll("#opts button").forEach((b) => b.onclick = () => send(b.dataset.o, "", b.textContent));
  $("#free").onsubmit = (e) => { e.preventDefault(); const t = e.target.t.value.trim(); if (t) send(null, t); };
  $("#skip").onclick = async () => showChat(await api(`/api/consult/${S.consult.id}/finish`, { method: "POST" }));
}

function aiDraftHtml(ai) {
  if (!ai) return "";
  const head = `<div class="card-head"><h2>本地儿科模型的病历草稿</h2><span class="muted small">Qwen3-4B 儿科微调 · 在本机运行</span></div>`;
  if (ai.error) return `<div class="card" style="margin-top:16px">${head}<p class="small muted">${esc(ai.error)}</p></div>`;
  const cls = { "有": "yellow", "没有": "green", "不确定": "gray" };
  return `<div class="card" style="margin-top:16px">${head}
    <p class="small muted">本地儿科大模型独立读一遍你的描述和上面的问答，列出症状并写病历；它的诊断用于复核上面的诊断。它写的建议不直接显示，用药建议由上面的用药模型给出。</p>
    <h3>识别出的症状</h3>
    <div class="row" style="flex-wrap:wrap;gap:6px">${ai.symptoms.length ? ai.symptoms.map((x) => `<span class="badge ${cls[x.status] || ""}">${esc(x.name)}：${esc(x.status)}</span>`).join("") : `<span class="muted small">无</span>`}</div>
    ${Object.entries(ai.report).map(([k, v]) => `<div class="draft-sec"><b>${esc(k)}</b><span>${esc(v)}</span></div>`).join("")}
    ${ai.added && ai.added.length ? `<p class="small">模型补充、规则没有抓到的症状：${ai.added.map(esc).join("、")}（已交给 A2 重新复核）</p>` : ""}
    ${ai.note ? `<p class="small"><b>${esc(ai.note)}</b></p>` : ""}
    ${ai.removed && ai.removed.length ? `<p class="small muted">A2 删除了 ${ai.removed.length} 句诊断性或用药表述。</p>` : ""}
    <p class="small muted">用时 ${ai.seconds} 秒。规则分诊始终优先：模型只能补充症状，不能删除危险信号。</p></div>`;
}

function summaryHtml(s) {
  if (!s) return "";
  const chips = (xs, cls) => xs.map((x) => `<span class="badge ${cls}">${esc(x)}</span>`).join(" ");
  return `<div class="card" style="margin-top:16px">
    <div class="card-head"><h2>问诊小结</h2><span class="muted small">共问了 ${s.questions} 个问题</span></div>
    ${s.facts.length ? `<p>${s.facts.map(esc).join("　·　")}</p>` : ""}
    ${s.has.length ? `<p><b>有：</b>${chips(s.has, "yellow")}</p>` : ""}
    ${s.not.length ? `<p><b>没有：</b>${chips(s.not, "green")}</p>` : ""}
    ${s.unsure.length ? `<p><b>不确定：</b>${chips(s.unsure, "gray")}</p>` : ""}
  </div>`;
}

function pct(p) {
  return p == null ? "" : p < 0.01 ? "<1%" : `${Math.round(p * 100)}%`;
}

function diagnosisHtml(dx, cid) {
  if (!dx) return "";
  if (dx.status !== "ok") return `<div class="card" style="margin-top:16px" id="dx-card"><div class="card-head"><h2>诊断</h2></div><p>${esc(dx.note)}</p></div>`;
  const prob = (p) => (p == null ? "" : `<span class="dx-p">可能性约 ${pct(p)}</span>`);
  const names = [dx.primary, ...dx.others].map((x, i) => `<div class="dx-name${i ? " other" : ""}"><span class="dx-no">${i + 1}</span>${esc(x.name)}
      <span class="badge ${i || dx.pending ? "" : "yellow"}">${dx.pending ? "需要考虑" : i ? "其他诊断" : "主要诊断"}</span>${prob(x.p)}</div>`).join("");
  const basis = [...dx.primary.basis, ...dx.others.flatMap((o) => o.basis)];
  const like = (dx.likelihood || []).filter((x) => x.p != null);
  const likeHtml = like.length ? `<h3>各诊断的可能性</h3><div class="dx-like">${like.map((x) => `<div class="dx-lrow"><span class="dx-lname">${esc(x.name)}</span>
      <span class="dx-lbar"><i style="width:${Math.max(2, Math.round(x.p * 100))}%"></i></span><span class="dx-lp">${pct(x.p)}</span></div>`).join("")}
      ${dx.other_p ? `<div class="dx-lrow muted"><span class="dx-lname">其他</span><span class="dx-lbar"><i style="width:${Math.max(2, Math.round(dx.other_p * 100))}%;opacity:.35"></i></span><span class="dx-lp">${pct(dx.other_p)}</span></div>` : ""}</div>` : "";
  const sevRed = (dx.severity || "").startsWith("危重");
  const wait = dx.pending ? `<p class="dx-pending"><span class="spin"></span>正在估计各诊断的可能性（通常十几秒，网络繁忙时可能要一分钟）。就医建议已在下方给出，不必等待。</p>` : "";
  return `<div class="card" style="margin-top:16px" id="dx-card"${cid ? ` data-cid="${cid}"` : ""}>
    <div class="card-head"><h2>诊断</h2><span class="muted small">${esc(dx.method)}${dx.review ? " · 本地儿科大模型复核" : ""}</span></div>
    <div class="dx-main">${names}</div>
    ${wait}${likeHtml}
    ${basis.length ? `<h3>诊断依据</h3><ul class="dots">${basis.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
    ${dx.why ? `<p class="small">${esc(dx.why)}</p>` : ""}
    ${dx.differential.length ? `<h3>鉴别诊断</h3><ul class="list dx-diff">${dx.differential.map((d) => `<li><b>${esc(d.name)}</b>${d.p != null ? `（约 ${pct(d.p)}）` : ""}：${esc(d.reason)}</li>`).join("")}</ul>` : ""}
    ${dx.exams.length ? `<h3>建议检查</h3><ul class="dots">${dx.exams.map((e) => `<li><b>${esc(e.name)}</b>${e.why ? "：" + esc(e.why) : ""}</li>`).join("")}</ul>` : ""}
    ${dx.severity ? `<h3>病情评估</h3><p${sevRed ? ' class="dx-sev-red"' : ""}>${esc(dx.severity)}</p>` : ""}
    ${dx.review ? `<p class="small dx-review">复核：${esc(dx.review.text)}</p>` : ""}
  </div>`;
}

function medHtml(m) {
  if (!m) return "";
  const head = `<div class="card-head"><h2>用药建议</h2><span class="muted small">${esc(m.method || "")}</span></div>`;
  const urgent = m.urgent_note ? `<p class="dx-sev-red">${esc(m.urgent_note)}</p>` : "";
  if (m.status !== "ok") {
    return `<div class="card" style="margin-top:16px" id="med-card">${head}${urgent}<p>${esc(m.note)}</p></div>`;
  }
  const items = m.items.map((x) => `<div class="med-item">
      <div class="med-head"><b>${esc(x.class)}</b>
        <span class="badge ${x.rx ? "red" : "green"}">${x.rx ? "处方药" : "非处方药"}</span>
        ${x.guideline ? `<span class="badge yellow">指南推荐</span>` : ""}<span class="dx-p">类似情况下约 ${pct(x.p)} 的医生会用</span></div>
      <div class="small">用途：${esc(x.for)}；常用：${x.examples.map(esc).join("、")}</div>
      ${x.dose.length ? `<ul class="dots med-dose">${x.dose.map((d) => `<li>${esc(d)}</li>`).join("")}</ul>` : `<p class="small med-how">${esc(x.how)}</p>`}
      ${x.cautions.length ? `<ul class="dots small">${x.cautions.map((c) => `<li>${esc(c)}</li>`).join("")}</ul>` : ""}
      <p class="small muted">依据：${x.sources.map(esc).join("；")}</p>
    </div>`).join("");
  return `<div class="card" style="margin-top:16px" id="med-card">${head}
    ${urgent}${items}
    <p class="small muted">剂量只在有指南或说明书依据、且知道孩子体重和年龄时给出；用药前请和所买药品的说明书核对。处方药须由医生面诊后开具。</p></div>`;
}

function memHtml(m, cid) {
  // 孩子档案（记忆）: return visit of the same illness, recurrent wheeze, weight from the file, what can be remembered
  if (!m) return "";
  const parts = [];
  const list = (word, xs) => (xs && xs.length ? `<p class="small">${word}：${xs.map(esc).join("、")}</p>` : "");
  if (m.episode) {
    const e = m.episode, d = e.days || {};
    const days = d.fever_days || d.symptom_days;
    parts.push(`<p><span class="badge yellow">复诊 · 同一次生病第 ${e.visit} 次问诊</span> 接着 ${esc(e.date.slice(5, 10))} 的问诊${e.diagnosis ? `（当时考虑${esc(e.diagnosis)}）` : ""}${days ? `，${d.fever_days ? "发热" : "不舒服"}到今天约 ${days} 天` : ""}。</p>
      ${list("仍有", e.still)}${list("已好转", e.gone)}${list("不确定", e.unsure)}
      <p class="small muted">上次已经问清楚的不再重复问；上次有的症状先请你确认了现在的情况；危险信号每次都会重新筛查。</p>`);
  }
  if (m.wheeze) parts.push(`<p class="dx-sev-red">${esc(m.wheeze.text)}</p>`);
  if (m.weight) parts.push(`<p class="small">算药量用的是档案里的体重 ${m.weight.kg} kg（${esc(m.weight.date)} 记录）。体重有变化的话，问诊时直接写新的体重。</p>`);
  if (m.remember && m.remember.length) {
    parts.push(`<div class="row mem-save">${m.remember.map((r) => `<button class="btn ghost" data-remember="${esc(r.key)}">记住到孩子档案：${esc(r.label)}</button>`).join("")}
      <span class="small muted">下次问诊不用再问，算药量时直接用（3 个月内有效，1 岁以下 1 个月）。</span></div>`);
  }
  if (!parts.length) return "";
  return `<div class="card" style="margin-top:16px" id="mem-card"${cid ? ` data-cid="${cid}"` : ""}>
    <div class="card-head"><h2>孩子档案（记忆）</h2><span class="muted small">只保存在这个家庭自己的数据里</span></div>${parts.join("")}</div>`;
}

function draftSecHtml(s) {
  return `<div class="draft-sec" data-title="${esc(s.title)}"><b>${esc(s.title)}</b>${s.lines.map((l) => `<span>${esc(l.text)}</span><div class="ev">依据：${l.evidence.length ? l.evidence.map(esc).join("；") : "无"}</div>`).join(" ")}</div>`;
}

async function fillEstimate(res) {
  // a diagnosis beyond the 10 common diseases: the page (diagnosis + seek-care advice) first, the probabilities now
  if (!res.diagnosis || !res.diagnosis.pending || !res.consult_id) return;
  const mine = () => { const c = $("#dx-card"); return c && c.dataset.cid === String(res.consult_id) ? c : null; };
  try {
    const r = await api(`/api/consult/${res.consult_id}/estimate`, { method: "POST" });
    if (!mine()) return;                              // the parent has moved on
    mine().outerHTML = diagnosisHtml(r.diagnosis, res.consult_id);
    const sec = r.record_draft.find((s) => s.title === "初步诊断");
    const old = document.querySelector('.draft-sec[data-title="初步诊断"]');
    if (sec && old) old.outerHTML = draftSecHtml(sec);
  } catch (e) {
    const w = mine() && mine().querySelector(".dx-pending");
    if (!w) return;
    w.innerHTML = `各诊断的可能性暂时没有估计出来（网络繁忙）。<button class="btn plain" style="padding:2px 10px">重试</button>`;
    w.querySelector("button").onclick = () => {
      w.innerHTML = `<span class="spin"></span>正在重新估计各诊断的可能性…`;
      fillEstimate(res);
    };
  }
}

function showResult(res) {
  const t = res.triage, dpt = res.department, urgent = t.level === 1;
  const banner = `<div class="banner ${t.color}" style="margin-top:16px"><div class="small" style="opacity:.8">${urgent ? "就医建议（紧急）" : "最后：及时就医建议"}</div><h1>${esc(t.title)}</h1><p>${esc(t.action)}</p>
    ${res.stopped_early ? `<p class="small"><b>A2 发现危险信号，已提前结束问诊。</b></p>` : ""}</div>`;
  const care = `<div class="grid-2">
    <div class="card stack">
      <h2>为什么这样判断</h2>
      ${t.reasons.length ? `<ul class="list">${t.reasons.map((x) => `<li><span class="badge ${LV[x.level]}">${["", "立即", "24h", "门诊"][x.level] || ""}</span> ${esc(x.text)}<br>${x.sources.map((s) => `<span class="tag">${esc(s)}</span>`).join("")}</li>`).join("")}</ul>`
        : `<p class="muted">没有发现需要尽快就医的表现。</p>`}
      ${t.home_care.length ? `<h3>居家观察要点</h3><ul class="dots">${t.home_care.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
      <h3>出现以下任一情况，立即就医</h3><ul class="dots small">${t.watch_for.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
      <p class="small muted">${Object.entries(t.sources).map(([k, v]) => `${esc(k)}：${esc(v)}`).join("<br>")}</p>
    </div>
    <div class="card stack">
      <h2>挂什么号</h2>
      <p><span class="badge">${esc(dpt.department)}</span>　${esc(dpt.why)}</p>
      ${dpt.alternatives.length ? `<p class="small muted">也可以挂：${dpt.alternatives.map(esc).join("、")}</p>` : ""}
      ${dpt.ticket_tip ? `<p class="small muted">${esc(dpt.ticket_tip)}</p>` : ""}
      <h2>去哪家医院</h2>
      <div class="row"><button class="btn" id="geo">📍 使用我的位置</button><button class="btn plain" id="demo-loc">用演示位置</button></div>
      <p class="small muted">位置只用于计算距离。演示模式下医院是虚构的；接入高德地图后显示真实医院。</p>
      <div id="hosp"></div>
    </div>
  </div>`;
  const draft = `<div class="card" style="margin-top:16px" id="draft-card">
    <div class="card-head"><h2>给医生看的病历草稿</h2><label class="small"><input type="checkbox" id="evt"> 显示每句话的依据</label></div>
    ${res.record_draft.map(draftSecHtml).join("")}
    <h3 style="margin-top:14px">A2 病历复核</h3>
    <ul class="dots small">${res.a2_review.checks.map((x) => `<li>${esc(x)}</li>`).join("")}
      ${res.a2_review.missing.length ? `<li>还缺：${res.a2_review.missing.map(esc).join("、")}（就诊时请补充给医生）</li>` : ""}</ul>
    <p class="small muted">${esc(t.disclaimer)}</p>
    <div class="row"><button class="btn plain" onclick="window.print()">打印 / 保存 PDF</button><a class="btn ghost" href="#/consult">重新问诊</a></div>
  </div>
  ${aiDraftHtml(res.ai_draft)}`;
  view().innerHTML = `
  <div class="steps"><span>① 勾选症状</span><span>② 补充问答</span><span class="on">③ 诊断与就医建议</span></div>
  ${urgent
    ? `${summaryHtml(res.summary)}${memHtml(res.memory, res.consult_id)}${diagnosisHtml(res.diagnosis, res.consult_id)}${banner}${medHtml(res.medication)}${care}${draft}`
    : `${summaryHtml(res.summary)}${memHtml(res.memory, res.consult_id)}${diagnosisHtml(res.diagnosis, res.consult_id)}${medHtml(res.medication)}${draft}${banner}${care}`}`;
  fillEstimate(res);
  document.querySelectorAll("[data-remember]").forEach((b) => (b.onclick = async () => {
    try {
      const r = await api(`/api/consult/${res.consult_id}/remember`, { method: "POST", body: { key: b.dataset.remember } });
      b.outerHTML = `<span class="badge green">已记住：${esc(r.label)}（${esc(r.date)}）</span>`;
    } catch (e) {
      toast(e.message);
    }
  }));
  $("#evt").onchange = (e) => $("#draft-card").classList.toggle("show-ev", e.target.checked);
  const load = async (lat, lng) => {
    $("#hosp").innerHTML = `<p class="muted">查询中…</p>`;
    const h = await api("/api/care/hospitals", { method: "POST", body: { lat, lng, department: dpt.department, level: t.level } });
    S.hospitals = h;
    $("#hosp").innerHTML = `${h.tips.map((x) => `<p class="small">${esc(x)}</p>`).join("")}
      <ul class="list">${h.hospitals.map((x) => `<li><div class="row" style="justify-content:space-between"><b>${esc(x.name)}</b><span class="muted small">${x.distance_km} km</span></div>
        <div class="small muted">${esc(x.level)} · ${esc(x.type)} ${x.er_24h ? `<span class="badge red">24h 儿科急诊</span>` : ""} ${x.has_department ? `<span class="badge green">有该科室</span>` : (x.has_general_pediatrics ? `<span class="badge">有普通儿科</span>` : "")}</div>
        ${x.note ? `<div class="small">${esc(x.note)}</div>` : ""}
        ${t.level > 1 ? `<button class="btn ghost" data-h="${esc(x.id)}" style="margin-top:6px">挂号</button>` : ""}</li>`).join("")}</ul>`;
    $("#hosp").querySelectorAll("button[data-h]").forEach((b) => b.onclick = () => booking(b.dataset.h, dpt.department));
  };
  $("#geo").onclick = () => {
    if (!navigator.geolocation) return toast("这个浏览器不支持定位，请用演示位置");
    navigator.geolocation.getCurrentPosition((p) => load(p.coords.latitude, p.coords.longitude).catch((e) => toast(e.message)),
      () => toast("没有拿到定位权限，已改用演示位置") || load(null, null), { timeout: 8000 });
  };
  $("#demo-loc").onclick = () => load(null, null).catch((e) => toast(e.message));
}

async function booking(hid, dept) {
  const s = await api("/api/care/slots", { method: "POST", body: { hospital_id: hid, department: dept } });
  const prov = s.provider;
  modal(`<h2>挂号：${esc(s.hospital.name)}</h2>
    <p class="small muted">${esc(prov.title)}。${esc(prov.notes)}</p>
    ${s.slots.length ? `<p>选择号源（${esc(dept)}）：</p><ul class="list">${s.slots.map((x) => `<li class="row" style="justify-content:space-between">
      <span>${esc(x.date)} ${esc(x.time)} · ${esc(x.doctor_level)} · 余 ${x.left}</span><button class="btn ghost" data-s="${esc(x.slot_id)}">选这个</button></li>`).join("")}</ul>`
      : `<button class="btn" id="handoff">生成医院官方预约入口</button>`}`);
  const prep = async (slot_id) => {
    const d = await api("/api/care/registration/prepare", { method: "POST", body: { hospital_id: hid, department: dept, slot_id, member_id: S.memberId } });
    if (d.provider === "deeplink") {
      return modal(`<h2>去医院官方渠道挂号</h2><ol>${d.steps.map((x) => `<li>${esc(x)}</li>`).join("")}</ol>
        ${d.official_entry ? `<p>官方入口：<b>${esc(d.official_entry.name || "")}</b> ${d.official_entry.url ? `<a href="${esc(d.official_entry.url)}" target="_blank" rel="noopener">打开</a>` : ""}</p>`
          : `<p class="notice">还没有配置这家医院的官方预约入口（REGISTRATION_LINKS_FILE）。</p>`}`);
    }
    modal(`<h2>确认挂号信息</h2><div class="kv"><label>医院</label><div>${esc(d.hospital)}</div><label>科室</label><div>${esc(d.department)}</div>
      <label>时间</label><div>${esc(d.slot ? d.slot.date + " " + d.slot.time : "未选")}</div><label>就诊人</label><div>${esc(d.patient.name)}（${esc(d.patient.age)}）</div></div>
      <p class="notice">${esc(d.needs)}。确认前请核对信息；系统不会保存身份证号，也不会代你付款。</p>
      <div class="row"><button class="btn" id="ok">确认挂号</button><button class="btn plain" id="no">取消</button></div>`);
    $("#ok").onclick = async () => { const c = await api("/api/care/registration/confirm", { method: "POST", body: { draft_id: d.draft_id, confirmed: true } });
      modal(`<h2>${c.status === "booked_demo" ? "演示挂号成功" : "已完成"}</h2><p>${esc(c.message || "")}</p>${c.ticket ? `<p>挂号单号：<b>${esc(c.ticket)}</b>（演示）</p>` : ""}`); };
    $("#no").onclick = async () => { await api("/api/care/registration/confirm", { method: "POST", body: { draft_id: d.draft_id, confirmed: false } }); closeModal(); };
  };
  document.querySelectorAll("#modal-body button[data-s]").forEach((b) => b.onclick = () => prep(b.dataset.s).catch((e) => toast(e.message)));
  const ho = $("#handoff"); if (ho) ho.onclick = () => prep(null).catch((e) => toast(e.message));
}

/* ---------------------------------------------------------------- diet */
async function dietPage(regen = false) {
  const p = await api(`/api/diet/week?member_id=${S.memberId}&regenerate=${regen}`);
  const st = await api("/api/settings");
  const today = localISO();
  const meals = p.days.length ? p.days[0].meals.map((x) => x.meal) : [];
  view().innerHTML = `
  <div class="card-head"><h1>${esc(p.member.name)}的本周膳食（${esc(p.week_start)} 起）</h1>
    <div class="row"><button class="btn plain" id="regen">换一换</button><button class="btn" id="mail">发送到邮箱</button></div></div>
  <p class="muted">年龄段：${esc(p.band.title)}　${p.notes.map(esc).join(" ")}</p>
  ${p.days.length ? `<div class="card" style="overflow-x:auto"><table class="week"><tr><th>日期</th>${meals.map((x) => `<th>${esc(x)}</th>`).join("")}</tr>
    ${p.days.map((d) => `<tr class="${d.date === today ? "today" : ""}"><td><b>${esc(d.weekday)}</b><br><span class="muted">${esc(d.date.slice(5))}</span></td>${d.meals.map((x) => `<td>${esc(x.dish)}</td>`).join("")}</tr>`).join("")}</table></div>` : ""}
  <div class="grid-2" style="margin-top:16px">
    <div class="card"><h2>每日要点</h2><ul class="dots">${p.band.daily.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
      ${p.band.note ? `<p class="small notice">${esc(p.band.note)}</p>` : ""}
      <h3 style="margin-top:12px">喂养原则</h3><ul class="dots small">${p.band.principles.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
      <p class="small muted">依据：${esc(p.source)}</p></div>
    <div class="card"><h2>采购清单</h2>${p.shopping_list.length ? `<div class="chips">${p.shopping_list.map((x) => `<span class="chip">${esc(x.item)} ×${x.times}</span>`).join("")}</div>` : `<p class="muted">这个年龄段不需要采购清单。</p>`}
      <p class="small muted" style="margin-top:12px">每周日晚上自动生成下周计划并发到邮箱（需在设置中开启定时任务并填写邮箱）。${p.emailed_at ? "本周计划已于 " + esc(p.emailed_at) + " 发送。" : ""}</p></div>
  </div>`;
  $("#regen").onclick = () => dietPage(true).catch(fail);
  $("#mail").onclick = () => {
    modal(`<h2>发送膳食计划</h2><p>收件邮箱：<input id="to" value="${esc(st.user_email)}" placeholder="name@example.com"></p>
      <p class="notice">邮件内容包含孩子的姓名和饮食信息，只发到你填写的这个邮箱。（网站还没配置真实发信时，邮件会先保存在服务器发件箱。）</p>
      <button class="btn" id="send">确认发送</button>`);
    $("#send").onclick = async () => { const to = $("#to").value.trim(); if (!to) return toast("请填写邮箱");
      await api("/api/settings", { method: "POST", body: { user_email: to } });
      const r = await api("/api/diet/email", { method: "POST", body: { member_id: S.memberId, to } });
      closeModal(); toast(r.status === "sent" ? "已发送" : "已保存到本地发件箱"); };
  };
}

/* ---------------------------------------------------------------- records + reminders */
async function recordsPage() {
  const [rs, rec] = await Promise.all([api(`/api/reminders?member_id=${S.memberId}`), api(`/api/records?member_id=${S.memberId}`)]);
  view().innerHTML = `
  <h1>病历本与复查提醒</h1>
  <div class="grid-2">
    <div class="card stack"><h2>拍病历，自动记复查</h2>
      <p class="small muted">上传门诊病历或病历本照片。识别后请逐项核对，确认后才保存；系统会从医嘱里读出“几天后复诊 / 复查”并生成提醒。</p>
      <form id="ocr" class="stack"><input type="file" name="file" accept="image/*"><div id="ocr-prev"></div><div class="row"><button class="btn">识别</button><button class="btn plain" type="button" id="demo">用演示病历试试</button></div></form>
      <div id="ocr-out"></div></div>
    <div class="card"><div class="card-head"><h2>待办提醒</h2><a class="btn ghost" href="/api/reminders.ics?member_id=${S.memberId}">导入日历（.ics）</a></div>
      ${rs.reminders.length ? `<ul class="list">${rs.reminders.map((r) => `<li class="row" style="justify-content:space-between"><span>${esc(r.title)}<br><span class="small muted">${esc(r.due_date)}　${dueText(r.days_left)}</span></span>
        <button class="btn plain" data-done="${r.id}">已完成</button></li>`).join("")}</ul>` : `<p class="muted">暂无待办。</p>`}</div>
  </div>
  <div class="card" style="margin-top:16px"><h2>就诊记录</h2>
    ${rec.records.length ? `<table class="plain"><tr><th>日期</th><th>医院 / 科室</th><th>诊断（照抄医生）</th><th>医嘱 / 复诊</th></tr>
      ${rec.records.map((r) => `<tr><td>${esc(r.visit_date)}</td><td>${esc(r.hospital)}<br><span class="muted">${esc(r.department)}</span></td><td>${esc(r.diagnosis)}</td><td>${esc(r.advice)}<br><span class="muted">${esc(r.follow_up)}</span></td></tr>`).join("")}</table>` : `<p class="muted">还没有记录。</p>`}</div>`;
  view().querySelectorAll("[data-done]").forEach((b) => b.onclick = async () => { await api(`/api/reminders/${b.dataset.done}/status`, { method: "POST", body: { status: "done" } }); recordsPage(); });
  const run = async (demo) => {
    const fd = new FormData();
    fd.append("member_id", S.memberId);
    const f = $("#ocr").file.files[0];
    if (demo) fd.append("demo", "true"); else if (f) fd.append("file", f); else return toast("请先选择照片");
    $("#ocr-out").innerHTML = `<p class="muted">识别中…（接入视觉大模型时约需 20–60 秒，请稍候）</p>`;
    showOcr(await api("/api/records/ocr", { method: "POST", body: fd }));
  };
  $("#ocr").file.onchange = (e) => { const f = e.target.files[0];      // show the photo so the parent can compare
    $("#ocr-prev").innerHTML = f ? `<img class="rec-prev" alt="病历照片" src="${URL.createObjectURL(f)}">` : ""; };
  $("#ocr").onsubmit = (e) => { e.preventDefault(); run(false).catch((er) => toast(er.message)); };
  $("#demo").onclick = () => run(true).catch((er) => toast(er.message));
}
function showOcr(o) {
  const F = [["visit_date", "就诊日期"], ["hospital", "医院"], ["department", "科室"], ["doctor", "医生"], ["chief_complaint", "主诉"], ["diagnosis", "诊断"], ["treatment", "处理 / 处方"], ["advice", "医嘱"], ["follow_up", "复诊要求"]];
  $("#ocr-out").innerHTML = `<p class="notice">${esc(o.notice)}${o.provider.is_mock ? "（演示：返回的是一份虚构病历）" : ""}</p>
    <form id="rec" class="kv">${F.map(([k, l]) => `<label>${l}</label>${k === "advice" || k === "treatment" ? `<textarea name="${k}">${esc(o.fields[k])}</textarea>` : `<input name="${k}" value="${esc(o.fields[k])}">`}`).join("")}</form>
    ${o.fields.uncertain && o.fields.uncertain.length ? `<p class="small muted">看不清的地方：${o.fields.uncertain.map(esc).join("、")}</p>` : ""}
    <h3>将生成的提醒</h3><div id="fu">${o.follow_ups.dated.map((f, i) => `<div class="row"><input type="checkbox" checked data-i="${i}"><input type="date" value="${esc(f.due_date)}" data-d="${i}"> ${esc(f.what)} <span class="muted small">（原文：${esc(f.source_text)}）</span></div>`).join("") || `<p class="muted small">医嘱里没有找到明确的复诊时间。</p>`}
    ${o.follow_ups.undated.map((x) => `<p class="small muted">${esc(x)}</p>`).join("")}</div>
    <button class="btn" id="save" style="margin-top:10px">核对无误，保存</button>`;
  $("#save").onclick = async () => {
    const fields = Object.fromEntries(new FormData($("#rec")).entries());
    const fus = o.follow_ups.dated.map((f, i) => ({ ...f, due_date: $(`[data-d="${i}"]`).value })).filter((f, i) => $(`[data-i="${i}"]`).checked);
    await api("/api/records", { method: "POST", body: { member_id: S.memberId, fields, follow_ups: fus, image_path: o.image_path, provider: o.provider.provider } });
    toast("已保存，并生成复查提醒"); recordsPage();
  };
}

/* ---------------------------------------------------------------- family graph */
async function familyPage(selected) {
  const g = await api("/api/family/graph");
  if (!g.nodes.length) {
    view().innerHTML = `<div class="card-head"><h1>家族健康图谱</h1></div>
      <div class="card stack"><h2>先添加孩子</h2><p>这个账号里还没有家人。先把孩子加进来，之后再加爸爸妈妈、祖辈，以及他们的过敏和慢性病；问诊时系统会把需要告诉医生的家族史写进病历草稿。</p>
      <p class="small muted">可以用昵称，不必填真实姓名。</p><div><button class="btn" id="addm">添加孩子</button></div></div>`;
    $("#addm").onclick = () => addMemberDialog(g, true);
    return;
  }
  const hist = S.memberId ? await api(`/api/family/history/${S.memberId}`) : { tell_doctor: [], allergies: [] };
  S.selectedNode = selected || S.selectedNode || S.memberId;
  view().innerHTML = `
  <div class="card-head"><h1>家族健康图谱</h1><button class="btn ghost" id="addm">添加家人</button></div>
  <p class="muted small">图谱把家人、亲缘关系和疾病连在一起。问诊时，系统会自动把需要告知医生的家族史写进病历草稿。</p>
  <div class="card tree-wrap">${treeSvg(g)}</div>
  <div class="grid-2" style="margin-top:16px">
    <div class="card" id="detail"></div>
    <div class="card"><h2>${esc(member().name || "")}就诊时建议告知医生</h2>
      ${hist.tell_doctor.length ? `<ul class="list">${hist.tell_doctor.map((x) => `<li><b>${esc(x.relation)}：${esc(x.condition)}</b> <span class="tag">${esc(x.group)}</span><br><span class="small muted">${esc(x.why)}</span></li>`).join("")}</ul>` : `<p class="muted">暂无。</p>`}
      ${hist.allergies.length ? `<p>孩子本人过敏：<b>${hist.allergies.map((a) => esc(a.name)).join("、")}</b></p>` : ""}
      <p class="small muted">只列出常规儿科病史需要了解的家族病，不计算遗传风险。</p></div>
  </div>`;
  view().querySelectorAll(".node").forEach((n) => n.onclick = () => familyPage(Number(n.dataset.id)));
  showMember(S.selectedNode);
  $("#addm").onclick = () => addMemberDialog(g);
}
function treeSvg(g) {
  const W = 168, H = 86, GX = 26, GY = 70;
  const gens = {};
  g.nodes.forEach((n) => (gens[n.generation] = gens[n.generation] || []).push(n));
  const parentsOf = (id) => g.edges.filter((e) => e.type === "parent" && e.to === id).map((e) => e.from);
  const kidsOf = (id) => g.edges.filter((e) => e.type === "parent" && e.from === id).map((e) => e.to);
  const pos = {};
  const levels = Object.keys(gens).map(Number).sort((a, b) => a - b);
  levels.forEach((lv) => gens[lv].forEach((n, i) => (pos[n.id] = i)));
  for (let it = 0; it < 3; it++) {
    levels.forEach((lv) => { gens[lv].sort((a, b) => avg(parentsOf(a.id).map((p) => pos[p]), pos[a.id]) - avg(parentsOf(b.id).map((p) => pos[p]), pos[b.id])); gens[lv].forEach((n, i) => (pos[n.id] = i)); });
    [...levels].reverse().forEach((lv) => { gens[lv].sort((a, b) => avg(kidsOf(a.id).map((k) => pos[k]), pos[a.id]) - avg(kidsOf(b.id).map((k) => pos[k]), pos[b.id])); gens[lv].forEach((n, i) => (pos[n.id] = i)); });
  }
  const maxN = Math.max(...levels.map((lv) => gens[lv].length));
  const width = maxN * (W + GX) + GX, height = levels.length * (H + GY) + 20;
  const xy = {};
  levels.forEach((lv, row) => { const n = gens[lv].length; const off = (width - n * (W + GX) + GX) / 2;
    gens[lv].forEach((node, i) => (xy[node.id] = { x: off + i * (W + GX), y: 10 + row * (H + GY) })); });
  let s = `<svg class="tree" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">`;
  g.edges.forEach((e) => { const a = xy[e.from], b = xy[e.to]; if (!a || !b) return;
    if (e.type === "spouse") s += `<line x1="${Math.min(a.x, b.x) + W}" y1="${a.y + H / 2}" x2="${Math.max(a.x, b.x)}" y2="${b.y + H / 2}" stroke="#c3c9d6" stroke-dasharray="4 3"/>`;
    else { const x1 = a.x + W / 2, y1 = a.y + H, x2 = b.x + W / 2, y2 = b.y, my = (y1 + y2) / 2; s += `<path d="M${x1},${y1} V${my} H${x2} V${y2}" fill="none" stroke="#c3c9d6"/>`; } });
  g.nodes.forEach((n) => { const p = xy[n.id];
    const tags = n.conditions.slice(0, 2).map((c, i) => `<text x="10" y="${58 + i * 14}" font-size="11" fill="${c.notable ? "#d93036" : "#6b7385"}">${esc(trim(c.name, 12))}${c.status === "resolved" ? "（已好转）" : ""}</text>`).join("");
    s += `<g class="node ${n.is_child ? "child" : ""} ${n.id === S.selectedNode ? "sel" : ""}" data-id="${n.id}" transform="translate(${p.x},${p.y})">
      <rect width="${W}" height="${H}" rx="12"/><text x="10" y="22" font-size="14" font-weight="700" fill="#1d2433">${esc(n.name)}</text>
      <text x="10" y="40" font-size="11" fill="#6b7385">${esc(n.relation)} · ${esc(n.age_label)}${n.records ? ` · ${n.records} 份病历` : ""}</text>${tags}
      ${n.conditions.length > 2 ? `<text x="${W - 34}" y="22" font-size="11" fill="#6b7385">+${n.conditions.length - 2}</text>` : ""}</g>`; });
  return s + "</svg>";
}
function avg(arr, fallback) { return arr.length ? arr.reduce((a, b) => a + b, 0) / arr.length : fallback; }
function trim(s, n) { return s.length > n ? s.slice(0, n) + "…" : s; }
async function showMember(id) {
  const m = await api(`/api/members/${id}`);
  const CAT = { chronic: "慢性病", allergy: "过敏", genetic: "遗传病", acute: "急性病", surgery: "手术", other: "其他" };
  $("#detail").innerHTML = `<h2>${esc(m.name)} <span class="muted small">${esc(m.relation)} · ${esc(m.sex || "")} · ${esc(m.age_label)}</span></h2>
    ${m.conditions.length ? `<ul class="list">${m.conditions.map((c) => `<li class="row" style="justify-content:space-between"><span>${esc(c.name)} <span class="tag">${CAT[c.category] || esc(c.category)}</span>${c.status === "resolved" ? `<span class="tag">已好转</span>` : ""}${c.note ? `<br><span class="small muted">${esc(c.note)}</span>` : ""}</span><button class="btn plain" data-del="${c.id}">删除</button></li>`).join("")}</ul>` : `<p class="muted">没有记录。</p>`}
    <form id="addc" class="row" style="margin-top:10px"><input name="name" placeholder="疾病或过敏，如：哮喘" required>
      <select name="category">${Object.entries(CAT).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select>
      <select name="status"><option value="active">目前仍有</option><option value="resolved">已好转</option></select><button class="btn">添加</button></form>`;
  $("#detail").querySelectorAll("[data-del]").forEach((b) => b.onclick = async () => { await api(`/api/conditions/${b.dataset.del}`, { method: "DELETE" }); familyPage(id); });
  $("#addc").onsubmit = async (e) => { e.preventDefault(); const f = Object.fromEntries(new FormData(e.target).entries());
    await api(`/api/members/${id}/conditions`, { method: "POST", body: f }); familyPage(id); };
}
function addMemberDialog(g, child = false) {
  const opts = g.nodes.map((n) => `<option value="${n.id}">${esc(n.name)}（${esc(n.relation)}）</option>`).join("");
  modal(`<h2>${child ? "添加孩子" : "添加家人"}</h2><form id="am" class="kv">
    <label>称呼</label><input name="name" required placeholder="如：小米（可以用昵称）">
    <label>关系</label><input name="relation" required placeholder="如：孩子 / 舅舅 / 姑姑" value="${child ? "孩子" : ""}">
    <label>性别</label><select name="sex"><option>男</option><option>女</option></select>
    <label>出生日期</label><input type="date" name="birth_date">
    <label>是孩子吗</label><select name="is_child"><option value="false">否</option><option value="true" ${child ? "selected" : ""}>是（会出现在孩子列表里）</option></select>
    <label>父母</label><select name="parent_ids" multiple size="4">${opts}</select>
    <label>配偶</label><select name="spouse_id"><option value="">无</option>${opts}</select>
    <span></span><button class="btn">保存</button></form>`);
  $("#am").onsubmit = async (e) => { e.preventDefault(); const fd = new FormData(e.target);
    await api("/api/members", { method: "POST", body: { name: fd.get("name"), relation: fd.get("relation"), sex: fd.get("sex"), birth_date: fd.get("birth_date") || null,
      is_child: fd.get("is_child") === "true", parent_ids: fd.getAll("parent_ids").map(Number), spouse_id: fd.get("spouse_id") ? Number(fd.get("spouse_id")) : null } });
    closeModal(); await init(); location.hash = "#/family"; };
}

/* ---------------------------------------------------------------- insurance */
async function insurancePage() {
  const d = await api(`/api/insurance?member_id=${S.memberId}`);
  view().innerHTML = `<h1>保险提示</h1><p class="notice">${esc(d.disclaimer)}</p>
  <div class="card" style="margin:16px 0"><h2>给${esc(d.member.name)}准备的问题清单</h2><ul class="list">${d.checklist.map((x) => `<li><b>${esc(x.q)}</b><br><span class="small muted">${esc(x.why)}</span></li>`).join("")}</ul></div>
  <div class="grid">${d.cards.map((c) => `<div class="card"><h2>${esc(c.title)}</h2><ul class="dots">${c.points.map((p) => `<li>${esc(p)}</li>`).join("")}</ul><p class="small muted">去哪里查：${esc(c.where)}</p></div>`).join("")}</div>`;
}

/* ---------------------------------------------------------------- settings */
async function settingsPage() {
  const admin = S.account && S.account.is_admin;
  const [st, pv, au, ml, ad] = await Promise.all([api("/api/settings"), api("/api/providers"), api("/api/audit?limit=20"),
    api("/api/mail/status"), admin ? api("/api/admin/accounts") : Promise.resolve(null)]);
  const ol = ml.outlook;
  view().innerHTML = `<h1>设置</h1>
  <div class="grid-2"><div class="card stack"><h2>我的账号</h2>
    <p>用户名：<b>${esc(S.account.username)}</b>${admin ? ` <span class="tag">管理员</span>` : ""}</p>
    <form id="pw" class="stack"><h3>修改密码</h3>
      <input name="old_password" type="password" placeholder="当前密码" autocomplete="current-password" required>
      <input name="new_password" type="password" placeholder="新密码（至少 8 位）" autocomplete="new-password" minlength="8" required>
      <input name="new_password2" type="password" placeholder="再输一次新密码" autocomplete="new-password" minlength="8" required>
      <div class="row"><button class="btn ghost">修改密码</button><span class="small muted">修改后，其他设备上的登录会失效。</span></div></form>
    <div class="row"><button class="btn plain" id="logout2">退出登录</button><button class="btn plain" id="delacct">注销账号…</button></div></div>
  <div class="card stack"><h2>接收邮箱</h2>
    <form id="em" class="row"><input name="email" value="${esc(st.user_email)}" placeholder="name@example.com" style="flex:1"><button class="btn">保存</button></form>
    <p class="small muted">用于每周膳食计划和复查提醒。定时任务：${st.scheduler_enabled ? "已开启" : "未开启（管理员在 .env 设置 SCHEDULER_ENABLED=true）"}</p>
    <h3>发信方式：${esc(ml.provider.title)}</h3>
    ${ol && (ml.email_provider_setting === "outlook_oauth" || ol.configured) ? `<div id="ol">
      <p class="small">Outlook 发信账号：<b>${esc(ol.sender || "未设置 SMTP_FROM")}</b> · 状态：<b>${ol.authorized ? "已授权" : ol.status === "pending" ? "等待你在微软页面登录" : "未授权"}</b></p>
      ${ol.status === "pending" && ol.user_code ? `<p class="notice">打开 <a href="${esc(ol.verification_uri)}" target="_blank" rel="noopener">${esc(ol.verification_uri)}</a>，输入代码 <b style="font-size:18px">${esc(ol.user_code)}</b>，用发信邮箱登录并同意授权。</p>` : ""}
      ${ol.message ? `<p class="small muted">${esc(ol.message)}</p>` : ""}
      <div class="row"><button class="btn ghost" id="olstart" ${ol.configured ? "" : "disabled"}>${ol.authorized ? "重新授权" : "授权 Outlook 发信"}</button>
        ${ol.authorized ? `<button class="btn plain" id="ollogout">删除本机授权</button>` : ""}</div>
      ${ol.configured ? "" : `<p class="small muted">还没有配置 MS_CLIENT_ID，步骤见 docs/邮件配置指南.md。</p>`}</div>`
      : ml.provider.is_mock ? `<p class="small muted">网站还没有配置真实发信，邮件会先保存在服务器的发件箱里。</p>` : ""}
    <button class="btn plain" id="testmail">发送测试邮件</button></div></div>
  <div class="card stack" style="margin-top:16px"><h2>我的数据</h2>
    <p class="small muted">只影响你这个账号的数据。清空后不能恢复。</p>
    <div class="row"><button class="btn plain" id="reset-demo">清空并放回演示家庭</button><button class="btn danger" id="reset-empty">清空全部数据</button></div></div>
  ${ad ? `<div class="card" style="margin-top:16px;overflow-x:auto"><h2>网站账号（管理员可见）</h2>
    <p class="small muted">注册方式：${{ invite: "凭邀请码注册（邀请码在服务器 .env 的 INVITE_CODE）", open: "任何人都可以注册", closed: "不开放注册（用命令行 python -m app.accounts create 开通）" }[ad.signup.mode]}。</p>
    <table class="plain"><tr><th>用户名</th><th>角色</th><th>注册时间</th><th>最近登录</th></tr>
    ${ad.accounts.map((a) => `<tr><td>${esc(a.username)}</td><td>${a.is_admin ? "管理员" : "家庭"}${a.disabled ? "（已停用）" : ""}</td><td>${esc(a.created_at)}</td><td>${esc(a.last_login_at || "")}</td></tr>`).join("")}</table></div>` : ""}
  <div class="card" style="margin-top:16px;overflow-x:auto"><h2>插件与数据去向</h2><table class="plain"><tr><th>功能</th><th>当前</th><th>会用到的数据</th><th>会连接</th><th>需要确认</th><th>接真实服务需要</th></tr>
    ${pv.providers.map((p) => `<tr><td>${esc(p.title)}</td><td>${p.is_mock ? `<span class="badge gray">演示</span>` : `<span class="badge green">${esc(p.provider)}</span>`}${p.tested_on_this_machine ? "" : ` <span class="tag">本机未测</span>`}</td>
      <td>${(p.data_categories || []).map(esc).join("<br>") || "—"}</td><td>${(p.network_hosts || []).map(esc).join("<br>") || "不联网"}</td><td>${p.requires_user_confirmation ? "是" : "否"}</td><td class="small">${(p.setup || []).map(esc).join("<br>") || "—"}</td></tr>`).join("")}</table></div>
  <div class="card" style="margin-top:16px;overflow-x:auto"><h2>敏感操作记录（审计）</h2><table class="plain"><tr><th>时间</th><th>谁</th><th>操作</th><th>对象</th><th>已确认</th></tr>
    ${au.items.map((a) => `<tr><td>${esc(a.ts)}</td><td>${esc(a.actor)}</td><td>${esc(a.action)}</td><td>${esc(a.target)}</td><td>${a.confirmed ? "是" : ""}</td></tr>`).join("")}</table></div>`;
  $("#em").onsubmit = async (e) => { e.preventDefault(); await api("/api/settings", { method: "POST", body: { user_email: e.target.email.value } }); toast("已保存"); };
  $("#testmail").onclick = async () => {
    try { const r = await api("/api/mail/test", { method: "POST", body: {} });
      toast(r.status === "sent" ? "测试邮件已发出，请查收（可能在垃圾邮件里）" : "已保存到服务器发件箱（尚未配置真实发信）"); }
    catch (er) { toast(er.message); }
  };
  $("#pw").onsubmit = async (e) => {
    e.preventDefault(); const f = e.target;
    if (f.new_password.value !== f.new_password2.value) return toast("两次输入的新密码不一样");
    try { await api("/api/account/password", { method: "POST", body: { old_password: f.old_password.value, new_password: f.new_password.value } });
      f.reset(); toast("密码已修改"); } catch (er) { toast(er.message); }
  };
  $("#logout2").onclick = async () => { await api("/api/auth/logout", { method: "POST" }); location.hash = "#/"; showLogin(); };
  $("#delacct").onclick = () => {
    modal(`<h2>注销账号</h2><p>注销后，这个账号和它的全部数据（家人、问诊、病历照片、每日记录、膳食计划）会立即从服务器删除，不能恢复。</p>
      <form id="da" class="stack"><input name="password" type="password" placeholder="输入密码确认" autocomplete="current-password" required>
      <div class="row"><button class="btn danger">确认注销并删除全部数据</button><button type="button" class="btn plain" id="da-x">取消</button></div></form>`);
    $("#da-x").onclick = closeModal;
    $("#da").onsubmit = async (e) => { e.preventDefault();
      try { await api("/api/account/delete", { method: "POST", body: { password: e.target.password.value } });
        closeModal(); localStorage.removeItem(memberKey()); toast("账号已注销，数据已删除"); location.hash = "#/"; showLogin(); }
      catch (er) { toast(er.message); } };
  };
  const st1 = $("#olstart");
  if (st1) st1.onclick = async () => {
    try { await api("/api/mail/oauth/start", { method: "POST" }); await settingsPage();
      const poll = setInterval(async () => { const s = await api("/api/mail/status");
        if (!s.outlook || s.outlook.status !== "pending") { clearInterval(poll); settingsPage(); } }, 4000); }
    catch (er) { toast(er.message); }
  };
  const lo = $("#ollogout");
  if (lo) lo.onclick = async () => { await api("/api/mail/oauth/logout", { method: "POST" }); settingsPage(); };
  const reset = async (demo) => {
    if (!confirm(demo ? "确定清空你账号里的所有数据，并放回虚构的演示家庭？" : "确定清空你账号里的所有数据？清空后不能恢复。")) return;
    await api("/api/reset", { method: "POST", body: { seed_demo: demo } }); localStorage.removeItem(memberKey());
    toast(demo ? "已放回演示家庭" : "已清空，可以到“家族健康”添加孩子"); await init();
  };
  $("#reset-demo").onclick = () => reset(true);
  $("#reset-empty").onclick = () => reset(false);
}

init().catch(fail);
