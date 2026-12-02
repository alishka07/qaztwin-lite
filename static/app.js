"use strict";
/* QazTwin Lite — single-page UI. Talks only to the REST API of app/main.py. */

const S = {
  meta: null, list: [], entId: null, ent: null, an: null, tab: "overview", charts: {}, es: null,
  live: { state: null, level: "idle", impact: null, lastNode: null, sim: false },
  wi: { params: null, timer: null, res: null },
  chainDraft: null, extraction: null,
};

const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const nf = (x, d = 0) => (x == null || Number.isNaN(Number(x)) ? "—" : Number(x).toLocaleString("ru-RU", { maximumFractionDigits: d }));
const kzt = (x, d = 0) => (x == null ? "—" : `${nf(x, d)} ₸`);
const pct = (x, d = 1) => (x == null ? "—" : `${nf(x * 100, d)}%`);
const signed = (x, fmt) => (x == null ? "—" : (x > 0 ? "+" : x < 0 ? "−" : "") + fmt(Math.abs(x)));

const FIELD_NAMES = {
  "product.price": "цена продукции", "product.material_cost": "сырьё на единицу продукции",
  "tariff.day_rate": "дневной тариф ЭЭ", "staff.payroll_total": "ФОТ с налогами",
};
const fieldName = (f) => FIELD_NAMES[f] || f;

async function api(path, opts = {}) {
  const o = { ...opts };
  if (o.json !== undefined) {
    o.method = o.method || "POST";
    o.headers = { "Content-Type": "application/json" };
    o.body = JSON.stringify(o.json);
    delete o.json;
  }
  const r = await fetch(path, o);
  let data = null;
  try { data = await r.json(); } catch { /* empty body */ }
  if (r.status === 401 && !path.startsWith("/api/auth/")) {
    showLogin("Сессия истекла — войдите снова.");
  }
  if (!r.ok) {
    const d = data && data.detail;
    let msg = `Ошибка ${r.status}`;
    if (typeof d === "string") msg = d;
    else if (d && d.message) msg = d.message + (d.missing ? ": " + d.missing.map(fieldName).join(", ") : "");
    const err = new Error(msg);
    err.status = r.status;
    throw err;
  }
  return data;
}

function toast(msg, kind = "") {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  const box = $("#toasts");
  box.appendChild(el);
  while (box.children.length > 3) box.firstElementChild.remove(); // never cover the screen
  setTimeout(() => el.remove(), kind === "alarm" ? 7000 : 4500);
}

function destroyCharts() {
  Object.values(S.charts).forEach((c) => c.destroy());
  S.charts = {};
}

function chart(id, cfg) {
  const el = document.getElementById(id);
  if (!el || !window.Chart) return null;
  if (S.charts[id]) S.charts[id].destroy();
  S.charts[id] = new Chart(el, cfg);
  return S.charts[id];
}

/* design tokens (design/MASTER.md) shared with Chart.js */
const tok = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const C = {};
function chartTheme() {
  Object.assign(C, { accent: tok("--accent"), ok: tok("--ok"), warn: tok("--warn"), bad: tok("--bad"),
    neutral: tok("--neutral"), ink: tok("--ink"), ink2: tok("--ink-2"), line: tok("--line"),
    accentBar: "rgba(244, 244, 245, .22)" });
  if (!window.Chart) return;
  Chart.defaults.color = C.ink2;
  Chart.defaults.borderColor = C.line;
  Chart.defaults.font.family = tok("--font") || "system-ui";
  Chart.defaults.plugins.legend.labels.boxWidth = 12;
  Object.assign(Chart.defaults.plugins.tooltip, { backgroundColor: tok("--surface-3"), borderColor: tok("--line-strong"),
    borderWidth: 1, titleColor: C.ink, bodyColor: C.ink });
}

const getPath = (obj, path) => path.split(".").reduce((o, k) => (o == null ? undefined : o[k]), obj);
function setPath(obj, path, val) {
  const ks = path.split(".");
  let o = obj;
  ks.slice(0, -1).forEach((k) => { o[k] = o[k] ?? {}; o = o[k]; });
  o[ks[ks.length - 1]] = val;
}

/* ------------------------------------------------------------------ boot */

async function init() {
  chartTheme();
  S.meta = await api("/api/meta");
  $("#newIndustry").innerHTML = Object.entries(S.meta.industries).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("");
  $$("#tabs button").forEach((b) => { b.onclick = () => switchTab(b.dataset.tab); });
  $("#entSelect").onchange = (e) => selectEnt(e.target.value);
  $("#btnNewEnt").onclick = () => $("#dlgNew").showModal();
  $("#dlgNew").addEventListener("close", onCreateClose);
  $("#btnResetDemo").onclick = resetDemo;
  let acc = null;
  try { acc = await api("/api/auth/me"); } catch { /* not logged in */ }
  if (acc) await start(acc);
  else showLogin();
}

/* ------------------------------------------------------------------ company account */

function showLogin(message = "") {
  if (S.es) { S.es.close(); S.es = null; }
  S.acc = null;
  S.ent = null;
  S.an = null;
  destroyCharts();
  document.body.classList.add("logged-out");
  const m = S.meta || {};
  $("#view").innerHTML = `
    <div class="auth-hero"><div class="auth-brand">qaztwin <span>lite</span></div><h1>Цифровой двойник производства за 15 минут</h1>
      <p>Без датчиков и SCADA: профиль, цепочка и сменный журнал Excel → потери в ₸, план оптимизации и симулятор «Что если?».
      Когда бизнес растёт — Pro-режим с IoT, камерами и 1С.</p></div>
    ${message ? `<div class="notice" style="max-width:740px;margin:0 auto 14px">${esc(message)}</div>` : ""}
    <div class="auth-wrap">
      <div class="card">
        <h2>Вход в аккаунт компании</h2>
        <form id="fLogin">
          <label>Логин<input name="login" autocomplete="username" required></label>
          <label>Пароль<input name="password" type="password" autocomplete="current-password" required></label>
          <div class="err" id="loginErr"></div>
          <button class="btn primary">Войти</button>
        </form>
        <div class="demo-box">
          <button class="btn big" id="btnDemoLogin" style="width:100%">Демо-вход для жюри</button>
          <p class="small muted">Логин <b class="mono">${esc(m.demo_login || "demo")}</b>, пароль <b class="mono">${esc(m.demo_password || "")}</b>.
          В аккаунте уже загружен дата-пак Astana Hub: АстанаБетонПром, металлоцех, мельница.</p>
        </div>
      </div>
      <div class="card">
        <h2>Регистрация компании</h2>
        <form id="fReg">
          <label>Название компании<input name="company" required minlength="2" placeholder="ТОО «Моё производство»"></label>
          <label>Логин (латиница, цифры, @ . _ -)<input name="login" autocomplete="username" required minlength="3"></label>
          <label>Пароль (от 6 символов)<input name="password" type="password" autocomplete="new-password" required minlength="6"></label>
          <div class="err" id="regErr"></div>
          <button class="btn primary">Создать аккаунт</button>
        </form>
        <p class="small muted">Данные каждой компании видны только ей. После регистрации создайте предприятие или загрузите дата-пак.</p>
      </div>
    </div>`;
  const submit = (formId, errId, url) => {
    $(formId).onsubmit = async (e) => {
      e.preventDefault();
      const fd = Object.fromEntries(new FormData(e.target));
      $(errId).textContent = "";
      try {
        const acc = await api(url, { json: fd });
        await start(acc);
      } catch (err) { $(errId).textContent = err.message; }
    };
  };
  submit("#fLogin", "#loginErr", "/api/auth/login");
  submit("#fReg", "#regErr", "/api/auth/register");
  $("#btnDemoLogin").onclick = async () => {
    try { await start(await api("/api/auth/login", { json: { login: m.demo_login, password: m.demo_password } })); }
    catch (err) { $("#loginErr").textContent = err.message; }
  };
}

async function start(acc) {
  S.acc = acc;
  document.body.classList.remove("logged-out");
  $("#account").innerHTML = `<span class="who" title="${esc(acc.login)}">${esc(acc.company)}</span><button class="btn sm" id="btnLogout">Выйти</button>`;
  $("#btnLogout").onclick = async () => {
    await api("/api/auth/logout", { method: "POST" });
    history.replaceState(null, "", "/");
    showLogin();
  };
  S.entId = null;
  await loadList();
  const [hashId, hashTab] = location.hash.slice(1).split("/");
  if (hashTab && ["overview", "profile", "chain", "data", "analysis", "whatif", "live"].includes(hashTab)) S.tab = hashTab;
  const id = S.list.find((e) => e.id === hashId) ? hashId : (S.list.find((e) => e.id === S.meta.reference_id) || S.list[0] || {}).id;
  if (id) await selectEnt(id);
  else render();
}

async function loadList() {
  S.list = await api("/api/enterprises");
  $("#entSelect").innerHTML = S.list.map((e) => `<option value="${e.id}">${esc(e.name)} — ${esc(e.industry_name || "")}</option>`).join("");
  if (S.entId) $("#entSelect").value = S.entId;
}

async function selectEnt(id) {
  S.entId = id;
  $("#entSelect").value = id;
  S.wi = { params: null, timer: null, res: null };
  S.chainDraft = null;
  S.extraction = null;
  S.live = { state: null, level: "idle", impact: null, lastNode: null, sim: false };
  await refresh();
  connectStream();
}

async function refresh() {
  const [ent, an] = await Promise.all([api(`/api/enterprises/${S.entId}`), api(`/api/enterprises/${S.entId}/analysis`)]);
  S.ent = ent;
  S.an = an;
  render();
}

function switchTab(t) {
  S.tab = t;
  history.replaceState(null, "", `#${S.entId}/${t}`);
  render();
}

function render() {
  destroyCharts();
  $$("#tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === S.tab));
  const active = $(`#tabs button[data-tab="${S.tab}"]`);
  $("#pageTitle").textContent = active ? active.textContent : "";
  const v = $("#view");
  if (!S.ent) {
    v.innerHTML = `<div class="card empty"><h2>В аккаунте пока нет предприятий</h2>
      <p class="muted">Создайте своё предприятие и заполните его вручную или загрузите дата-пак Astana Hub с эталонным заводом ЖБИ.</p>
      <div class="row"><button class="btn primary big" id="btnEmptyNew">＋ Новое предприятие</button>
      <button class="btn big" id="btnEmptyPack">Загрузить дата-пак Astana Hub</button></div></div>`;
    $("#btnEmptyNew").onclick = () => $("#dlgNew").showModal();
    $("#btnEmptyPack").onclick = () => resetDemo(true);
    updatePill();
    return;
  }
  const views = { overview: renderOverview, profile: renderProfile, chain: renderChain, data: renderData,
    analysis: renderAnalysis, whatif: renderWhatIf, live: renderLive };
  try {
    views[S.tab](v);
  } catch (e) {
    console.error(e);
    v.innerHTML = `<div class="notice bad">Ошибка отображения: ${esc(e.message)}</div>`;
  }
  updatePill();
}

async function onCreateClose() {
  const dlg = $("#dlgNew");
  if (dlg.returnValue !== "ok") return;
  const fd = new FormData($("#formNew"));
  try {
    const ent = await api("/api/enterprises", { json: { name: fd.get("name"), industry: fd.get("industry") } });
    $("#formNew").reset();
    await loadList();
    S.tab = "profile";
    await selectEnt(ent.id);
    toast("Предприятие создано. Заполните профиль, цепочку и загрузите журнал.", "ok");
  } catch (e) { toast(e.message, "err"); }
}

async function resetDemo(noConfirm = false) {
  if (noConfirm !== true && !confirm("Загрузить предприятия дата-пака Astana Hub заново? Изменения в них будут потеряны.")) return;
  try {
    const r = await api("/api/demo/reset", { method: "POST" });
    await loadList();
    await selectEnt(r.enterprises[0]);
    toast(r.message, "ok");
  } catch (e) { toast(e.message, "err"); }
}

/* ------------------------------------------------------------------ shared pieces */

function kpi(label, value, sub = "", cls = "") {
  return `<div class="kpi"><div class="label">${esc(label)}</div><div class="value ${cls}">${value}</div><div class="sub muted">${sub}</div></div>`;
}

function missingNotice() {
  const m = S.an.missing_inputs || [];
  if (!m.length) return "";
  return `<div class="notice" style="margin-bottom:14px">Для расчёта потерь и экономики в ₸ заполните в профиле: <b>${m.map(fieldName).map(esc).join(", ")}</b>.
    Физические показатели (выпуск, брак, энергоёмкость, простои) уже посчитаны. <button class="btn sm" onclick="switchTab('profile')">Открыть профиль</button></div>`;
}

const RAW_LABEL = { concrete_jbi: "Сырьё: цемент, песок, отсев, пигмент", metal_fabrication: "Металлопрокат", flour_mill: "Зерно", custom: "Сырьё" };
const OUT_LABEL = { concrete_jbi: "Склад плитки / отгрузка", metal_fabrication: "Склад металлоконструкций", flour_mill: "Склад муки и отрубей", custom: "Склад / отгрузка" };

function chainHTML() {
  const ent = S.ent;
  const nm = Object.fromEntries((S.an?.nodes || []).map((n) => [n.id, n]));
  const liveNodes = S.live.state?.nodes || {};
  const parts = [`<div class="cnode endpoint"><div class="idx">Вход</div><div class="name">${esc(RAW_LABEL[ent.industry] || "Сырьё")}</div></div>`];
  ent.nodes.forEach((n, i) => {
    const m = nm[n.id] || {};
    const lv = liveNodes[n.id];
    const alarm = lv && (lv.active_alarms || []).some((a) => a.severity === "critical" || a.severity === "high");
    const u = m.utilization;
    const meta = [];
    if (n.power_kw) meta.push(`${nf(n.power_kw, 1)} кВт`);
    if (n.capacity_per_hour) meta.push(`${nf(n.capacity_per_hour, 2)} ${esc(n.capacity_unit)}`);
    if (n.kind === "batch" && n.cycles_per_day) meta.push(`${nf(n.cycles_per_day)} цикл. × ${nf(n.cycle_hours, 1)} ч`);
    const mh = m.motohours;
    const mhBar = mh ? `<div class="meta">Моточасы ${nf(mh.motohours)} / ${nf(mh.interval)}</div>
      <div class="bar ${mh.status === "critical" ? "crit" : mh.status === "warning" ? "hot" : ""}"><span style="width:${Math.min(100, ((mh.interval - mh.remaining_h) / mh.interval) * 100)}%"></span></div>` : "";
    const last = lv && lv.last ? lv.last.metrics : null;
    const liveTxt = last ? `<div class="meta">${["temperature_c", "vibration_mm_s", "throughput_per_hour"].filter((k) => last[k] != null)
      .map((k) => `${{ temperature_c: "t", vibration_mm_s: "вибр.", throughput_per_hour: "темп" }[k]} ${nf(last[k], 1)}`).join(" · ")}</div>` : "";
    parts.push(`<div class="arrow">→</div>
      <div class="cnode ${m.is_bottleneck ? "bottleneck" : ""} ${alarm ? "alarm" : ""}" data-node="${esc(n.id)}">
        <div class="idx">Узел #${i + 1}${n.kind === "batch" ? " · цикличный" : ""}</div>
        <div class="name">${esc(n.name)}</div>
        <div class="meta">${meta.join(" · ") || "параметры не заданы"}</div>
        ${u != null ? `<div class="meta">Загрузка ${pct(u, 0)}</div><div class="bar ${u > 0.8 ? "hot" : ""}"><span style="width:${Math.min(100, u * 100)}%"></span></div>` : ""}
        ${mhBar}${liveTxt}
        <div class="tags"><span class="badge ${n.mode}">${n.mode === "live" ? "● Live Stream" : "Manual Input"}</span>
          ${m.is_bottleneck ? '<span class="badge high">узкое место</span>' : ""}${alarm ? '<span class="badge bad">тревога</span>' : ""}</div>
      </div>`);
  });
  parts.push(`<div class="arrow">→</div><div class="cnode endpoint"><div class="idx">Выход</div><div class="name">${esc(OUT_LABEL[ent.industry] || "Склад")}</div></div>`);
  return `<div class="chain">${parts.join("")}</div>`;
}

function refreshChainDiagram() {
  const c = $(".chain");
  if (c) c.outerHTML = chainHTML();
}

function findingHTML(f, compact = false) {
  const loss = f.loss_kzt != null ? kzt(f.loss_kzt) : (f.missing && f.missing.length ? `<span class="small muted">нужно: ${f.missing.map(fieldName).map(esc).join(", ")}</span>` : "");
  return `<div class="finding ${f.severity}">
    <div class="head"><span class="badge ${f.severity}">${{ critical: "критично", high: "высокий", medium: "средний", info: "инфо" }[f.severity] || f.severity}</span>
      <div class="title">${esc(f.title)}</div><div class="loss">${loss}${f.loss_kzt != null && f.included_in_total ? '<span class="small muted"> /мес</span>' : ""}</div></div>
    ${!f.included_in_total && f.loss_kzt != null ? '<div class="small muted">справочно — в месячный итог не входит</div>' : ""}
    ${compact ? "" : `<div class="formula mono">${esc(f.formula)}</div>
    ${f.evidence && f.evidence.length ? `<ul>${f.evidence.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
    ${f.projection ? `<div class="proj">${esc(f.projection.label)}: <b>${kzt(f.projection.value)}</b> <span class="mono">(${esc(f.projection.formula)})</span></div>` : ""}`}
    <div class="rec small"><b>Что делать:</b> ${esc(f.recommendation)}</div>
  </div>`;
}

/* ------------------------------------------------------------------ overview */

function renderOverview(v) {
  const an = S.an;
  const e = an.economics;
  const p = an.production;
  const unit = esc(an.enterprise.unit);
  const ref = an.reference_check;
  const refTotal = ref ? ref.rows.find((r) => r.key === "total") : null;
  const top = an.findings.filter((f) => f.severity !== "info").slice(0, 4);
  const bench = (name) => {
    const b = an.benchmarks.find((x) => x.metric === name);
    return b ? `норма ${nf(b.benchmark, 1)}${esc(b.unit)}` : "";
  };
  v.innerHTML = `
    ${missingNotice()}
    <div class="hero">
      <div>
        <div class="muted">Измеримые потери в месяц</div>
        <div class="big">${an.total_loss_kzt ? kzt(an.total_loss_kzt) : "—"}</div>
        <div class="muted small">${an.findings.filter((f) => f.included_in_total && f.loss_kzt).length} статьи потерь · журнал ${esc(an.period.from || "—")} — ${esc(an.period.to || "—")} (${an.period.days} дн)</div>
      </div>
      <div class="spacer"></div>
      ${ref ? `<div><span class="badge">${ref.passed ? "✓ Совпадает с эталоном (лист 5, допуск ±5%)" : "✗ Есть расхождение с эталоном"}</span>
        <div class="small muted" style="margin-top:6px">двойник: ${kzt(refTotal?.ours)} · эталон: ${kzt(refTotal?.reference)}</div></div>` : ""}
      ${an.plan_economics && e && e.ok ? `<div><div class="muted small">План оптимизации добавит</div>
        <div class="gain">${signed(an.plan_economics.profit - e.profit, kzt)}/мес</div>
        <div class="muted small">к прибыли (сценарий в «Что если?»)</div></div>` : ""}
    </div>
    <div class="grid g6 section">
      ${kpi("Выпуск (факт)", `${nf(p.fact, 1)} ${unit}`, an.period.days ? `${nf(p.fact / an.period.days, 1)} ${unit}/сут` : "")}
      ${kpi("Доля брака", p.defect_rate != null ? pct(p.defect_rate, 2) : "—", bench("Доля брака (месяц)"))}
      ${kpi("Энергоёмкость", an.energy ? nf(an.energy.value, 2) : "—", an.energy ? `${esc(an.energy.unit)} · бенчмарк ${nf(an.energy.benchmark, 2)}` : "нет данных")}
      ${kpi("OEE узкого места", an.oee && an.oee.oee != null ? pct(an.oee.oee) : "—", an.oee && an.oee.target ? `цель ${pct(an.oee.target, 0)}` : "")}
      ${kpi("Себестоимость", e && e.ok ? kzt(e.unit_cost) : "—", e && e.ok ? `за ${unit} · цена ${kzt(e.params.price)}` : "заполните профиль")}
      ${kpi("Прибыль", e && e.ok ? kzt(e.profit) : "—", e && e.ok ? `маржа ${nf(e.margin_pct, 1)}% · безубыточность ${nf(e.break_even_units)} ${unit}` : "")}
    </div>
    <div class="card section">
      <div class="row between"><h3>Производственная цепочка</h3><button class="btn sm" onclick="switchTab('chain')">Редактировать</button></div>
      ${chainHTML()}
    </div>
    <div class="grid g2 section">
      <div class="card">
        <div class="row between"><h3>Главные потери и что делать</h3><button class="btn sm" onclick="switchTab('analysis')">Подробно</button></div>
        ${top.length ? top.map((f) => findingHTML(f, true)).join("") : '<p class="muted">Потерь не найдено — загрузите сменный журнал во вкладке «Данные».</p>'}
      </div>
      <div class="card"><h3>Выпуск и брак по дням</h3><div class="chart-box"><canvas id="chDaily"></canvas></div></div>
    </div>`;
  drawDaily("chDaily");
}

function drawDaily(id) {
  const d = S.an.daily || [];
  if (!d.length) return;
  const norm = S.ent.product.defect_norm;
  const hasDefect = d.some((x) => x.defect);
  const datasets = [{ type: "bar", label: `Выпуск, ${S.an.enterprise.unit}`, data: d.map((x) => x.output), backgroundColor: C.accentBar, yAxisID: "y" }];
  if (hasDefect) {
    datasets.push({ type: "line", label: "Доля брака, %", data: d.map((x) => (x.output ? (x.defect / x.output) * 100 : null)), borderColor: C.bad, backgroundColor: C.bad, yAxisID: "y1", tension: 0.2, pointRadius: 2 });
    if (norm != null) datasets.push({ type: "line", label: "Норма брака", data: d.map(() => norm * 100), borderColor: C.ok, borderDash: [6, 4], pointRadius: 0, yAxisID: "y1" });
  }
  chart(id, {
    data: { labels: d.map((x) => x.date.slice(5)), datasets },
    options: { maintainAspectRatio: false, interaction: { mode: "index", intersect: false },
      scales: { y: { beginAtZero: true, title: { display: true, text: S.an.enterprise.unit } },
        y1: { display: hasDefect, position: "right", beginAtZero: true, grid: { drawOnChartArea: false }, title: { display: true, text: "%" } } } },
  });
}

/* ------------------------------------------------------------------ profile */

const PROFILE = [
  ["Компания", [["name", "Название", "text"], ["industry", "Отрасль", "industry"]]],
  ["График работы", [["schedule.shifts_per_day", "Смен в сутки", "int", 1, 3], ["schedule.shift_hours", "Длительность смены, ч", "num", 1, 24],
    ["schedule.first_shift_start", "Начало 1-й смены, ч (0–23)", "num", 0, 23.99], ["schedule.working_days", "Рабочих дней в месяце", "int", 1, 31]]],
  ["Тарифы на электроэнергию", [["tariff.day_rate", "Дневной тариф, ₸/кВт·ч", "num", 0], ["tariff.night_rate", "Ночной тариф, ₸/кВт·ч", "num", 0],
    ["tariff.night_start", "Ночная зона с, ч", "num", 0, 23.99], ["tariff.night_end", "Ночная зона до, ч", "num", 0, 23.99]]],
  ["Продукция и сырьё", [["product.name", "Продукция", "text"], ["product.unit", "Единица выпуска", "text"], ["product.price", "Цена без НДС, ₸/ед.", "num", 0],
    ["product.material_cost", "Сырьё на единицу, ₸", "num", 0], ["product.nominal_output_per_day", "Номинальный выпуск в сутки", "num", 0],
    ["product.planned_unit_cost", "Плановая себестоимость, ₸/ед.", "num", 0], ["product.defect_norm", "Норма брака, %", "pct", 0, 100]]],
  ["Персонал и постоянные расходы", [["staff.headcount", "Персонал, чел.", "int", 0], ["staff.avg_salary", "Средний оклад, ₸/мес", "num", 0],
    ["staff.payroll_total", "ФОТ с налогами, ₸/мес", "num", 0], ["other_fixed_costs", "Прочие постоянные, ₸/мес (пусто — калибровка по плановой себестоимости)", "num", 0],
    ["repair_cost", "Стоимость внепланового ремонта, ₸", "num", 0]]],
];

function inputHTML(path, label, type, min, max, value) {
  let v = value;
  if (type === "pct" && v != null) v = +(v * 100).toFixed(4);
  if (type === "industry") {
    return `<label>${esc(label)}<select data-path="${path}" data-type="text">${Object.entries(S.meta.industries)
      .map(([k, n]) => `<option value="${k}" ${k === value ? "selected" : ""}>${esc(n)}</option>`).join("")}</select></label>`;
  }
  const isNum = type !== "text";
  return `<label>${esc(label)}<input data-path="${path}" data-type="${type}" ${isNum ? `type="number" step="any"` : ""}
    ${min != null ? `data-min="${min}"` : ""} ${max != null ? `data-max="${max}"` : ""} value="${v == null ? "" : esc(v)}"></label>`;
}

function readInput(el) {
  const t = el.dataset.type;
  const raw = el.value.trim();
  el.classList.remove("invalid");
  if (t === "text") return { ok: true, value: raw };
  if (raw === "") return { ok: true, value: null };
  const n = Number(raw.replace(",", "."));
  const min = el.dataset.min != null ? Number(el.dataset.min) : null;
  const max = el.dataset.max != null ? Number(el.dataset.max) : null;
  if (!Number.isFinite(n) || (min != null && n < min) || (max != null && n > max) || (t === "int" && !Number.isInteger(n))) {
    el.classList.add("invalid");
    return { ok: false };
  }
  return { ok: true, value: t === "pct" ? n / 100 : n };
}

function renderProfile(v) {
  v.innerHTML = `
    ${missingNotice()}
    <div class="card"><div class="row between"><h2>Профиль предприятия</h2><div class="row">
      <button class="btn danger" id="btnDelEnt">Удалить предприятие</button>
      <button class="btn primary" id="btnSaveProfile">Сохранить</button></div></div>
      <p class="muted small">Ручной ввод за 15 минут: эти параметры вместе с цепочкой и сменным журналом — всё, что нужно двойнику. Пустое поле — «не задано».</p>
      ${PROFILE.map(([title, fields]) => `<fieldset><legend>${esc(title)}</legend><div class="form-grid">
        ${fields.map(([p, l, t, mn, mx]) => inputHTML(p, l, t, mn, mx, getPath(S.ent, p))).join("")}</div></fieldset>`).join("")}
    </div>`;
  $("#btnSaveProfile").onclick = saveProfile;
  $("#btnDelEnt").onclick = deleteEnt;
}

async function saveProfile() {
  const body = structuredClone(S.ent);
  let bad = 0;
  $$("#view [data-path]").forEach((el) => {
    const r = readInput(el);
    if (!r.ok) bad++;
    else setPath(body, el.dataset.path, r.value);
  });
  if (bad) { toast(`Проверьте выделенные поля (${bad}): число вне допустимого диапазона.`, "err"); return; }
  if (!body.name || body.name.length < 2) { toast("Укажите название предприятия.", "err"); return; }
  try {
    await api(`/api/enterprises/${S.entId}`, { method: "PUT", json: body });
    await loadList();
    await refresh();
    toast("Профиль сохранён, расчёты обновлены.", "ok");
  } catch (e) { toast(e.message, "err"); }
}

async function deleteEnt() {
  if (!confirm(`Удалить «${S.ent.name}» со всеми данными?`)) return;
  try {
    await api(`/api/enterprises/${S.entId}`, { method: "DELETE" });
    await loadList();
    S.ent = null;
    if (S.list[0]) await selectEnt(S.list[0].id);
    else render();
  } catch (e) { toast(e.message, "err"); }
}

/* ------------------------------------------------------------------ chain builder */

const NODE_MAIN = [["name", "Название", "text"], ["power_kw", "Мощность, кВт", "num", 0], ["capacity_per_hour", "Производительность в час", "num", 0],
  ["capacity_unit", "Ед. производительности (м²/ч, т/ч…)", "text"], ["units_per_product", "Ед. узла на 1 ед. продукции", "num", 0.000001]];
const NODE_MAINT = [["maintenance_interval_h", "Интервал ТО, моточасов", "num", 1], ["diagnostic_at_h", "Диагностика при, мч", "num", 1], ["motohours", "Наработка сейчас, мч", "num", 0]];
const NODE_BATCH = [["cycles_per_day", "Циклов в сутки", "num", 0], ["cycle_hours", "Длительность цикла, ч", "num", 0.1], ["cycle_kwh", "кВт·ч на цикл", "num", 0],
  ["units_per_cycle", "Продукции за цикл", "num", 0], ["idle_preheat_h_per_day", "Холостой прогрев, ч/сут", "num", 0]];
const NODE_TH = [["thresholds.max_temp_c", "Порог температуры, °C", "num"], ["thresholds.max_vib_mm_s", "Порог вибрации, мм/с", "num"], ["thresholds.min_throughput", "Мин. темп, ед./ч", "num"]];

function renderChain(v) {
  if (!S.chainDraft) S.chainDraft = structuredClone(S.ent.nodes);
  const d = S.chainDraft;
  v.innerHTML = `
    <div class="card"><h2>Конструктор цепочки</h2>${chainHTML()}
      <p class="muted small">Сырьё → узлы (цех/линия/машина) → склад. Порядок узлов = порядок технологического процесса. Рекомендуется 3–5 этапов.
      Узел в режиме <b>Live Stream</b> получает телеметрию через <span class="mono">POST /webhook</span> с <span class="mono">node_id</span> узла.</p>
    </div>
    <div class="card">
      <div class="row between"><h3>Узлы (${d.length})</h3>
        <div class="row"><button class="btn" id="btnAddNode">＋ Добавить узел</button><button class="btn ghost" id="btnUndoChain">Отменить изменения</button>
        <button class="btn primary" id="btnSaveChain">Сохранить цепочку</button></div></div>
      ${d.length < 3 ? '<div class="notice" style="margin:8px 0">В цепочке меньше 3 этапов — добавьте узлы, чтобы увидеть узкие места.</div>' : ""}
      <div id="nodeCards">${d.map((n, i) => nodeCardHTML(n, i, d.length)).join("")}</div>
    </div>`;
  $("#btnAddNode").onclick = () => {
    syncDraft();
    S.chainDraft.push({ id: `node-${Date.now().toString(36)}`, name: `Новый узел ${S.chainDraft.length + 1}`, kind: "process", power_kw: 0,
      capacity_unit: "", units_per_product: 1, mode: "manual", thresholds: {}, connector: { type: "none", endpoint: "", topic: "" }, cycle_starts: [] });
    renderChain(v);
  };
  $("#btnUndoChain").onclick = () => { S.chainDraft = null; renderChain(v); };
  $("#btnSaveChain").onclick = saveChain;
  $$("#nodeCards [data-act]").forEach((b) => {
    b.onclick = () => {
      syncDraft();
      const i = Number(b.dataset.i);
      const arr = S.chainDraft;
      if (b.dataset.act === "up" && i > 0) [arr[i - 1], arr[i]] = [arr[i], arr[i - 1]];
      if (b.dataset.act === "down" && i < arr.length - 1) [arr[i + 1], arr[i]] = [arr[i], arr[i + 1]];
      if (b.dataset.act === "del") {
        if (arr.length <= 1) { toast("В цепочке должен остаться хотя бы один узел.", "err"); return; }
        if (!confirm(`Удалить узел «${arr[i].name}»?`)) return;
        arr.splice(i, 1);
      }
      renderChain(v);
    };
  });
  $$("#nodeCards select[data-f='kind']").forEach((s) => { s.onchange = () => { syncDraft(); renderChain(v); }; });
}

function nodeCardHTML(n, i, total) {
  const field = ([p, l, t, mn, mx]) => inputHTML(`${i}.${p}`, l, t, mn, mx, getPath(n, p));
  const conn = n.connector || { type: "none" };
  return `<div class="node-card" data-i="${i}">
    <div class="nhead"><span class="n">#${i + 1}</span><b style="flex:1">${esc(n.name)}</b><span class="small muted mono">${esc(n.id)}</span>
      <button class="btn sm" data-act="up" data-i="${i}" ${i === 0 ? "disabled" : ""}>↑</button>
      <button class="btn sm" data-act="down" data-i="${i}" ${i === total - 1 ? "disabled" : ""}>↓</button>
      <button class="btn sm danger" data-act="del" data-i="${i}">Удалить</button></div>
    <div class="form-grid">
      ${field(NODE_MAIN[0])}
      <label>Тип узла<select data-path="${i}.kind" data-type="text" data-f="kind">
        <option value="process" ${n.kind === "process" ? "selected" : ""}>Поточный (линия, станок)</option>
        <option value="batch" ${n.kind === "batch" ? "selected" : ""}>Цикличный (камера, печь)</option></select></label>
      <label>Режим данных<select data-path="${i}.mode" data-type="text">
        <option value="manual" ${n.mode === "manual" ? "selected" : ""}>Manual Input (Lite)</option>
        <option value="live" ${n.mode === "live" ? "selected" : ""}>Live Stream (Pro)</option></select></label>
      ${NODE_MAIN.slice(1).map(field).join("")}
    </div>
    ${n.kind === "batch" ? `<h4>Циклы</h4><div class="form-grid">${NODE_BATCH.map(field).join("")}
      <label>Старты циклов, ч (через запятую)<input data-path="${i}.cycle_starts" data-type="list" value="${esc((n.cycle_starts || []).join(", "))}"></label></div>` : ""}
    <details><summary>ТО, пороги тревог и коннектор Pro</summary>
      <h4>Техобслуживание</h4><div class="form-grid">${NODE_MAINT.map(field).join("")}</div>
      <h4>Пороги тревог (Pro)</h4><div class="form-grid">${NODE_TH.map(field).join("")}</div>
      <h4>Коннектор потоковых данных</h4><div class="form-grid">
        <label>Тип<select data-path="${i}.connector.type" data-type="text">
          ${[["none", "не подключён"], ["rest", "REST / Webhook"], ["mqtt", "MQTT (ASKUE, датчики)"], ["rtsp", "RTSP-камера (CV)"], ["1c", "1С:Предприятие / ERP"]]
            .map(([k, l]) => `<option value="${k}" ${conn.type === k ? "selected" : ""}>${l}</option>`).join("")}</select></label>
        ${inputHTML(`${i}.connector.endpoint`, "Адрес (mqtt://, rtsp://, https://)", "text", null, null, conn.endpoint)}
        ${inputHTML(`${i}.connector.topic`, "Топик / поток / объект 1С", "text", null, null, conn.topic)}
      </div>
      ${n.passport ? `<p class="small muted">Паспорт применён: ${esc(n.passport.model || "")} ${esc(n.passport.manufacturer || "")}</p>` : ""}
      ${n.notes ? `<p class="small muted">Примечание: ${esc(n.notes)}</p>` : ""}
    </details>
  </div>`;
}

function syncDraft() {
  let bad = 0;
  $$("#nodeCards [data-path]").forEach((el) => {
    const [idx, ...rest] = el.dataset.path.split(".");
    const node = S.chainDraft[Number(idx)];
    if (!node) return;
    const path = rest.join(".");
    if (el.dataset.type === "list") {
      const vals = el.value.split(/[;,\s]+/).filter(Boolean).map(Number);
      if (vals.some((x) => !Number.isFinite(x) || x < 0 || x >= 24)) { el.classList.add("invalid"); bad++; return; }
      node.cycle_starts = vals;
      return;
    }
    const r = readInput(el);
    if (!r.ok) { bad++; return; }
    setPath(node, path, r.value);
  });
  return bad;
}

async function saveChain() {
  const bad = syncDraft();
  if (bad) { toast(`Проверьте выделенные поля (${bad}).`, "err"); return; }
  if (S.chainDraft.some((n) => !n.name)) { toast("У каждого узла должно быть название.", "err"); return; }
  S.chainDraft.forEach((n) => { if (n.units_per_product == null) n.units_per_product = 1; if (n.power_kw == null) n.power_kw = 0; if (n.idle_preheat_h_per_day == null) n.idle_preheat_h_per_day = 0; });
  try {
    await api(`/api/enterprises/${S.entId}`, { method: "PUT", json: { ...S.ent, nodes: S.chainDraft } });
    S.chainDraft = null;
    await refresh();
    toast("Цепочка сохранена, расчёты обновлены.", "ok");
  } catch (e) { toast(e.message, "err"); }
}

/* ------------------------------------------------------------------ data */

function renderData(v) {
  const ent = S.ent;
  const log = ent.log || [];
  const nodeLevel = log.some((r) => r.node_id);
  const norm = ent.product.defect_norm;
  const anomalyDays = new Set();
  (S.an.anomalies || []).forEach((a) => { if (a.metric === "defect_rate" || a.metric === "yield" || a.metric === "kwh_per_unit") anomalyDays.add(a.date_from); });
  const rows = log.slice(0, 200).map((r) => {
    const rate = r.fact && r.defect != null ? r.defect / r.fact : null;
    const hl = rate != null && norm != null && rate > norm * 1.5;
    const node = r.node_id ? (ent.nodes.find((n) => n.id === r.node_id) || {}).name || r.node_id : "";
    return `<tr class="${hl ? "hl" : ""}"><td class="nowrap">${esc(r.date)}</td><td>${r.shift != null ? `Смена ${r.shift}` : esc(node)}</td>
      <td class="num">${nf(r.plan, 1)}</td><td class="num">${nf(r.fact, 2)}</td><td class="num">${nf(r.defect, 3)}</td><td class="num">${rate != null ? pct(rate, 2) : "—"}</td>
      <td class="num">${nf(r.energy_kwh, 1)}</td><td class="num">${r.input_qty != null ? nf(r.input_qty, 1) : nf(r.idle_h, 2)}</td>
      <td class="num">${r.motohours != null ? nf(r.motohours) : r.downtime_h != null ? nf(r.downtime_h, 1) : "—"}</td><td class="small">${esc(r.note)}</td></tr>`;
  }).join("");
  v.innerHTML = `
    <div class="grid g2">
      <div class="card">
        <h3>Импорт Excel / CSV</h3>
        <p class="muted small">Сменные журналы, параметры предприятия, весь дата-пак или отдельные листы (.xlsx / .csv, разделитель «;» или «,»). Таблица распознаётся по заголовкам, строки «ИТОГО» пропускаются, доля брака в % переводится в доли.</p>
        <div class="row" style="margin-bottom:8px">
          <label class="row" style="flex-direction:row;gap:6px"><input type="radio" name="impMode" value="into" checked> в «${esc(ent.name)}»</label>
          <label class="row" style="flex-direction:row;gap:6px"><input type="radio" name="impMode" value="new"> как новое предприятие (по названию в файле)</label>
        </div>
        <div class="drop" id="dropXls">Перетащите файл сюда или нажмите, чтобы выбрать<br><span class="small muted">.xlsx, .csv</span></div>
        <input type="file" id="fileXls" accept=".xlsx,.xlsm,.csv,.txt" hidden>
        <ul class="msgs" id="impMsgs"></ul>
      </div>
      <div class="card">
        <h3>Паспорта оборудования и счета (PDF / скан) — OCR + LLM</h3>
        ${S.meta.ai.configured ? `<div class="notice ok">LLM подключён (${esc(S.meta.ai.model || "")}).</div>` :
          `<div class="notice info">LLM ещё не подключён: извлечение заработает после подключения Claude API в <span class="mono">app/ai/llm.py</span>. Остальной портал работает без него.</div>`}
        <div class="row" style="margin-top:10px">
          <label style="flex:1">Узел цепочки<select id="docNode"><option value="">— определить автоматически —</option>
            ${ent.nodes.map((n) => `<option value="${esc(n.id)}">${esc(n.name)}</option>`).join("")}</select></label>
          <label style="flex:1">Файл<input type="file" id="fileDoc" accept=".pdf,.png,.jpg,.jpeg,.webp"></label>
          <button class="btn primary" id="btnExtract" style="align-self:flex-end">Извлечь параметры</button>
        </div>
        <div id="docResult"></div>
      </div>
    </div>
    <div class="card section">
      <div class="row between"><h3>${nodeLevel ? "Журнал участков" : "Сменный журнал"} (${log.length} записей)</h3>
        <span class="small muted">${(ent.sources || []).map((s) => esc(s.file)).join(", ")}</span></div>
      ${log.length ? `<div class="table-wrap"><table><thead><tr><th>Дата</th><th>${nodeLevel ? "Участок / линия" : "Смена"}</th><th class="num">План</th><th class="num">Факт</th>
        <th class="num">Брак</th><th class="num">Доля брака</th><th class="num">ЭЭ, кВт·ч</th><th class="num">${log.some((r) => r.input_qty != null) ? "Сырьё на вход" : "Хол. прогрев, ч"}</th>
        <th class="num">${log.some((r) => r.motohours != null) ? "Моточасы" : "Простой, ч"}</th><th>Замечания</th></tr></thead><tbody>${rows}</tbody></table></div>` :
        '<p class="muted">Журнал не загружен.</p>'}
    </div>`;
  const drop = $("#dropXls");
  const fi = $("#fileXls");
  drop.onclick = () => fi.click();
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
  drop.ondragleave = () => drop.classList.remove("over");
  drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("over"); if (e.dataTransfer.files[0]) uploadTable(e.dataTransfer.files[0]); };
  fi.onchange = () => { if (fi.files[0]) uploadTable(fi.files[0]); fi.value = ""; };
  $("#btnExtract").onclick = extractDoc;
  if (S.extraction) showExtraction();
}

async function uploadTable(file) {
  const mode = ($("input[name=impMode]:checked") || {}).value || "into";
  const fd = new FormData();
  fd.append("file", file);
  const box = $("#impMsgs");
  box.innerHTML = "<li>Загрузка…</li>";
  try {
    const url = mode === "new" ? "/api/import" : `/api/enterprises/${S.entId}/import`;
    const r = await api(url, { method: "POST", body: fd });
    box.innerHTML = r.messages.map((m) => `<li>${esc(m)}</li>`).join("");
    await loadList();
    if (mode === "new" && r.enterprises.length) {
      await selectEnt(r.enterprises[0].id);
      toast(`Импортировано предприятий: ${r.enterprises.length}`, "ok");
    } else {
      await refresh();
      toast("Данные импортированы, расчёты обновлены.", "ok");
    }
    const b2 = $("#impMsgs");
    if (b2) b2.innerHTML = r.messages.map((m) => `<li>${esc(m)}</li>`).join("");
  } catch (e) {
    box.innerHTML = `<li style="color:var(--bad)">${esc(e.message)}</li>`;
    toast(e.message, "err");
  }
}

const EXTRACT_FIELDS = [["doc_type", "Тип документа"], ["model", "Модель"], ["manufacturer", "Производитель"], ["equipment_type", "Оборудование"],
  ["power_kw", "Мощность, кВт"], ["capacity_per_hour", "Производительность"], ["capacity_unit", "Ед. производительности"],
  ["maintenance_interval_h", "Интервал ТО, мч"], ["diagnostic_at_h", "Диагностика, мч"], ["max_temp_c", "Порог t, °C"],
  ["max_vib_mm_s", "Порог вибрации, мм/с"], ["min_throughput", "Мин. темп"], ["cycle_hours", "Цикл, ч"], ["cycle_kwh", "кВт·ч/цикл"],
  ["day_rate", "Дневной тариф"], ["night_rate", "Ночной тариф"], ["night_start", "Ночь с, ч"], ["night_end", "Ночь до, ч"]];

async function extractDoc() {
  const f = $("#fileDoc").files[0];
  const out = $("#docResult");
  if (!f) { toast("Выберите PDF или изображение паспорта/счёта.", "err"); return; }
  const fd = new FormData();
  fd.append("file", f);
  if ($("#docNode").value) fd.append("node_id", $("#docNode").value);
  out.innerHTML = '<p class="muted">Распознавание…</p>';
  try {
    S.extraction = await api(`/api/enterprises/${S.entId}/documents`, { method: "POST", body: fd });
    showExtraction();
  } catch (e) {
    out.innerHTML = `<div class="notice ${e.status === 501 ? "info" : "bad"}" style="margin-top:10px">${esc(e.message)}</div>`;
  }
}

function showExtraction() {
  const ex = S.extraction.extraction;
  const out = $("#docResult");
  out.innerHTML = `<h4>Извлечено — проверьте и исправьте перед применением</h4>
    <div class="form-grid">${EXTRACT_FIELDS.filter(([k]) => ex[k] != null && ex[k] !== "").map(([k, l]) =>
      `<label>${esc(l)}<input data-ex="${k}" value="${esc(ex[k])}"></label>`).join("")}</div>
    ${ex.notes && ex.notes.length ? `<ul class="small">${ex.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>` : ""}
    <div class="row" style="margin-top:8px"><label>Применить к узлу<select id="exNode">${S.ent.nodes.map((n) =>
      `<option value="${esc(n.id)}" ${n.id === S.extraction.suggested_node_id ? "selected" : ""}>${esc(n.name)}</option>`).join("")}</select></label>
      <button class="btn primary" id="btnApplyEx" style="align-self:flex-end">Применить</button></div>`;
  $("#btnApplyEx").onclick = async () => {
    const data = { ...ex };
    $$("[data-ex]").forEach((el) => {
      const k = el.dataset.ex;
      const num = Number(el.value.replace(",", "."));
      data[k] = typeof ex[k] === "number" ? (Number.isFinite(num) ? num : null) : el.value;
    });
    try {
      const r = await api(`/api/enterprises/${S.entId}/documents/apply`, { json: { node_id: $("#exNode").value, extraction: data } });
      S.extraction = null;
      await refresh();
      toast(`Применено: ${r.changes.join("; ")}`, "ok");
    } catch (e) { toast(e.message, "err"); }
  };
}

/* ------------------------------------------------------------------ analysis */

function renderAnalysis(v) {
  const an = S.an;
  const ref = an.reference_check;
  const unit = an.enterprise.unit;
  const e = an.economics;
  const included = an.findings.filter((f) => f.included_in_total);
  const other = an.findings.filter((f) => !f.included_in_total);
  v.innerHTML = `
    ${missingNotice()}
    ${ref ? `<div class="card"><div class="row between"><h3>Проверка по эталону (${esc(ref.source)}, допуск ±${ref.tolerance_pct}%)</h3>
      <span class="badge ${ref.passed ? "ok" : "bad"}">${ref.passed ? "✓ пройдена" : "✗ есть расхождения"}</span></div>
      <table><thead><tr><th>Статья</th><th class="num">Двойник</th><th class="num">Эталон</th><th class="num">Отклонение</th><th></th></tr></thead><tbody>
      ${ref.rows.map((r) => `<tr><td>${esc(r.label)}</td><td class="num">${kzt(r.ours, 1)}</td><td class="num">${kzt(r.reference, 1)}</td>
        <td class="num">${r.deviation_pct != null ? nf(r.deviation_pct, 2) + "%" : "—"}</td><td>${r.included ? (r.ok ? '<span class="badge ok">✓</span>' : '<span class="badge bad">✗</span>') : '<span class="badge info">справочно</span>'}</td></tr>`).join("")}
      </tbody></table></div>` : ""}
    <div class="grid g2 section" style="align-items:start">
      <div>
        <div class="card"><div class="row between"><h3>Находки двойника</h3><div class="loss" style="font-size:20px;font-weight:800">${kzt(an.total_loss_kzt)}<span class="small muted"> /мес</span></div></div>
          <p class="small muted">Детерминированный расчёт: каждая сумма — формула из исходных данных, без LLM.</p>
          ${included.map((f) => findingHTML(f)).join("") || '<p class="muted">Потерь не найдено.</p>'}
          ${other.length ? `<h4>Риски и наблюдения (в итог не входят)</h4>${other.map((f) => findingHTML(f)).join("")}` : ""}
        </div>
      </div>
      <div>
        <div class="card"><div class="row between"><h3>AI-советник</h3><button class="btn primary" id="btnAdvisor">Получить план от AI</button></div>
          <p class="small muted">Получает находки, бенчмарки (benchmarks_kz.json), аномалии и данные паспортов; объясняет и приоритизирует. Суммы ₸ берутся только из расчёта двойника.</p>
          <div id="advisorOut"></div></div>
        <div class="card"><h3>Сравнение с отраслевыми бенчмарками</h3>
          ${an.benchmarks.length ? `<table><thead><tr><th>Показатель</th><th class="num">Факт</th><th class="num">Бенчмарк</th><th class="num">Откл.</th></tr></thead><tbody>
          ${an.benchmarks.map((b) => `<tr><td>${esc(b.metric)}</td><td class="num">${nf(b.value, 2)} ${esc(b.unit)}</td><td class="num">${nf(b.benchmark, 2)}</td>
            <td class="num"><span class="badge ${b.status === "bad" ? "bad" : b.status === "warn" ? "warn" : "ok"}">${b.deviation_pct > 0 ? "+" : ""}${nf(b.deviation_pct, 1)}%</span></td></tr>`).join("")}
          </tbody></table>` : '<p class="muted">Нет данных для сравнения.</p>'}</div>
        <div class="card"><h3>Аномалии в журнале</h3>
          ${an.anomalies.length ? an.anomalies.map((a) => `<div class="finding ${a.metric === "defect_rate" ? "critical" : "high"}" style="padding:8px 12px">
            <b>${esc(a.label)}</b>: ${nf(a.value, 2)} ${esc(a.unit)} ${a.baseline != null ? `при обычном ${nf(a.baseline, 2)}` : ""}
            <div class="small muted">${esc(a.date_from)}${a.date_to !== a.date_from ? " — " + esc(a.date_to) : ""} · ${esc(a.rule)}</div>
            ${a.notes.length ? `<div class="small">Мастер: ${a.notes.map(esc).join("; ")}</div>` : ""}</div>`).join("") : '<p class="muted">Аномалий не обнаружено.</p>'}</div>
      </div>
    </div>
    <div class="grid g3 section">
      <div class="card"><h3>Загрузка узлов</h3><div class="chart-box sm"><canvas id="chUtil"></canvas></div>
        <p class="small muted">${an.nodes.filter((n) => n.utilization_basis).map((n) => `${esc(n.name)}: ${esc(n.utilization_basis)}`).join("<br>")}</p></div>
      <div class="card"><h3>OEE узкого места</h3>${oeeHTML(an.oee)}</div>
      <div class="card"><h3>Износ по моточасам</h3>${an.nodes.filter((n) => n.motohours).map((n) => {
        const m = n.motohours;
        return `<p><b>${esc(n.name)}</b>: ${nf(m.motohours)} из ${nf(m.interval)} мч, осталось <b>${nf(m.remaining_h)} ч</b>
          (≈ ${nf(m.days_left, 1)} раб. дня при ${nf(m.hours_per_day)} ч/сут). ТО до <b>${esc(m.due_date)}</b>
          <span class="badge ${m.status === "critical" ? "bad" : m.status === "warning" ? "warn" : "ok"}">${m.status}</span></p>`;
      }).join("") || '<p class="muted">Нет узлов с интервалом ТО и наработкой.</p>'}</div>
    </div>
    ${e && e.ok ? `<div class="card section"><h3>Юнит-экономика (месяц)</h3><div class="grid g6">
      ${kpi("Выручка", kzt(e.revenue), `${nf(e.good)} ${esc(unit)} годной продукции`)}
      ${kpi("Сырьё", kzt(e.costs.materials), `${nf(e.params.material_cost)} ₸/${esc(unit)} × ${nf(e.produced)} ${esc(unit)}`)}
      ${kpi("Электроэнергия", kzt(e.costs.energy), `${nf(e.energy_detail.kwh_total)} кВт·ч`)}
      ${kpi("ФОТ", kzt(e.costs.payroll), "")}
      ${kpi("Прочие постоянные", kzt(e.costs.other_fixed), esc(e.other_fixed_note))}
      ${kpi("Себестоимость", kzt(e.unit_cost), `маржа ${kzt(e.margin_per_unit)}/${esc(unit)}`)}
    </div></div>` : ""}`;
  $("#btnAdvisor").onclick = runAdvisor;
  const nodes = an.nodes.filter((n) => n.utilization != null);
  chart("chUtil", {
    type: "bar",
    data: { labels: nodes.map((n) => `#${n.index} ${n.name}`), datasets: [{ label: "Загрузка, %", data: nodes.map((n) => n.utilization * 100),
      backgroundColor: nodes.map((n) => (n.is_bottleneck ? C.warn : C.accent)) }] },
    options: { indexAxis: "y", maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { x: { min: 0, max: 100 } } },
  });
}

function oeeHTML(o) {
  if (!o || o.oee == null) return '<p class="muted">Недостаточно данных (нужна производительность узла и выпуск).</p>';
  const row = (l, x) => `<div class="row between"><span>${l}</span><b>${pct(x)}</b></div><div class="bar"><span style="width:${Math.min(100, x * 100)}%"></span></div>`;
  return `<div style="font-size:28px;font-weight:800">${pct(o.oee)} <span class="small muted">цель ${o.target ? pct(o.target, 0) : "—"}</span></div>
    ${row("Доступность", o.availability)}${row("Производительность", o.performance)}${row("Качество", o.quality)}
    ${o.last_week && o.last_week.oee != null ? `<p class="small">Последние 5 дней: <b>${pct(o.last_week.oee)}</b> (качество ${pct(o.last_week.quality)})</p>` : ""}
    <p class="small muted">${esc(o.note || "")}</p>`;
}

async function runAdvisor() {
  const out = $("#advisorOut");
  out.innerHTML = '<p class="muted">Советник анализирует данные…</p>';
  try {
    const r = await api(`/api/enterprises/${S.entId}/advisor`, { method: "POST" });
    out.innerHTML = `<div class="notice info" style="margin-bottom:8px">${esc(r.summary)}</div>
      ${r.recommendations.map((x) => `<div class="finding ${x.priority === "critical" ? "critical" : x.priority === "high" ? "high" : "medium"}">
        <div class="head"><span class="badge ${x.priority}">${esc(x.priority)}</span><div class="title">${esc(x.title)}</div><div class="loss">${x.loss_kzt != null ? kzt(x.loss_kzt) : ""}</div></div>
        <ul>${x.actions.map((a) => `<li>${esc(a)}</li>`).join("")}</ul><div class="small muted">${esc(x.rationale)}</div></div>`).join("")}
      ${r.anomaly_explanations.length ? `<h4>Аномалии</h4><ul>${r.anomaly_explanations.map((a) => `<li>${esc(a)}</li>`).join("")}</ul>` : ""}
      ${r.risks.length ? `<h4>Риски</h4><ul>${r.risks.map((a) => `<li>${esc(a)}</li>`).join("")}</ul>` : ""}`;
  } catch (e) {
    out.innerHTML = `<div class="notice ${e.status === 501 ? "info" : "bad"}">${esc(e.message)}</div>`;
  }
}

/* ------------------------------------------------------------------ what-if */

function wiSliders() {
  const e = S.an.economics;
  const b = e.baseline_params;
  const lim = e.limits;
  const unit = S.an.enterprise.unit;
  const list = [
    { k: "material_cost", l: `Цена сырья, ₸/${unit}`, min: Math.round(b.material_cost * 0.5), max: Math.round(b.material_cost * 1.6), step: Math.max(1, Math.round(b.material_cost / 200)), fmt: (x) => kzt(x) },
    { k: "price", l: `Цена продукции, ₸/${unit}`, min: Math.round(b.price * 0.6), max: Math.round(b.price * 1.4), step: Math.max(1, Math.round(b.price / 200)), fmt: (x) => kzt(x) },
    { k: "volume", l: `Объём заказа (годная продукция), ${unit}/мес`, min: 0, max: lim.volume_max, step: Math.max(1, Math.round(lim.volume_max / 300)), fmt: (x) => `${nf(x)} ${unit}` },
    { k: "shifts", l: "Количество смен", min: 1, max: 3, step: 1, fmt: (x) => `${x}` },
    { k: "downtime_h", l: "Простои, ч/сут", min: 0, max: 8, step: 0.25, fmt: (x) => `${nf(x, 2)} ч` },
    { k: "defect_rate", l: "Доля брака", min: 0, max: 0.15, step: 0.001, fmt: (x) => pct(x, 1) },
  ];
  if (lim.has_batch) list.push({ k: "night_cycles", l: "Циклов пропаривания в ночной зоне", min: 0, max: lim.max_night_cycles, step: 1, fmt: (x) => `${x} в сутки` });
  if (b.tariff_day != null) list.push({ k: "tariff_day", l: "Дневной тариф ЭЭ, ₸/кВт·ч", min: +(b.tariff_day * 0.6).toFixed(2), max: +(b.tariff_day * 1.6).toFixed(2), step: 0.01, fmt: (x) => `${nf(x, 2)} ₸` });
  return list;
}

function renderWhatIf(v) {
  const e = S.an.economics;
  if (!e || !e.ok) {
    v.innerHTML = `${missingNotice()}<div class="card"><h3>Симулятор «Что если?»</h3><p class="muted">Заполните профиль (цена, сырьё, тариф, ФОТ), чтобы считать себестоимость, маржу и точку безубыточности.</p></div>`;
    return;
  }
  if (!S.wi.params) S.wi.params = { ...e.baseline_params };
  destroyCharts(); // the canvases are recreated below
  const P = S.wi.params;
  const sl = wiSliders();
  v.innerHTML = `
    <div class="grid" style="grid-template-columns:minmax(300px,380px) 1fr;align-items:start">
      <div class="card">
        <h3>Параметры сценария</h3>
        <div class="row"><button class="btn sm" id="wiBase">Как сейчас</button><button class="btn sm primary" id="wiPlan">План оптимизации двойника</button></div>
        <div id="wiSliders">${sl.map((s) => `<div class="slider"><label for="sl_${s.k}">${esc(s.l)}</label><span class="val" id="val_${s.k}">${s.fmt(P[s.k])}</span>
          <input type="range" id="sl_${s.k}" data-k="${s.k}" min="${s.min}" max="${s.max}" step="${s.step}" value="${P[s.k]}">
          <span class="hint">сейчас: ${s.fmt(e.baseline_params[s.k])}</span></div>`).join("")}
          ${S.an.economics.limits.has_idle ? `<div class="slider"><label><span class="row" style="gap:6px"><input type="checkbox" id="wiIdle" ${P.idle_preheat ? "checked" : ""}> Холостой прогрев камеры</span></label><span class="val"></span></div>` : ""}
        </div>
      </div>
      <div>
        <div class="grid g3" id="wiKpis"></div>
        <div id="wiWarn"></div>
        <div class="grid g2 section" id="wiCharts">
          <div class="card"><h3>Прибыль в зависимости от объёма</h3><div class="chart-box"><canvas id="chCurve"></canvas></div></div>
          <div class="card"><h3>Структура затрат: сейчас vs сценарий</h3><div class="chart-box"><canvas id="chCost"></canvas></div></div>
        </div>
      </div>
    </div>`;
  $$("#wiSliders input[type=range]").forEach((el) => {
    el.oninput = () => {
      const s = sl.find((x) => x.k === el.dataset.k);
      P[s.k] = Number(el.value);
      $(`#val_${s.k}`).textContent = s.fmt(P[s.k]);
      scheduleWhatIf();
    };
  });
  const idle = $("#wiIdle");
  if (idle) idle.onchange = () => { P.idle_preheat = idle.checked; scheduleWhatIf(); };
  $("#wiBase").onclick = () => { S.wi.params = { ...e.baseline_params }; renderWhatIf(v); };
  $("#wiPlan").onclick = async () => {
    const r = await api(`/api/enterprises/${S.entId}/whatif`, { json: {} });
    S.wi.params = { ...r.presets.plan };
    renderWhatIf(v);
  };
  runWhatIf();
}

function scheduleWhatIf() {
  clearTimeout(S.wi.timer);
  S.wi.timer = setTimeout(runWhatIf, 120);
}

async function runWhatIf() {
  try {
    const r = await api(`/api/enterprises/${S.entId}/whatif`, { json: S.wi.params });
    S.wi.res = r;
    drawWhatIf(r);
  } catch (e) { toast(e.message, "err"); }
}

function drawWhatIf(r) {
  const unit = S.an.enterprise.unit;
  const b = r.baseline;
  const d = (x, y, fmt, invert = false) => {
    const diff = x - y;
    if (Math.abs(diff) < 1e-6) return '<span class="muted">без изменений</span>';
    const good = invert ? diff < 0 : diff > 0;
    return `<span class="${good ? "delta-up" : "delta-down"}">${signed(diff, fmt)}</span> к текущему`;
  };
  const box = $("#wiKpis");
  if (!box) return;
  box.innerHTML = `
    ${kpi("Прибыль, ₸/мес", kzt(r.profit), d(r.profit, b.profit, kzt), r.profit < 0 ? "delta-down" : "")}
    ${kpi(`Себестоимость, ₸/${unit}`, kzt(r.unit_cost), d(r.unit_cost, b.unit_cost, kzt, true))}
    ${kpi(`Маржа, ₸/${unit}`, kzt(r.margin_per_unit), `${nf(r.margin_pct, 1)}% от выручки`)}
    ${kpi("Точка безубыточности", r.break_even_units != null ? `${nf(r.break_even_units)} ${unit}` : "недостижима", `в месяц · ${r.capacity_good ? pct(r.break_even_units / r.capacity_good, 0) + " мощности" : ""}`)}
    ${kpi("Выпуск годной", `${nf(r.good)} ${unit}`, `загрузка линии ${r.load != null ? pct(r.load, 0) : "—"}`)}
    ${kpi("Электроэнергия", kzt(r.costs.energy), `${nf(r.energy_detail.kwh_total)} кВт·ч · ночных циклов ${nf(r.energy_detail.night_cycles_month)}`)}`;
  $("#wiWarn").innerHTML = r.warnings.map((w) => `<div class="notice" style="margin-top:10px">${esc(w)}</div>`).join("");
  const curve = r.curve;
  const be = r.break_even_units;
  const cfgCurve = {
    type: "line",
    data: { labels: curve.map((c) => nf(c.volume)), datasets: [
      { label: "Прибыль, млн ₸", data: curve.map((c) => c.profit / 1e6), borderColor: C.accent, backgroundColor: C.accent, pointRadius: 0, tension: 0.1, borderWidth: 2.5 },
      { label: "Выручка, млн ₸", data: curve.map((c) => c.revenue / 1e6), borderColor: C.ok, backgroundColor: C.ok, pointRadius: 0, borderDash: [4, 3] },
      { label: "Затраты, млн ₸", data: curve.map((c) => c.cost / 1e6), borderColor: C.bad, backgroundColor: C.bad, pointRadius: 0, borderDash: [4, 3] },
    ] },
    options: { maintainAspectRatio: false, animation: false, interaction: { mode: "index", intersect: false },
      plugins: { subtitle: { display: true, text: `Безубыточность: ${be != null ? nf(be) + " " + unit + "/мес" : "—"} · текущий заказ: ${nf(S.wi.params.volume)} ${unit}` } },
      scales: { x: { title: { display: true, text: `объём заказа, ${unit}/мес` }, ticks: { maxTicksLimit: 8 } }, y: { title: { display: true, text: "млн ₸" } } } },
  };
  const costs = (x) => [x.materials, x.energy, x.payroll, x.other_fixed].map((y) => y / 1e6);
  const base = S.an.economics;
  const cfgCost = {
    type: "bar",
    data: { labels: ["Сырьё", "Электроэнергия", "ФОТ", "Прочие пост.", "Прибыль"], datasets: [
      { label: "Сейчас", data: [...costs(base.costs), base.profit / 1e6], backgroundColor: C.neutral },
      { label: "Сценарий", data: [...costs(r.costs), r.profit / 1e6], backgroundColor: C.accent },
    ] },
    options: { maintainAspectRatio: false, animation: false, scales: { y: { title: { display: true, text: "млн ₸/мес" } } } },
  };
  if (S.charts.chCurve) { S.charts.chCurve.data = cfgCurve.data; S.charts.chCurve.options = cfgCurve.options; S.charts.chCurve.update(); } else chart("chCurve", cfgCurve);
  if (S.charts.chCost) { S.charts.chCost.data = cfgCost.data; S.charts.chCost.update(); } else chart("chCost", cfgCost);
}

/* ------------------------------------------------------------------ live / pro */

function connectStream() {
  if (S.es) S.es.close();
  S.es = new EventSource(`/api/live/stream?enterprise_id=${encodeURIComponent(S.entId)}`);
  S.es.onmessage = (ev) => {
    try { onLive(JSON.parse(ev.data)); } catch (e) { console.error(e); }
  };
}

function onLive(m) {
  if (m.type === "hello") {
    S.live.state = m.state;
    S.live.sim = m.state.simulating;
    const lastNode = Object.keys(m.state.nodes)[0];
    if (lastNode) {
      S.live.lastNode = lastNode;
      const act = m.state.nodes[lastNode].active_alarms || [];
      S.live.level = act.some((a) => a.severity === "critical" || a.severity === "high") ? "alarm" : act.length ? "warning" : "ok";
    }
  } else if (m.type === "telemetry") {
    const st = S.live.state || (S.live.state = { nodes: {}, alarms: [], messages: 0 });
    const n = st.nodes[m.node_id] || (st.nodes[m.node_id] = { history: [], active_alarms: [], last: null });
    const pt = { ts: m.ts, metrics: m.metrics, alarms: m.alarms.map((a) => a.metric) };
    n.history.push(pt);
    if (n.history.length > 120) n.history.shift();
    n.last = pt;
    n.active_alarms = m.alarms;
    n.thresholds = m.thresholds;
    st.messages = (st.messages || 0) + 1;
    S.live.level = m.status;
    S.live.impact = m.impact;
    S.live.lastNode = m.node_id;
    const node = S.ent && S.ent.nodes.find((x) => x.id === m.node_id);
    if (node) node.mode = "live";
  } else if (m.type === "alarm" || m.type === "recovered") {
    const st = S.live.state || (S.live.state = { nodes: {}, alarms: [], messages: 0 });
    st.alarms.unshift(m);
    if (st.alarms.length > 60) st.alarms.pop();
    if (m.type === "alarm") toast(`⚠ ${m.node_name || m.node_id}: ${m.message}`, m.severity === "warning" ? "" : "alarm");
  } else if (m.type === "sim") {
    S.live.sim = m.running;
  }
  updatePill();
  if (S.tab === "live") updateLiveView();
  else if (S.tab === "overview" || S.tab === "chain") refreshChainDiagram();
}

function updatePill() {
  const p = $("#livePill");
  const anyLive = S.ent && S.ent.nodes.some((n) => n.mode === "live");
  p.className = "live-pill";
  if (S.live.level === "alarm") { p.classList.add("alarm"); p.textContent = "Pro · ТРЕВОГА"; }
  else if (S.live.level === "warning") { p.classList.add("warning"); p.textContent = "Pro · предупреждение"; }
  else if (anyLive) { p.classList.add("live"); p.textContent = "Pro · Live Stream"; }
  else p.textContent = "Lite · ручной ввод";
}

const LIVE_METRICS = [
  ["temperature_c", "Температура, °C", "max_temp_c"], ["vibration_mm_s", "Вибрация, мм/с", "max_vib_mm_s"],
  ["throughput_per_hour", "Темп, ед./ч", "min_throughput"], ["idle_seconds", "Простой (камера), с", null],
];

function renderLive(v) {
  // on Windows "localhost" tries IPv6 first and adds ~2 s per request; 127.0.0.1 does not
  const hostname = location.hostname === "localhost" ? "127.0.0.1" : location.hostname;
  const host = `${location.protocol}//${hostname}${location.port ? ":" + location.port : ""}`;
  v.innerHTML = `
    <div class="card">
      <div class="row between"><h2>Pro-режим: Live Twin</h2><span class="small muted">Lite → Pro: любой узел переключается с ручного ввода на поток данных</span></div>
      <div class="row" style="margin:10px 0">
        <button class="btn primary big" id="btnSimSensor">▶ Симулировать подключение датчика (Pro)</button>
        <button class="btn big" id="btnSimCamera">▶ Симулировать камеру (CV)</button>
        <button class="btn" id="btnSimStop">■ Стоп</button>
        <button class="btn ghost" id="btnLiveReset">Сбросить поток</button>
      </div>
      <p class="small muted">Тестовый JSON-поток вибропресса (тот же формат, что у iot_emulator.py): первые 2 сообщения штатные, с 3-го — аномалия.
        Двойник сам сравнивает показатели с порогами паспорта узла и поднимает тревогу. Внешний эмулятор:</p>
      <div class="codebox" id="emuCmd">python iot_emulator.py --url ${esc(host)}/webhook --interval 2</div>
    </div>
    <div id="liveBanner" class="section"></div>
    <div class="grid g2 section" style="align-items:start">
      <div>
        <div class="card"><h3 id="liveNodeTitle">Телеметрия</h3><div class="grid g4" id="liveTiles"></div>
          <div class="grid g3 section" id="liveCharts">
            <div class="chart-box sm"><canvas id="lc0"></canvas></div><div class="chart-box sm"><canvas id="lc1"></canvas></div><div class="chart-box sm"><canvas id="lc2"></canvas></div></div>
        </div>
      </div>
      <div>
        <div class="card"><h3>Журнал тревог</h3><div class="feed" id="liveFeed"></div></div>
        <div class="card"><h3>Коннекторы узлов</h3>
          <table><thead><tr><th>Узел</th><th>Режим</th><th>Коннектор</th><th></th></tr></thead><tbody id="connRows"></tbody></table>
          <p class="small muted">REST/Webhook: <span class="mono">POST ${esc(host)}/webhook</span> · MQTT/ASKUE, RTSP (CV) и 1С настраиваются в карточке узла («Цепочка»).</p></div>
      </div>
    </div>`;
  const sim = async (kind) => {
    try {
      await api("/api/live/simulate", { json: { enterprise_id: S.entId, kind, interval: 2, anomaly_after: 3 } });
      S.live.sim = true;
      toast(kind === "camera" ? "Камера линии упаковки подключена (симуляция)." : "Датчики вибропресса подключены (симуляция).", "ok");
      updateLiveView();
    } catch (e) { toast(e.message, "err"); }
  };
  $("#btnSimSensor").onclick = () => sim("sensor");
  $("#btnSimCamera").onclick = () => sim("camera");
  $("#btnSimStop").onclick = async () => { await api("/api/live/simulate/stop", { json: { enterprise_id: S.entId } }); S.live.sim = false; updateLiveView(); };
  $("#btnLiveReset").onclick = async () => {
    await api("/api/live/reset", { json: { enterprise_id: S.entId } });
    S.live = { state: { nodes: {}, alarms: [], messages: 0 }, level: "idle", impact: null, lastNode: null, sim: false };
    await refresh();
  };
  updateLiveView(true);
}

function updateLiveView(first = false) {
  if (!$("#liveBanner")) return;
  const st = S.live.state || { nodes: {}, alarms: [], messages: 0 };
  const nodeId = S.live.lastNode || Object.keys(st.nodes)[0];
  const nd = nodeId ? st.nodes[nodeId] : null;
  const node = S.ent.nodes.find((n) => n.id === nodeId);
  const lvl = nd ? S.live.level : "idle";
  const imp = S.live.impact;
  const active = nd ? nd.active_alarms || [] : [];
  $("#liveBanner").innerHTML = `<div class="status-banner ${lvl}">
      <div class="st">${{ alarm: "ТРЕВОГА", warning: "ВНИМАНИЕ", ok: "НОРМА", idle: "НЕТ ПОТОКА" }[lvl]}</div>
      <div style="flex:1">${nd ? `<b>${esc(node ? node.name : nodeId)}</b> · сообщений: ${st.messages || 0}${S.live.sim ? " · симуляция идёт" : ""}` : "Нажмите «Симулировать подключение датчика» или запустите iot_emulator.py"}
        ${active.length ? `<ul style="margin:6px 0 0">${active.map((a) => `<li>${esc(a.message)} — ${esc(a.action)}</li>`).join("")}</ul>` : ""}
        ${imp && lvl === "alarm" ? `<div style="margin-top:6px;font-weight:600">${[imp.pace_text, imp.stop_text, imp.repair_text].filter(Boolean).map(esc).join(" · ")}</div>` : ""}
      </div></div>`;
  $("#liveNodeTitle").textContent = nd ? `Телеметрия: ${node ? node.name : nodeId}` : "Телеметрия";
  const last = nd && nd.last ? nd.last.metrics : {};
  const sev = Object.fromEntries((active || []).map((a) => [a.metric, a.severity === "warning" ? "warn" : "bad"]));
  $("#liveTiles").innerHTML = Object.keys(last).length ? Object.entries(last).map(([k, val]) => `<div class="metric-tile ${sev[k] || ""}">
      <div class="small muted">${esc(({ temperature_c: "Температура, °C", vibration_mm_s: "Вибрация, мм/с", throughput_per_hour: "Темп, ед./ч", power_kw: "Мощность, кВт",
        motohours_total: "Моточасы", defect_rate_pct: "Брак, %", ppe_violations: "Нарушения СИЗ", idle_seconds: "Простой, с", people_in_zone: "Людей в зоне" })[k] || k)}</div>
      <div class="v">${nf(val, 2)}</div></div>`).join("") : '<p class="muted">Данных пока нет.</p>';
  $("#liveFeed").innerHTML = (st.alarms || []).length ? st.alarms.map((a) => `<div class="item"><span class="t">${esc((a.ts || "").slice(11, 19))}</span>
      ${a.event === "recovered" ? '<span class="badge ok">норма</span>' : `<span class="badge ${a.severity === "warning" ? "warn" : "bad"}">${esc(a.severity)}</span>`}
      ${esc(a.node_name || a.node_id || "")}: ${esc(a.message)}</div>`).join("") : '<p class="muted">Тревог нет.</p>';
  $("#connRows").innerHTML = S.ent.nodes.map((n) => `<tr><td>${esc(n.name)}<div class="small muted mono">${esc(n.id)}</div></td>
      <td><span class="badge ${n.mode}">${n.mode === "live" ? "● Live" : "Manual"}</span></td>
      <td class="small">${esc({ none: "—", rest: "REST/Webhook", mqtt: "MQTT", rtsp: "RTSP", "1c": "1С" }[(n.connector || {}).type] || "—")}</td>
      <td><button class="btn sm" data-mode="${esc(n.id)}">${n.mode === "live" ? "→ Manual" : "→ Live"}</button></td></tr>`).join("");
  $$("#connRows [data-mode]").forEach((b) => {
    b.onclick = async () => {
      const n = S.ent.nodes.find((x) => x.id === b.dataset.mode);
      const mode = n.mode === "live" ? "manual" : "live";
      try { await api(`/api/enterprises/${S.entId}/nodes/${n.id}/mode`, { json: { mode } }); n.mode = mode; updateLiveView(); updatePill(); } catch (e) { toast(e.message, "err"); }
    };
  });
  // charts
  const hist = nd ? nd.history : [];
  const th = (nd && nd.thresholds) || {};
  const metricsPresent = LIVE_METRICS.filter(([k]) => hist.some((p) => p.metrics[k] != null)).slice(0, 3);
  [0, 1, 2].forEach((i) => {
    const spec = metricsPresent[i];
    const id = `lc${i}`;
    if (!spec) { if (S.charts[id]) { S.charts[id].destroy(); delete S.charts[id]; } return; }
    const [k, label, thKey] = spec;
    const labels = hist.map((p) => (p.ts || "").slice(11, 19));
    const data = hist.map((p) => p.metrics[k] ?? null);
    const datasets = [{ label, data, borderColor: C.accent, backgroundColor: C.accent, pointRadius: 2, tension: 0.2 }];
    if (thKey && th[thKey] != null) datasets.push({ label: `порог ${th[thKey]}`, data: hist.map(() => th[thKey]), borderColor: C.bad, backgroundColor: C.bad, borderDash: [6, 4], pointRadius: 0 });
    if (S.charts[id] && !first) {
      S.charts[id].data.labels = labels;
      S.charts[id].data.datasets = datasets;
      S.charts[id].update("none");
    } else {
      chart(id, { type: "line", data: { labels, datasets }, options: { maintainAspectRatio: false, animation: false,
        plugins: { legend: { labels: { boxWidth: 10, font: { size: 11 } } } }, scales: { x: { ticks: { maxTicksLimit: 5 } } } } });
    }
  });
}

init().catch((e) => {
  console.error(e);
  $("#view").innerHTML = `<div class="notice bad">Не удалось загрузить портал: ${esc(e.message)}</div>`;
});
