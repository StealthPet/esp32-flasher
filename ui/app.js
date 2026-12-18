/* ESP32 Flasher UI — talks to Python through window.pywebview.api */
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const h = (tag, props = {}, ...kids) => {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") el.className = v;
    else if (k === "style") el.style.cssText = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (v !== undefined && v !== null && v !== false) el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid !== null && kid !== undefined && kid !== false) el.append(kid);
  return el;
};

const S = {
  items: [], libraries: [], libState: { cli: false, installed: {} },
  ports: [], devices: {}, probing: {}, failed: {},
  port: null, selected: null, tab: "firmware", filter: "all", search: "",
  settings: {}, chips: {}, busy: null, monitor: { state: "closed", port: null },
  term: "log",
};
let API = null;

/* ------------------------------------------------------------------ boot */
function hue(str) {
  const fixed = { "Programming": 150, "Smart Home": 190, "Camera": 25, "Displays": 275, "LEDs": 320, "Sensors": 95,
    "Networking": 210, "Bluetooth": 230, "Basics": 45, "Wi-Fi": 200, "My Firmware": 340, "Tools": 260, "Motors & I/O": 15 };
  if (fixed[str] !== undefined) return fixed[str];
  let x = 0; for (const c of str) x = (x * 31 + c.charCodeAt(0)) % 360; return x;
}

async function init() {
  const data = await API.bootstrap();
  Object.assign(S, { items: data.items, libraries: data.libraries, ports: data.ports, devices: data.devices || {}, driverIssues: data.driver_issues || [],
    settings: data.settings, chips: data.chips, busy: data.busy });
  S.port = pickDefaultPort();
  buildPins(); buildMeter(); bindUI();
  renderAll();
  refreshLibState();
  logSys(`ESP32 Flasher ready · ${S.items.length} firmware & sketches in library`);
  pollLoop();
}

function pickDefaultPort(appeared = []) {
  const devs = S.ports.map(p => p.device);
  if (appeared.length) return appeared[0];
  if (S.port && devs.includes(S.port)) return S.port;
  const likely = S.ports.find(p => p.likely);
  return likely ? likely.device : (S.ports[0] ? S.ports[0].device : null);
}

async function pollLoop() {
  try {
    const evs = await API.poll();
    for (const e of evs) handle(e);
  } catch (err) { console.error(err); }
  setTimeout(pollLoop, 180);
}

/* ------------------------------------------------------------------ events */
function handle(e) {
  switch (e.type) {
    case "log": log(e.text, e.level); break;
    case "job": onJob(e); break;
    case "ports": {
      S.ports = e.ports; S.devices = e.devices || S.devices; renderMulti();
      if (e.driver_issues) {
        const fresh = e.driver_issues.length && !(S.driverIssues || []).length;
        S.driverIssues = e.driver_issues;
        if (fresh) toast("Driver needed", `${e.driver_issues[0].name} is plugged in, but Windows has no driver for it.`, "err", 9000);
      }
      const prev = S.port;
      S.port = pickDefaultPort(e.appeared || []);
      if (e.appeared && e.appeared.length) toast("Board plugged in", `${e.appeared[0]} detected`, "ok");
      if (prev && !S.ports.find(p => p.device === prev)) logSys(`${prev} unplugged`);
      renderPorts(); renderDevice(); renderCards(); renderPad();
      break;
    }
    case "device": {
      if (e.state === "probing") { S.probing[e.port] = true; delete S.failed[e.port]; }
      else if (e.state === "ready") { delete S.probing[e.port]; delete S.failed[e.port]; S.devices[e.port] = e; }
      else if (e.state === "failed") { delete S.probing[e.port]; S.failed[e.port] = true; }
      renderDevice(); renderCards(); renderPad();
      if (e.state === "ready" && !e.checking && e.suggestions && e.suggestions.length) {
        const key = e.port + e.mac; S.suggestToasted = S.suggestToasted || {};
        if (!S.suggestToasted[key]) {
          S.suggestToasted[key] = true;
          const now = e.current ? (e.current.empty ? "Flash is empty. " : `Running ${e.current.label}. `) : "";
          toast(`${e.chip_label} ready`, `${now}Suggested: ${e.suggestions.map(s => s.name).join(", ")}`, "ok", 6500);
        }
      }
      break;
    }
    case "monitor": {
      S.monitor = { state: e.state, port: e.port };
      $("#serialLed").classList.toggle("on", e.state === "open");
      $("#monToggle").textContent = (e.state === "open" || e.state === "opening") ? "disconnect" : "connect";
      if (e.state === "open") { setTerm("serial"); serialSys(`— connected to ${e.port} @ ${e.baud} —`); }
      if (e.state === "closed") serialSys("— disconnected —");
      if (e.state === "error") serialSys(`— ${e.text} —`);
      break;
    }
    case "serial": serialWrite(e.text); break;
    case "catalog_changed": refreshItems(); break;
    case "screen_project": scrProjectReady(e.item_id); break;
    case "improv_offer": S.wifiAfterJob = e.port; openWifi(e.port, e.name, false); break;
    case "improv": onImprov(e); break;
    case "ota_devices": renderOtaList(e.devices || []); break;
    case "board_contents": S.contents = e; S.boardFiles = {}; renderContents(); break;
    case "board_files": (S.boardFiles = S.boardFiles || {})[e.label] = e; renderContents(); break;
    case "libraries_changed": refreshLibState(); break;
    case "uploaded":
      if (e.user_libraries) { S.libState.uploaded = e.user_libraries; renderTabs(); renderFilters(); renderLibs(); }
      showUploadResults(e.results || []);
      break;
  }
}

const STAGE_LABEL = { connect: "Connecting", download: "Downloading", compile: "Building", erase: "Erasing", flash: "Flashing" };

function onJob(e) {
  if (e.job === "Wi-Fi flash") {
    const st = $("#otaStatus");
    st.textContent = e.stage === "error" ? "⚠ " + e.text + (e.hint ? " " + e.hint : "") : e.stage === "cancelled" ? "Cancelled." : (e.text || "") + (e.progress > 0 && e.progress < 100 ? ` ${Math.round(e.progress)}%` : "");
    st.className = "wifi-status " + (e.stage === "error" ? "err" : e.stage === "done" ? "ok" : "busy");
    $("#otaGo").textContent = ["done", "error", "cancelled"].includes(e.stage) ? "Send" : "Cancel";
  }
  if (e.job === "Wi-Fi setup") {
    const st = $("#wifiStatus");
    st.textContent = e.stage === "error" ? "⚠ " + e.text + (e.hint ? " " + e.hint : "") : e.stage === "cancelled" ? "Cancelled." : e.text || "";
    st.className = "wifi-status " + (e.stage === "error" ? "err" : e.stage === "done" ? "ok" : "busy");
    $("#wifiGo").disabled = !["done", "error", "cancelled"].includes(e.stage);
  }
  if (["done", "error", "cancelled"].includes(e.stage) && S.wifiAfterJob && e.job !== "Wi-Fi setup") {
    const port = S.wifiAfterJob; S.wifiAfterJob = null;
    if (e.stage === "done" && !$("#wifiModal").hidden) setTimeout(() => API.wifi_scan(port), 300);
  }
  if (e.job === "Pairing") {
    const st = $("#keysStatus"), end = ["done", "error", "cancelled"].includes(e.stage);
    st.textContent = e.stage === "error" ? "⚠ " + e.text + (e.hint ? " " + e.hint : "") : e.stage === "cancelled" ? "Cancelled." : e.stage === "done" ? "✓ " + e.text
      : (e.text || "Working…") + (e.progress > 0 && e.progress < 100 ? ` ${Math.round(e.progress)}%` : "");
    st.className = "wifi-status " + (e.stage === "error" ? "err" : e.stage === "done" ? "ok" : "busy");
    $("#pairGo").textContent = end ? "🔗 Pair and flash" : "Cancel";
    if (e.stage === "done") setTimeout(() => { $("#keysModal").hidden = true; }, 1500);
  }
  if (e.job === "Board scripts") {
    const end = ["done", "error", "cancelled"].includes(e.stage);
    scrStatus(e.stage === "error" ? "⚠ " + e.text + (e.hint ? " " + e.hint : "") : e.stage === "cancelled" ? "Cancelled." : e.stage === "done" ? "✓ " + e.text
      : (e.text || "Reading…") + (e.progress > 0 && e.progress < 100 ? ` ${Math.round(e.progress)}%` : ""), e.stage === "error" ? "err" : e.stage === "done" ? "ok" : "busy");
    $("#scrFromBoard").textContent = end ? "📥 Read scripts off the board" : "Cancel";
  }
  if (e.job === "Board contents" || e.job === "Board files") {
    const st = $("#viewStatus");
    st.textContent = e.stage === "error" ? "⚠ " + e.text + (e.hint ? " " + e.hint : "") : e.stage === "cancelled" ? "Cancelled."
      : e.stage === "done" ? "✓ " + e.text + (S.contents && S.contents.time ? ` · read at ${S.contents.time}` : "")
      : (e.text || "Reading…") + (e.progress > 0 && e.progress < 100 ? ` ${Math.round(e.progress)}%` : "");
    st.className = "view-status" + (e.stage === "error" ? " err" : "");
  }
  if (e.job === "Import link") {
    const st = $("#linkStatus");
    st.textContent = e.stage === "done" ? "✓ " + e.text : e.stage === "error" ? "⚠ " + e.text + (e.hint ? " " + e.hint : "")
      : e.stage === "cancelled" ? "Cancelled." : (e.text || "Working…") + (e.progress != null && e.progress > 0 ? ` ${Math.round(e.progress)}%` : "");
    st.className = e.stage === "error" ? "err" : e.stage === "done" ? "ok" : "";
    $("#linkGo").textContent = ["done", "error", "cancelled"].includes(e.stage) ? "Import" : "Cancel";
  }
  const terminal = ["done", "error", "cancelled"].includes(e.stage);
  S.busy = terminal ? null : (e.job || S.busy || "Working");
  if (terminal && !$("#viewModal").hidden) renderContents();
  const meter = $("#meter");
  meter.classList.remove("err", "okall");
  if (terminal) {
    setMeter(e.stage === "done" ? 100 : 0, false);
    if (e.stage === "done") meter.classList.add("okall");
    if (e.stage === "error") meter.classList.add("err");
    $("#stageText").textContent = e.stage === "error" ? `✖ ${e.text}` : e.stage === "cancelled" ? "Cancelled" : `✔ ${e.text}`;
    $("#stagePct").textContent = "";
    if (e.stage === "done" && e.job === "Upload") { confetti(); toast("ZAPPED! ⚡", e.text, "ok"); }
    else if (e.stage === "done" && e.job !== "Identify") toast("Done", e.text, "ok");
    else if (e.stage === "error") {
      toast(e.text, e.hint || "Check the log for details.", "err", 9000);
      $("#pad").classList.remove("shake"); void $("#pad").offsetWidth; $("#pad").classList.add("shake");
    }
  } else {
    const p = typeof e.progress === "number" ? e.progress : null;
    setMeter(p, p === null);
    $("#stageText").textContent = e.text || STAGE_LABEL[e.stage] || "Working…";
    $("#stagePct").textContent = p === null ? "" : `${Math.round(p)}%`;
  }
  renderZap(); renderLibs(); renderTools();
}

/* ------------------------------------------------------------------ chip art + meter */
function buildPins() {
  const g = $("#pins"); const n = 8; let i = 0;
  for (let k = 0; k < n; k++) {
    const pos = 48 + k * (104 / (n - 1)) - 3;
    for (const [x, y, w, hh] of [[pos, 24, 6, 14], [pos, 162, 6, 14], [24, pos, 14, 6], [162, pos, 14, 6]]) {
      const r = document.createElementNS("http://www.w3.org/2000/svg", "rect");
      r.setAttribute("x", x); r.setAttribute("y", y); r.setAttribute("width", w); r.setAttribute("height", hh);
      r.setAttribute("rx", 1.5); r.setAttribute("class", "pin"); r.style.setProperty("--i", i++);
      g.append(r);
    }
  }
}
function buildMeter() { const m = $("#meter"); for (let i = 0; i < 36; i++) { const s = h("i"); s.style.setProperty("--i", i); m.append(s); } }
function setMeter(pct, sweep) {
  const m = $("#meter"); m.classList.toggle("sweep", !!sweep);
  const lit = sweep || pct === null ? 0 : Math.round((pct / 100) * 36);
  $$("i", m).forEach((s, i) => s.classList.toggle("on", i < lit));
}

/* ------------------------------------------------------------------ render */
function renderAll() { renderPorts(); renderDevice(); renderTabs(); renderFilters(); renderCards(); renderLibs(); renderPad(); renderKnobs(); renderTools(); }

function currentDevice() { return S.port ? S.devices[S.port] : null; }
function portInfo() { return S.ports.find(p => p.device === S.port); }
// "/dev/cu.usbserial-0001" -> "usbserial-0001", "/dev/ttyUSB0" -> "ttyUSB0", "COM7" stays "COM7"
function portName(d) { return String(d || "").replace(/^\/dev\//, "").replace(/^cu\./, ""); }

function renderPorts() {
  const sel = $("#portSel"); sel.innerHTML = "";
  if (!S.ports.length) sel.append(h("option", { value: "" }, "no serial ports"));
  for (const p of S.ports) {
    const dev = S.devices[p.device];
    const label = `${portName(p.device)} · ${dev ? dev.chip_label : p.likely ? p.bridge : "not an ESP?"}` + (p.no_access ? " · 🔒 no permission" : "");
    sel.append(h("option", { value: p.device, selected: p.device === S.port }, label));
  }
  sel.disabled = !S.ports.length;
  $("#identifyBtn").disabled = !S.port || !!S.busy; ["#viewBtn", "#bmBackup", "#bmWifi"].forEach(b => $(b).disabled = !S.port || !!S.busy);
}

function renderDevice() {
  const box = $("#device"); const dev = currentDevice(); const p = portInfo();
  let state, name, desc, text = "????", sub = "no board";
  const issue = !S.ports.some(x => x.likely) && (S.driverIssues || [])[0];
  $("#driverFix").hidden = !issue;
  if (issue) {
    state = "driver"; name = "Driver needed"; text = issue.chip.split(" ")[0]; sub = "no driver";
    desc = issue.problem === 28 ? `Your board's ${issue.chip} USB chip is plugged in, but Windows has no driver for it.`
      : `Your board's ${issue.chip} USB chip is plugged in, but ${issue.reason}.`;
    $("#driverHow").textContent = issue.how;
    $("#driverGet").onclick = () => API.open_url(issue.url);
  }
  else if (!S.ports.length) { state = "none"; name = "No board yet"; desc = "Plug an ESP32 into a USB port"; }
  else if (S.port && S.probing[S.port]) { state = "probing"; name = "Identifying…"; desc = `Talking to ${S.port}`; text = "· · ·"; sub = "handshake"; }
  else if (dev) {
    state = "ready"; name = dev.chip_label; desc = dev.description; text = dev.chip_label;
    sub = `${dev.flash} flash`;
  } else if (S.port && S.failed[S.port]) { state = "failed"; name = "No answer"; desc = "Hold BOOT and press ↻ to retry"; text = "ERR"; sub = S.port; }
  else if (p && p.likely) { state = "scanning"; name = "Board found"; desc = `${p.bridge} on ${portName(p.device)} — press ↻ to identify`; sub = portName(p.device); }
  else { state = "scanning"; name = "Looking for boards…"; desc = p ? `${portName(p.device)} doesn't look like an ESP32` : "Plug an ESP32 into USB"; }
  box.dataset.state = state;
  $("#chipName").textContent = name; $("#chipDesc").textContent = desc;
  $("#chipText").textContent = text; $("#chipSub").textContent = sub;
  $("#specMac").textContent = dev && dev.mac ? dev.mac : "—";
  $("#specFlash").textContent = dev ? dev.flash : "—";
  $("#specPsram").textContent = dev ? (dev.psram ? "yes" : "no") : "—";
  $("#specUsb").textContent = p ? p.bridge.replace("Espressif ", "") : "—";
  $("#identifyBtn").disabled = !S.port || !!S.busy; ["#viewBtn", "#bmBackup", "#bmWifi"].forEach(b => $(b).disabled = !S.port || !!S.busy);
  renderSuggest();
}

const animPending = { cards: true, libs: true };
function wantAnim() { animPending.cards = animPending.libs = true; }
function consumeAnim(k) { const v = animPending[k]; animPending[k] = false; return v; }

function tabItems(tab) {
  // "My Uploads" shows everything the user added, sketches included
  if (tab === "custom") return S.items.filter(i => i.source === "custom" || i.removable);
  return S.items.filter(i => i.source === tab);
}
function allLibs() { return [...(S.libState.uploaded || []), ...S.libraries]; }
function fits(item, dev = currentDevice()) {
  if (!dev) return null;
  if (!item.chips || !item.chips.length) return true;
  return item.chips.includes(dev.chip);
}

function renderTabs() {
  $$("#tabs button").forEach(b => b.classList.toggle("on", b.dataset.tab === S.tab));
  $("#cntFirmware").textContent = tabItems("firmware").length;
  $("#cntSketch").textContent = tabItems("sketch").length;
  $("#cntPython").textContent = tabItems("python").length;
  $("#cntCustom").textContent = tabItems("custom").length;
  $("#cntLibs").textContent = allLibs().length;
  const libs = S.tab === "libraries";
  $("#cards").hidden = libs; $("#libs").hidden = !libs;
  renderBanner();
  renderSuggest();
}

function suggestedIds() { const d = currentDevice(); return new Set(((d && d.suggestions) || []).map(s => s.id)); }

function renderSuggest() {
  const box = $("#suggest"); const dev = currentDevice();
  if (!dev || S.tab === "libraries" || !(dev.suggestions || []).length) { box.hidden = true; return; }
  box.hidden = false; box.innerHTML = "";
  const cur = dev.checking ? h("span", { class: "sg-now checking" }, "Checking what's on it…")
    : dev.current ? h("span", { class: `sg-now${dev.current.empty ? " empty" : ""}` }, dev.current.empty ? "Flash is empty" : `On it now: ${dev.current.label}`)
    : h("span", { class: "sg-now" }, "Couldn't read the current firmware");
  box.append(h("div", { class: "sg-head" }, h("b", {}, `★ For your ${dev.chip_label}`), cur));
  for (const sg of dev.suggestions) {
    const it = S.items.find(i => i.id === sg.id); if (!it) continue;
    box.append(h("button", { class: `sg${sg.kind === "update" ? " upd" : ""}${S.selected === sg.id ? " on" : ""}`, title: sg.reason,
      onclick: () => { const tab = it.removable ? "custom" : it.source; if (S.tab !== tab) { S.tab = tab; S.filter = "all"; wantAnim(); renderTabs(); renderFilters(); renderCards(); } select(sg.id); } },
      h("span", { class: "sg-ic" }, it.icon || "📦"),
      h("span", { class: "sg-tx" }, h("b", {}, (sg.kind === "update" ? "↻ " : "") + it.name), h("small", {}, sg.reason))));
  }
}

function renderBanner() {
  const b = $("#banner");
  if ((S.tab === "sketch" || S.tab === "libraries") && !S.libState.cli) {
    b.hidden = false; b.innerHTML = "";
    b.append(h("span", { style: "font-size:22px" }, "🛠️"),
      h("div", {}, h("b", {}, "Arduino toolchain not set up yet. "),
        "Sketches and libraries need it — one-time download (~1.5–2 GB), then everything works offline."),
      h("button", { class: "solid-btn", disabled: !!S.busy, onclick: () => run(API.setup_toolchain()) }, "Set up now"));
  } else b.hidden = true;
}

function categoriesFor(tab) {
  const src = tab === "libraries" ? allLibs() : tabItems(tab);
  return [...new Set(src.map(i => i.category))];
}

function renderFilters() {
  const f = $("#filters"); f.innerHTML = "";
  const cats = categoriesFor(S.tab);
  const mk = (key, label) => h("button", { class: S.filter === key ? "on" : "", onclick: () => { S.filter = key; wantAnim(); renderFilters(); renderCards(); renderLibs(); } }, label);
  f.append(mk("all", "All"));
  if (S.tab !== "libraries" && currentDevice()) f.append(mk("fits", `✓ Fits my ${currentDevice().chip_label}`));
  if (S.tab === "libraries") f.append(mk("installed", "✓ Installed"));
  if (cats.length > 1) cats.forEach(c => f.append(mk(c, c)));
}

function matchesSearch(obj) {
  if (!S.search) return true;
  const q = S.search.toLowerCase();
  return [obj.name, obj.tagline, obj.category, obj.description].some(s => s && s.toLowerCase().includes(q));
}

function renderCards() {
  if (S.tab === "libraries") return;
  const wrap = $("#cards"); wrap.innerHTML = "";
  wrap.classList.toggle("anim", consumeAnim("cards"));
  const dev = currentDevice();
  let list = tabItems(S.tab).filter(matchesSearch);
  if (S.filter === "fits") list = list.filter(i => fits(i) !== false);
  else if (S.filter !== "all") list = list.filter(i => i.category === S.filter);
  const sugg = suggestedIds();
  if (dev) list = [...list].sort((a, b) => ((fits(b, dev) === true) * 2 + sugg.has(b.id)) - ((fits(a, dev) === true) * 2 + sugg.has(a.id)));
  let n = 0;
  if (S.tab === "custom") {
    wrap.append(h("button", { class: "card add", style: `--n:${n++}`, onclick: openUpload },
      h("div", { class: "card-icon" }, "⤒"), h("div", { class: "card-name" }, "Upload"),
      h("div", { class: "card-tag" }, "Firmware, sketches or libraries — sorted into folders for you")));
  }
  for (const it of list) {
    const fit = fits(it, dev);
    const chipPills = (it.chips && it.chips.length ? it.chips : ["any"]).map(c =>
      h("span", { class: `cp${dev && (c === dev.chip || c === "any") ? " ok" : ""}${it.source === "firmware" && it.cached.includes(c) ? " cached" : ""}` },
        c === "any" ? "ANY CHIP" : (S.chips[c] || c).replace("ESP32-", "").replace("ESP32", "ESP32")));
    const ready = it.source === "firmware" ? (it.cached.length ? `● ${it.cached.length} offline` : "☁ auto-download")
      : KIND_FOOT[it.kind] || (it.source === "sketch" ? KIND_FOOT.sketch : it.source === "python" ? KIND_FOOT.micropython : "💾 ready to flash");
    const card = h("button", {
      class: `card${S.selected === it.id ? " sel" : ""}${fit === false ? " nofit" : ""}${sugg.has(it.id) ? " sug" : ""}`,
      style: `--h:${hue(it.category)};--n:${n++}`,
      onclick: () => select(S.selected === it.id && !S.busy ? null : it.id), ondblclick: () => { select(it.id); zap(); },
    },
      h("div", { class: "card-icon" }, it.icon || "📦"),
      h("div", {}, h("div", { class: "card-cat" }, it.category), h("div", { class: "card-name" }, it.name)),
      h("div", { class: "card-tag" }, it.tagline || it.description.slice(0, 90)),
      h("div", { class: "chips-row" }, chipPills),
      h("div", { class: "card-foot" }, h("span", { class: it.cached && it.cached.length && it.source === "firmware" ? "ready" : "" }, ready),
        fit === false ? h("span", { style: "color:var(--red)" }, "✖ no fit") : fit ? h("span", { style: "color:var(--lime)" }, "✓ fits") : ""),
    );
    wrap.append(card);
  }
  if (!list.length && S.tab !== "custom") wrap.append(h("div", { class: "empty" }, "nothing here_ try another filter"));
}

function renderLibs() {
  if (S.tab !== "libraries") return;
  const wrap = $("#libs"); wrap.innerHTML = "";
  wrap.classList.toggle("anim", consumeAnim("libs"));
  const inst = S.libState.installed || {};
  let list = allLibs().filter(matchesSearch);
  if (S.filter === "installed") list = list.filter(l => l.uploaded || inst[l.name]);
  else if (S.filter !== "all") list = list.filter(l => l.category === S.filter);
  list.forEach((l, n) => {
    if (l.uploaded) {
      wrap.append(h("div", { class: "lib installed", style: `--n:${n}` },
        h("div", {}, h("div", { class: "lib-name" }, l.name, h("small", {}, "⤒ uploaded")), h("div", { class: "lib-desc" }, l.description)),
        h("div", { class: "lib-ver" }, l.version ? `v${l.version}` : ""),
        h("button", { class: "solid-btn danger", disabled: !!S.busy, onclick: () => removeUserLib(l) }, "Remove")));
      return;
    }
    const v = inst[l.name];
    wrap.append(h("div", { class: `lib${v ? " installed" : ""}`, style: `--n:${n}` },
      h("div", {}, h("div", { class: "lib-name" }, l.name, h("small", {}, l.category)), h("div", { class: "lib-desc" }, l.description)),
      h("div", { class: "lib-ver" }, v ? `v${v}` : ""),
      v ? h("button", { class: "solid-btn danger", disabled: !!S.busy, onclick: () => run(API.uninstall_library(l.name)) }, "Remove")
        : h("button", { class: "solid-btn", disabled: !!S.busy, onclick: () => run(API.install_library(l.name)) }, "Install")));
  });
  if (!list.length) wrap.append(h("div", { class: "empty" }, "no libraries match_"));
}

function selectedItem() { return S.items.find(i => i.id === S.selected); }

function espPorts() { return (S.ports || []).filter(p => p.likely || (S.devices || {})[p.device]).map(p => p.device); }
function renderMulti() {
  const n = espPorts().length;
  $("#optAllWrap").hidden = n < 2;
  if (n < 2) $("#optAll").checked = false;
  $("#optAllText").textContent = `Flash all ${n} connected boards`;
}
function renderPad() {
  renderMulti();
  const it = selectedItem();
  const fitEl = $("#padFit");
  if (!it) {
    $("#padIcon").textContent = "❔"; $("#padName").textContent = "Pick something to flash";
    fitEl.textContent = "Choose a firmware or sketch above"; fitEl.className = "pad-fit";
    $("#padDesc").textContent = ""; $("#padLibs").innerHTML = ""; $("#padOpts").innerHTML = ""; $("#padLink").hidden = true;
    $("#padClose").hidden = true; $("#padIcon").style.background = ""; $("#padNow").hidden = true;
    renderZap(); return;
  }
  $("#padIcon").textContent = it.icon || "📦";
  $("#padIcon").style.background = `hsla(${hue(it.category)},100%,60%,.18)`;
  $("#padName").textContent = it.name;
  $("#padClose").hidden = false;
  const fit = fits(it); const dev = currentDevice();
  const chipsTxt = it.chips && it.chips.length ? it.chips.map(c => S.chips[c] || c).join(" · ") : "any chip";
  if (fit === true) { fitEl.textContent = `✓ Ready for your ${dev.chip_label}`; fitEl.className = "pad-fit ok"; }
  else if (fit === false) { fitEl.textContent = `✖ Not for ${dev.chip_label} — needs ${chipsTxt}`; fitEl.className = "pad-fit bad"; }
  else { fitEl.textContent = `For ${chipsTxt}`; fitEl.className = "pad-fit"; }
  $("#padDesc").textContent = it.description;
  const link = $("#padLink");
  if (it.removable) { link.hidden = false; link.textContent = "remove ✖"; link.onclick = () => removePkg(it); }
  else if (it.homepage) { link.hidden = false; link.textContent = "docs ↗"; link.onclick = () => API.open_url(it.homepage); }
  else link.hidden = true;
  const libs = $("#padLibs"); libs.innerHTML = "";
  if (it.libraries && it.libraries.length) it.libraries.forEach(l => libs.append(h("span", {}, "📚 " + l)));
  renderOptions(it);
  renderNow(it);
  renderZap();
}

function renderOptions(it) {
  const form = $("#padOpts"); form.innerHTML = "";
  const saved = (S.settings.sketch_options || {})[it.id.split(":")[1]] || {};
  for (const o of it.options || []) {
    const val = saved[o.key] !== undefined ? saved[o.key] : (o.default !== undefined ? o.default : "");
    let input;
    if (o.type === "bool") input = h("input", { type: "checkbox", "data-key": o.key, checked: !!val && val !== "0", style: "height:18px;width:18px" });
    else if (o.type === "select") input = h("select", { "data-key": o.key },
      ...(o.choices || []).map(ch => h("option", { value: ch.value, selected: String(ch.value) === String(val) }, ch.label)));
    else input = h("input", { "data-key": o.key, type: o.type === "password" ? "password" : "text", value: val,
      placeholder: o.placeholder || "", inputmode: o.type === "int" ? "numeric" : undefined });
    form.append(h("label", { class: o.full ? "full" : "" }, o.label + (o.required ? " *" : ""), input, o.hint ? h("span", { class: "hint" }, o.hint) : null));
  }
}

function renderZap() {
  const btn = $("#zapBtn"); const it = selectedItem(); const dev = currentDevice();
  btn.classList.toggle("running", !!S.busy);
  let why = "";
  if (S.busy) { $("#zapText").textContent = "CANCEL"; why = `${S.busy.toLowerCase()} in progress — click to stop`; btn.disabled = false; }
  else {
    $("#zapText").textContent = "FLASH IT";
    if (!S.port) why = "plug in a board";
    else if (!it) why = "pick a firmware";
    else if (fits(it, dev) === false) why = `not compatible with ${dev.chip_label}`;
    else why = `${it.name} → ${dev ? dev.chip_label : S.port}`;
    btn.disabled = !S.port || !it || fits(it, dev) === false;
  }
  $("#zapWhy").textContent = why;
}

function renderKnobs() {
  $$("#baudCtl button").forEach(b => b.classList.toggle("on", +b.dataset.baud === +S.settings.baud));
  $("#optAutoId").checked = !!S.settings.auto_identify;
  $("#optMonitor").checked = !!S.settings.auto_monitor;
  $("#monBaud").value = String(S.settings.monitor_baud || 115200);
}

function renderTools() {
  $("#dlAllBtn").disabled = !!S.busy;
  if (!$("#toolsModal").hidden) renderTools();
  $("#identifyBtn").disabled = !S.port || !!S.busy; ["#viewBtn", "#bmBackup", "#bmWifi"].forEach(b => $(b).disabled = !S.port || !!S.busy);
  renderBanner();
}

/* ------------------------------------------------------------------ actions */
function select(id) {
  setTimeout(renderSuggest);
  S.selected = id;
  const it = selectedItem();
  $("#optErase").checked = !!(it && it.erase);
  renderCards(); renderPad();
}

async function run(promise) {
  const r = await promise;
  if (r && r.ok === false) toast("Hold on", r.error, "err");
  return r;
}

function collectOptions(it) {
  const values = {};
  for (const o of it.options || []) {
    const el = $(`#padOpts [data-key="${o.key}"]`);
    if (!el) continue;
    values[o.key] = o.type === "bool" ? el.checked : el.value.trim();
    if (o.required && !values[o.key]) { el.focus(); throw new Error(`Please fill in “${o.label}”.`); }
    if (o.type === "int" && values[o.key] !== "" && !/^-?\d+$/.test(values[o.key])) { el.focus(); throw new Error(`“${o.label}” must be a whole number.`); }
  }
  return values;
}

async function zap() {
  if (S.busy) { await API.cancel(); return; }
  const it = selectedItem(); if (!it || !S.port) return;
  let options;
  try { options = collectOptions(it); } catch (err) { toast("Missing info", err.message, "err"); return; }
  setTerm("log");
  $("#meter").classList.remove("err", "okall");
  const opts = { erase: $("#optErase").checked, baud: S.settings.baud, options };
  const many = espPorts();
  if ($("#optAll").checked && many.length > 1) {
    if (!confirm(`Flash ${it.name} to all ${many.length} boards (${many.join(", ")})?`)) return;
    log(`━━━ Flashing ${it.name} → ${many.length} boards ━━━`, "accent");
    run(API.upload_many(it.id, many, opts));
  } else {
    log(`━━━ Flashing ${it.name} → ${S.port} ━━━`, "accent");
    run(API.upload(it.id, S.port, opts));
  }
}

async function refreshItems() { S.items = await API.items(); renderTabs(); renderCards(); renderPad(); }
async function refreshLibState() { S.libState = await API.library_state(); renderBanner(); renderLibs(); }
async function saveSettings(patch) { S.settings = await API.save_settings(patch); renderKnobs(); }

async function removeUserLib(l) {
  if (!confirm(`Remove the uploaded library “${l.name}”? Its folder in library/arduino-libraries will be deleted.`)) return;
  const r = await run(API.remove_user_library(l.folder));
  if (r && r.ok) { toast("Removed", l.name, "ok"); refreshLibState(); }
}

async function removePkg(it) {
  if (!confirm(`Remove “${it.name}” from your library? Its folder and the copied files will be deleted.`)) return;
  const r = await run(API.remove_package(it.id));
  if (r && r.ok) { S.selected = null; await refreshItems(); }
}

/* ------------------------------------------------------------------ uploads */
const KIND_ICON = { firmware: "💾", sketch: "🧪", library: "📚", python: "🐍", esphome: "🏡", platformio: "🐜", espruino: "🟨", lua: "🌙" };
const KIND_FOOT = { sketch: "⚙ builds for your chip", platformio: "🐜 PlatformIO build", esphome: "🏡 ESPHome build",
  micropython: "🐍 copies to board", circuitpython: "🟣 copies to CIRCUITPY", espruino: "🟨 saves to Espruino", lua: "🌙 writes to NodeMCU" };
const OTA_METHOD_LABEL = { espota: "ArduinoOTA", http: "web updater", tasmota: "Tasmota", esphome: "ESPHome" };
function openOta() {
  const it = selectedItem(); if (!it) { toast("Flash over Wi-Fi", "Pick something to flash first.", "err"); return; }
  if (it.source === "python") { toast("Flash over Wi-Fi", "Scripts are copied over USB, not Wi-Fi.", "err"); return; }
  $("#otaWhat").textContent = it.name;
  const sel = $("#otaChip"); sel.innerHTML = "";
  ((it.chips && it.chips.length) ? it.chips : Object.keys(S.chips)).forEach(c => sel.append(h("option", { value: c }, S.chips[c] || c)));
  const dev = currentDevice(); if (dev && [...sel.options].some(o => o.value === dev.chip)) sel.value = dev.chip;
  $("#otaMethod").value = it.kind === "esphome" ? "esphome" : it.id === "fw:tasmota" || /tasmota/i.test(it.id) ? "tasmota" : it.source === "firmware" ? "http" : "espota";
  $("#otaStatus").textContent = ""; $("#otaGo").textContent = "Send";
  $("#otaModal").hidden = false;
  if (!S.busy) run(API.ota_scan());
}
function closeOta() { $("#otaModal").hidden = true; if (S.busy === "Wi-Fi flash") API.cancel(); }
function renderOtaList(devs) {
  const box = $("#otaList"); box.innerHTML = "";
  if (!devs.length) { box.append(h("small", { class: "none" }, "No boards found automatically. Type the address below (find it in your router or the board's serial output).")); return; }
  devs.forEach(d => box.append(h("button", { type: "button", class: "net",
    onclick: ev => { $("#otaIp").value = d.ip; if (d.method) $("#otaMethod").value = d.method;
      if (d.chip && [...$("#otaChip").options].some(o => o.value === d.chip)) $("#otaChip").value = d.chip;
      S.otaTarget = d; box.querySelectorAll(".net").forEach(b => b.classList.remove("on")); ev.currentTarget.classList.add("on"); } },
    h("span", { class: "bars" }, "📡"), `${d.name}  ·  ${d.ip}`, h("small", {}, `${OTA_METHOD_LABEL[d.method] || d.kind}${d.chip ? " · " + (S.chips[d.chip] || d.chip) : ""}`))));
}
function openWifi(port, name, scanNow = true) {
  S.wifiPort = port;
  $("#wifiBoard").textContent = name ? `${name} on ${portName(port)}` : portName(port);
  $("#wifiNets").innerHTML = ""; $("#wifiStatus").textContent = scanNow ? "" : "Waiting for the board to start…";
  $("#wifiStatus").className = "wifi-status busy";
  if (!$("#wifiSsid").value && S.settings.last_ssid) $("#wifiSsid").value = S.settings.last_ssid;
  $("#wifiPass").value = ""; $("#wifiGo").disabled = false; $("#wifiGo").textContent = "Connect";
  $("#wifiModal").hidden = false;
  if (scanNow) run(API.wifi_scan(port));
}
function closeWifi() { $("#wifiModal").hidden = true; if (S.busy === "Wi-Fi setup") API.cancel(); }
function onImprov(e) {
  if (e.networks) {
    const box = $("#wifiNets"); box.innerHTML = "";
    e.networks.slice(0, 12).forEach(n => {
      const bars = n.rssi > -55 ? "▂▄▆█" : n.rssi > -67 ? "▂▄▆_" : n.rssi > -78 ? "▂▄__" : "▂___";
      box.append(h("button", { type: "button", class: "net" + ($("#wifiSsid").value === n.ssid ? " on" : ""),
        onclick: ev => { $("#wifiSsid").value = n.ssid; box.querySelectorAll(".net").forEach(b => b.classList.remove("on"));
                         ev.currentTarget.classList.add("on"); $("#wifiPass").focus(); } },
        h("span", { class: "bars" }, bars), n.ssid, n.secure ? h("small", {}, "🔒") : ""));
    });
    if (!e.networks.length) box.append(h("small", { class: "none" }, "No list from the board. Type the network name below."));
  }
  if (e.connected) {
    const st = $("#wifiStatus"); st.className = "wifi-status ok"; st.innerHTML = "";
    st.append(`✓ Connected to ${e.ssid}. `);
    (e.urls || []).forEach(u => st.append(h("a", { href: "#", onclick: ev => { ev.preventDefault(); API.open_url(u); } }, u), " "));
    $("#wifiGo").textContent = "Done"; S.wifiConnected = true;
    toast("Wi-Fi connected", (e.urls && e.urls[0]) || e.ssid, "ok");
  }
}
// ---- what's on the board -------------------------------------------------------------
const GROUP_COLOR = { app: "var(--cyan)", nvs: "var(--lime)", fs: "var(--amber, #ffd93d)", ota: "var(--violet, #a78bfa)", other: "#8a8fa3", boot: "var(--pink)" };
const GROUP_LABEL = { boot: "Start-up", app: "Programs", nvs: "Settings", fs: "Files", ota: "OTA state", other: "Other data" };
function openView() {
  if (!S.port) { toast("What's on this board", "Plug in a board first.", "err"); return; }
  $("#viewModal").hidden = false;
  $("#viewBoard").textContent = (currentDevice() || {}).chip_label ? `${currentDevice().chip_label} · ${S.port}` : S.port;
  if (!S.contents || S.contents.port !== S.port) { S.contents = null; S.boardFiles = {}; renderContents(); readContents(); }
  else renderContents();
}
function readContents() {
  if (S.busy) { toast("Busy", `Wait for ${S.busy.toLowerCase()} to finish.`, "err"); return; }
  $("#viewStatus").textContent = "Connecting to the board…"; $("#viewStatus").className = "view-status";
  run(API.board_contents(S.port));
}
function closeView() { $("#viewModal").hidden = true; if (S.busy === "Board contents" || S.busy === "Board files") API.cancel(); }
function renderContents() {
  const c = S.contents, map = $("#viewMap"), list = $("#viewList"), legend = $("#viewLegend");
  map.innerHTML = ""; list.innerHTML = ""; legend.innerHTML = "";
  if (!c) { list.append(h("div", { class: "empty" }, "reading the board_")); return; }
  const total = c.flash_size || Math.max(...c.partitions.map(p => p.offset + p.size), 0x400000);
  const regions = [];
  if (c.bootloader) regions.push({ group: "boot", title: "Start-up code", label: "bootloader + partition table", offset: 0, size: Math.min(...c.partitions.map(p => p.offset), 0x10000) || 0x9000, used: null, note: `Bootloader (${c.bootloader.used ? sizeTxt(c.bootloader.used) : "unknown size"}) and the partition table that lists everything below.` });
  regions.push(...c.partitions);
  let pos = 0;
  regions.forEach((p, i) => {
    if (p.offset > pos) map.append(h("div", { class: "free", style: `flex:${p.offset - pos}`, title: `unused · ${sizeTxt(p.offset - pos)}` }));
    const used = p.used != null ? Math.min(100, p.used * 100 / p.size) : (p.group === "app" || p.group === "boot" ? 100 : 0);
    const cell = h("div", { style: `flex:${p.size};--c:${GROUP_COLOR[p.group] || GROUP_COLOR.other}`, title: `${p.title} · ${p.label} · ${sizeTxt(p.size)}`,
      onclick: () => { const el = list.children[i]; if (el) { el.scrollIntoView({ block: "nearest", behavior: "smooth" }); el.classList.add("on"); setTimeout(() => el.classList.remove("on"), 1200); } } },
      h("i", { style: `width:${used}%` }));
    map.append(cell); pos = Math.max(pos, p.offset + p.size);
  });
  if (total > pos) map.append(h("div", { class: "free", style: `flex:${total - pos}`, title: `not in any partition · ${sizeTxt(total - pos)}` }));
  [...new Set(regions.map(r => r.group))].forEach(g => legend.append(h("span", { style: `--c:${GROUP_COLOR[g] || GROUP_COLOR.other}` }, GROUP_LABEL[g] || g)));
  legend.append(h("span", { style: "--c:rgba(255,255,255,.15)" }, `${c.flash || sizeTxt(total)} flash`));
  (c.notes || []).forEach(n => list.append(h("div", { class: "vpart", style: "--c:var(--amber, #ffd93d)" }, h("small", {}, "⚠ " + n))));
  regions.forEach(p => list.append(renderPart(p, c)));
}
function sizeTxt(n) {
  if (n == null || isNaN(n)) return "?";
  return n >= 1048576 ? `${+(n / 1048576).toFixed(n % 1048576 ? 2 : 0)} MB` : n >= 1024 ? `${+(n / 1024).toFixed(n % 1024 ? 1 : 0)} KB` : `${n} B`;
}
function hex(n) { return "0x" + n.toString(16).padStart(6, "0"); }
function renderPart(p, c) {
  const box = h("div", { class: "vpart", style: `--c:${GROUP_COLOR[p.group] || GROUP_COLOR.other}` });
  box.append(h("div", { class: "vpart-head" }, h("b", {}, p.title), h("code", {}, `${p.label} · ${hex(p.offset)}`),
    p.running ? h("span", { class: "badge" }, "RUNNING") : null, p.encrypted ? h("span", { class: "badge" }, "ENCRYPTED") : null,
    h("span", { class: "size" }, p.used != null && p.size ? `${sizeTxt(p.used)} of ${sizeTxt(p.size)}` : sizeTxt(p.size))));
  if (p.app) {
    const a = p.app;
    if (a.empty) box.append(h("small", {}, "Empty: no program in this slot."));
    else {
      box.append(h("div", { class: "app-line" }, a.label + (a.project && !a.label.includes(a.project) ? ` · ${a.project}` : "") + (a.version && !a.label.includes(a.version) ? ` ${a.version}` : "")));
      const bits = [a.built && `built ${a.built}`, a.idf && `ESP-IDF ${a.idf}`].filter(Boolean);
      if (bits.length) box.append(h("small", {}, bits.join(" · ")));
    }
  }
  if (p.note) box.append(h("small", {}, p.note));
  if (p.used != null && p.size) box.append(h("div", { class: "vbar" }, h("i", { style: `width:${Math.min(100, p.used * 100 / p.size)}%` })));
  if (p.settings) {
    if (!p.settings.length) box.append(h("small", {}, "No saved settings."));
    else {
      const t = h("table", { class: "vtable" }); let open = p.settings.length <= 8;
      const btn = h("button", { class: "ghost-btn slim", type: "button", onclick: () => { open = !open; t.hidden = !open; btn.textContent = open ? "Hide settings" : `Show ${p.settings.length} saved settings`; } },
        open ? "Hide settings" : `Show ${p.settings.length} saved settings`);
      p.settings.forEach(x => t.append(h("tr", {}, h("td", {}, `${x.namespace} / ${x.key}`), h("td", { class: x.secret ? "secret" : "" }, (x.secret ? "🔒 " : "") + String(x.value)),
        h("td", {}, x.type + (x.size ? ` · ${x.size} B` : "")))));
      t.hidden = !open; box.append(btn, t);
      if (p.settings.some(x => x.secret)) box.append(h("small", {}, "🔒 Passwords and keys are hidden. The app never shows or saves them."));
    }
  }
  if (p.group === "fs") {
    const got = (S.boardFiles || {})[p.label];
    if (p.format === "empty") box.append(h("small", {}, "Empty: no files yet."));
    else if (p.format === "fat") box.append(h("small", {}, "FAT filesystem: the app can't list these files yet."));
    else if (!got) box.append(h("button", { class: "solid-btn slim", type: "button", disabled: !!S.busy,
      onclick: () => { $("#viewStatus").textContent = "Reading files…"; run(API.board_files(c.port, { label: p.label, offset: p.offset, size: p.size, subtype: p.subtype || 0 })); } },
      `📂 Show files (reads ${sizeTxt(p.size)}, about ${Math.max(2, Math.round(p.size * 10 / (S.settings.baud || 460800) * 1.3))} s)`));
    else box.append(renderFiles(got));
  }
  return box;
}
function renderFiles(got) {
  const wrap = h("div", {});
  if (!got.files.length) { wrap.append(h("small", {}, "No files.")); return wrap; }
  const pre = h("pre", {}, "Pick a file to see what's in it."); const ul = h("ul", {});
  got.files.forEach(f => ul.append(h("li", { onclick: ev => {
    ul.querySelectorAll("li").forEach(li => li.classList.remove("on")); ev.currentTarget.classList.add("on");
    pre.textContent = f.text != null ? f.text + (f.truncated ? "\n… (only the start is shown)" : "") : `Binary file, ${sizeTxt(f.size)}. Open the folder to use it.`; } },
    "📄 " + f.path, h("span", {}, sizeTxt(f.size)))));
  wrap.append(h("div", { class: "vfiles" }, ul, pre),
    h("button", { class: "ghost-btn slim", type: "button", onclick: async () => { const r = await API.open_board_files(got.folder); if (r && r.ok === false) toast("Files", r.error, "err"); } }, "📁 Open a copy of these files"),
    h("small", {}, `${got.files.length} file${got.files.length > 1 ? "s" : ""} · ${sizeTxt(got.files.reduce((n, f) => n + f.size, 0))} · ${got.format}`));
  return wrap;
}

// ---- ESP-NOW link ----------------------------------------------------------------------
function renderNow(it) {
  const box = $("#padNow"); box.innerHTML = "";
  const n = it && it.espnow; box.hidden = !n; if (!n) return;
  const fp = k => k ? h("span", { class: "fp", title: `${k.name} in ${k.file}:${k.line}. This is a fingerprint, not the key: matching fingerprints mean matching keys.` }, k.fp) : h("span", { class: "warn" }, "none");
  box.append(h("div", {}, h("b", {}, "📶 ESP-NOW link"), ` · channel ${n.channel || "?"}` + (n.tag ? ` · tag ${n.tag}` : "")),
    h("div", {}, "🔐 PMK ", fp(n.pmk), "  LMK ", fp(n.lmk)));
  if (n.paired.length) box.append(h("div", { class: "ok" }, "✓ Pairs with " + n.paired.map(p => p.name).join(", ")));
  else if (n.pmk || n.lmk) box.append(h("div", { class: "warn" }, "No other project in your library has these keys."));
  n.near.forEach(x => box.append(h("div", { class: "warn" }, `⚠ ${x.name}: different ${x.differs.join(", ")}, so they won't talk.`)));
  n.warnings.forEach(w => box.append(h("div", { class: "warn" }, "⚠ " + w)));
  const lines = h("pre", { hidden: true });
  box.append(h("div", { class: "now-actions" },
    n.editable ? h("button", { class: "solid-btn slim", type: "button", disabled: !!S.busy, onclick: () => openKeys(it) }, "🔗 Pair boards…") : null,
    n.editable ? h("button", { class: "ghost-btn slim", type: "button", disabled: !!S.busy, title: "New random keys for this project and the ones it pairs with. Flash the boards afterwards.",
      onclick: () => regenKeys(it) }, "🔄 Regenerate keys") : null,
    h("button", { class: "ghost-btn slim", type: "button", onclick: async ev => {
      if (!lines.hidden) { lines.hidden = true; ev.target.textContent = "Show the lines"; return; }
      const r = await API.espnow_lines(it.id); if (!r || !r.ok) { toast("ESP-NOW", (r && r.error) || "Couldn't read them.", "err"); return; }
      lines.textContent = r.lines.map(l => `${l.file}:${l.line}   ${l.text}`).join("\n"); lines.hidden = false; ev.target.textContent = "Hide the lines"; } },
      "Show the lines")), lines);
}
function openKeys(it) {
  S.keysFor = it;
  const all = S.items.filter(x => x.espnow && x.espnow.editable);
  const partners = [it.id, ...it.espnow.paired.map(p => p.id), ...it.espnow.near.map(p => p.id)].filter((v, i, a) => a.indexOf(v) === i);
  // boards plugged in now: one row each, with a project picker
  const box = $("#pairBoards"); box.innerHTML = "";
  const ports = espPorts();
  if (ports.length < 2) box.append(h("div", { class: "pair-note" }, ports.length
    ? `Only one board (${portName(ports[0])}) is plugged in. Plug in the other board too: pairing flashes them at the same time.`
    : "No boards are plugged in. Plug in both boards to pair them."));
  ports.forEach((port, i) => {
    const dev = (S.devices || {})[port];
    const sel = h("select", { "data-port": port }, h("option", { value: "" }, "— leave this board alone —"),
      ...all.map(x => h("option", { value: x.id, selected: x.id === (partners[i] || partners[0]) }, `${x.icon || "📦"} ${x.name}`)));
    box.append(h("div", { class: "pair-row" }, h("span", {}, "🔌"),
      h("div", {}, h("b", {}, portName(port)), h("small", {}, dev ? `${dev.chip_label}${dev.mac ? " · " + dev.mac : ""}` : "not identified yet")), sel));
  });
  $("#pairGo").disabled = ports.length < 2;
  // where the keys come from
  const src = $("#keysSource"); src.innerHTML = "";
  src.append(h("option", { value: "" }, "Make new random keys (safest)"));
  S.items.filter(x => x.espnow && (x.espnow.pmk || x.espnow.lmk)).forEach(x =>
    src.append(h("option", { value: x.id }, `Copy the keys in ${x.name} (${x.espnow.pmk ? x.espnow.pmk.fp : "—"}/${x.espnow.lmk ? x.espnow.lmk.fp : "—"})`)));
  // keys-only list
  const list = $("#keysList"); list.innerHTML = "";
  all.forEach(x => list.append(h("label", {}, h("input", { type: "checkbox", value: x.id, checked: partners.includes(x.id) }), `${x.icon || "📦"} ${x.name}`,
    h("small", {}, `channel ${x.espnow.channel || "?"} · ${x.espnow.pmk ? x.espnow.pmk.fp : "—"}/${x.espnow.lmk ? x.espnow.lmk.fp : "—"}`))));
  const sel = $("#keysChan"); sel.innerHTML = "";
  sel.append(h("option", { value: "keep" }, `Keep (${it.espnow.channel || "as in the code"})`));
  for (let ch = 1; ch <= 13; ch++) sel.append(h("option", { value: ch }, `Channel ${ch}`));
  $("#keysStatus").textContent = ""; $("#keysStatus").className = "wifi-status"; $("#keysGo").disabled = false;
  $("#pairGo").textContent = "🔗 Pair and flash";
  $("#keysModal").hidden = false;
}
async function regenKeys(it) {
  const n = it.espnow;
  const group = [it, ...n.paired.map(p => S.items.find(x => x.id === p.id)).filter(x => x && x.espnow && x.espnow.editable)];
  const names = group.map(x => x.name);
  if (!confirm(`Make new random ESP-NOW keys for ${names.join(" and ")}?\n\n`
    + (group.length > 1 ? "They all get the same new keys, so they still pair with each other. " : "")
    + "Boards running the old keys won't hear them any more, so flash "
    + (group.length > 1 ? "every one of these boards" : "this board") + " again afterwards.\n\n"
    + "To flash them now in one go, use Pair boards instead.")) return;
  const r = await API.espnow_new_keys(group.map(x => x.id), "keep", null);
  if (!r || !r.ok) { toast("ESP-NOW", (r && r.error) || "Couldn't make new keys.", "err"); return; }
  toast("🔄 New keys made", `${names.join(" and ")} now share fingerprint ${r.fp}. Flash ${group.length > 1 ? "each board" : "the board"} again.`, "ok", 9000);
  setTerm("log");
}
async function pairBoards() {
  if (S.busy === "Pairing") { API.cancel(); return; }
  const pairs = [...$$("#pairBoards select")].filter(s => s.value).map(s => ({ port: s.dataset.port, item: s.value }));
  const st = $("#keysStatus");
  if (pairs.length < 2) { st.textContent = "Choose a project for at least two boards."; st.className = "wifi-status err"; return; }
  const names = Object.fromEntries(S.items.map(i => [i.id, i.name]));
  const source = $("#keysSource").value;
  if (!confirm((source ? `Copy the keys in ${names[source]} into these projects and flash:` : "Make new keys and flash:") + "\n\n"
    + pairs.map(p => `  ${portName(p.port)}  ←  ${names[p.item]}`).join("\n")
    + "\n\nAny other board with different keys won't be able to talk to these.")) return;
  setTerm("log");
  const r = await run(API.espnow_pair(pairs, $("#keysChan").value, { baud: S.settings.baud, erase: false }, source || null));
  if (r && r.ok === false) { st.textContent = "⚠ " + r.error; st.className = "wifi-status err"; }
}
async function makeKeys() {
  const ids = [...$$("#keysList input:checked")].map(i => i.value);
  if (!ids.length) { $("#keysStatus").textContent = "Tick at least one project."; return; }
  if (ids.length === 1 && !$("#keysSource").value && !confirm("Only one project is ticked. Boards running other projects won't be able to talk to it until they get the same keys. Carry on?")) return;
  $("#keysGo").disabled = true;
  const r = await API.espnow_new_keys(ids, $("#keysChan").value, $("#keysSource").value || null);
  if (!r || !r.ok) { $("#keysStatus").textContent = "⚠ " + ((r && r.error) || "Something went wrong."); $("#keysStatus").className = "wifi-status err"; $("#keysGo").disabled = false; return; }
  $("#keysModal").hidden = true;
  toast("🔑 Keys updated", `${r.changed.map(c => c.name).join(" and ")} now share fingerprint ${r.fp}. Flash every one of them again.`, "ok", 9000);
  setTerm("log");
}

function openTools() { renderTools(); $("#toolsModal").hidden = false; }
function closeTools() { $("#toolsModal").hidden = true; }
function fmtBytes(txt) { const m = /^(\d+)\s*([KM])B/i.exec(txt || ""); return m ? (+m[1]) * (m[2].toUpperCase() === "M" ? 1048576 : 1024) : 0; }
function renderTools() {
  const dev = currentDevice(); const can = !!S.port && !S.busy;
  $("#toolsBoard").textContent = dev ? `${dev.chip_label} on ${portName(S.port)}` : S.port ? portName(S.port) : "no board";
  const sec = $("#secRow"); sec.innerHTML = "";
  const chip = (on, label) => h("span", { class: `sec ${on === true ? "on" : on === false ? "off" : "na"}` },
    `${on === true ? "🔒" : on === false ? "🔓" : "❔"} ${label} ${on === true ? "ON" : on === false ? "off" : "unknown"}`);
  if (!dev) sec.append(h("span", { class: "sec na" }, "Plug in a board to see its security status"));
  else if (dev.checking) sec.append(h("span", { class: "sec na" }, "Checking security status…"));
  else if (!dev.security) sec.append(h("span", { class: "sec na" }, dev.chip === "esp32" || dev.chip === "esp8266"
    ? `🛡 ${dev.chip_label} can't report its security status (only newer chips can)` : "🛡 Security status not checked: press ↻ on the board panel"));
  else if (dev.security.secure_download) sec.append(h("span", { class: "sec on" }, "🔒 Secure Download Mode: only signed firmware can be written"));
  else { sec.append(chip(dev.security.flash_encryption, "Flash encryption")); sec.append(chip(dev.security.secure_boot, "Secure boot")); }
  const size = dev ? fmtBytes(dev.flash) : 0; const baud = S.settings.baud || 460800;
  $("#backupNote").textContent = "Saves everything on the board's flash into My Uploads. Flash it later to put the board back exactly as it was."
    + (size ? ` ${dev.flash}, about ${Math.max(1, Math.round(size * 10 / baud / 60))} min at this speed.` : "");
  const nvs = dev && (dev.partitions || []).filter(p => p.type === 1 && p.subtype === 2);
  $("#resetNote").textContent = "Erases saved Wi-Fi passwords and preferences (the NVS partition) but keeps the program."
    + (!dev ? "" : nvs && nvs.length ? ` ${nvs.map(p => `${p.label} · ${Math.round(p.size / 1024)} KB`).join(", ")}.`
      : dev.checking ? " Checking the board…" : " No settings partition found on this board.");
  $("#tBackup").disabled = !can; $("#tWipe").disabled = !can; $("#tRam").disabled = !can; $("#tView").disabled = !can;
  $("#tReset").disabled = !can || !(nvs && nvs.length);
}
function openUpload() { $("#uploadModal").hidden = false; }
function closeUpload() { $("#uploadModal").hidden = true; }

async function pickUpload(folder) {
  const r = await API.pick_upload(folder);
  if (r && r.ok === false && !r.cancelled && r.error) toast("Upload", r.error, "err");
}

function showUploadResults(results) {
  openUpload();
  const box = $("#upResults"); box.hidden = false; box.innerHTML = "";
  results.forEach((r, i) => {
    const clickable = r.id && r.status !== "skipped";
    const row = h(clickable ? "button" : "div", { class: "up-row", style: `animation-delay:${i * 60}ms`,
      title: clickable ? "Show it" : "",
      onclick: clickable ? async () => { closeUpload(); S.tab = "custom"; S.filter = "all"; await refreshItems(); renderFilters(); select(r.id); } : null },
      h("span", { class: `st ${r.status}` }, r.status.toUpperCase()),
      h("span", { class: "ic" }, r.status === "skipped" ? "⚠️" : KIND_ICON[r.kind] || "📦"),
      h("div", {}, h("b", {}, r.name), h("small", {}, r.detail), r.where ? h("code", {}, "→ " + r.where) : ""));
    box.append(row);
  });
  const ok = results.filter(r => r.status !== "skipped").length, bad = results.length - ok;
  if (ok) toast("Uploaded", `${ok} added to your library${bad ? ` · ${bad} skipped` : ""}`, "ok");
  else toast("Nothing added", "See the upload panel for why.", "err");
  if (results.some(r => r.kind === "library")) refreshLibState();
}

function bindDragDrop() {
  let depth = 0;
  const hasFiles = e => [...(e.dataTransfer?.types || [])].includes("Files");
  const overlay = $("#dropOverlay");
  window.addEventListener("dragenter", e => { if (!hasFiles(e)) return; depth++; overlay.hidden = false; });
  window.addEventListener("dragleave", e => { if (!hasFiles(e)) return; if (--depth <= 0) { depth = 0; overlay.hidden = true; } });
  window.addEventListener("dragover", e => { if (hasFiles(e)) { e.preventDefault(); e.dataTransfer.dropEffect = "copy"; } });
  window.addEventListener("drop", e => {
    depth = 0; overlay.hidden = true;
    if (!hasFiles(e)) return;
    e.preventDefault();  // the Python side receives the real file paths
    toast("Sorting…", `${e.dataTransfer.files.length} item(s) dropped`, "", 2000);
    if (API.__demo) API.upload_files([...e.dataTransfer.files].map(f => f.name));
  });
}

/* ------------------------------------------------------------------ terminal */
const ts = () => new Date().toTimeString().slice(0, 8);
function log(text, level = "info") {
  const scr = $("#logScreen"); const stick = scr.scrollTop + scr.clientHeight >= scr.scrollHeight - 30;
  scr.append(h("div", { class: `l-${level}` }, h("span", { class: "ts" }, ts()), text));
  while (scr.childElementCount > 2500) scr.firstChild.remove();
  if (stick) scr.scrollTop = scr.scrollHeight;
}
const logSys = t => log(t, "sys");
/* ------------------------------------------------------------------ serial plotter */
const PLOT = { series: new Map(), buf: "", n: 0, paused: false, queued: false, MAX: 400 };
const PLOT_COLORS = ["#29f6ff", "#ff4fd8", "#b6ff3b", "#ffd93d", "#a78bfa", "#ff8a3d", "#5cf2a5", "#ff6b81"];
function plotFeed(text) {
  if (PLOT.paused) return;
  PLOT.buf += text;
  const re = /\r?\n|\r/g; let m, last = 0;
  while ((m = re.exec(PLOT.buf))) { plotLine(PLOT.buf.slice(last, m.index)); last = m.index + m[0].length; }
  PLOT.buf = PLOT.buf.slice(last); if (PLOT.buf.length > 4000) PLOT.buf = "";
}
function plotLine(line) {
  line = line.trim(); if (!line || line.length > 300) return;
  let vals = [];
  const pairs = [...line.matchAll(/([A-Za-z_][\w%°/.-]*(?: [A-Za-z_][\w%°/.-]*)?)\s*[:=]\s*(-?\d+(?:\.\d+)?(?:[eE]-?\d+)?)/g)];
  if (pairs.length) vals = pairs.map(p => [p[1], +p[2]]);
  else if (/^[-+\d.eE\s,;\t]+$/.test(line)) vals = (line.match(/-?\d+(?:\.\d+)?(?:[eE]-?\d+)?/g) || []).map((v, i) => [`value ${i + 1}`, +v]);
  if (!vals.length || vals.length > 8) return;
  PLOT.n++;
  for (const [k, v] of vals) {
    if (!Number.isFinite(v)) continue;
    if (!PLOT.series.has(k)) { if (PLOT.series.size >= 8) continue; PLOT.series.set(k, { pts: [], color: PLOT_COLORS[PLOT.series.size] }); }
    const s = PLOT.series.get(k); s.pts.push([PLOT.n, v]); if (s.pts.length > PLOT.MAX) s.pts.shift();
  }
  if (!PLOT.queued) { PLOT.queued = true; requestAnimationFrame(drawPlot); }
}
function drawPlot() {
  PLOT.queued = false;
  $("#plotCount").textContent = PLOT.series.size ? PLOT.series.size : "";
  $("#plotEmpty").hidden = PLOT.series.size > 0;
  if (S.term !== "plot") return;
  const cv = $("#plotCanvas"), box = cv.parentElement, dpr = window.devicePixelRatio || 1;
  const W = box.clientWidth, H = box.clientHeight; if (!W || !H) return;
  if (cv.width !== W * dpr || cv.height !== H * dpr) { cv.width = W * dpr; cv.height = H * dpr; cv.style.width = W + "px"; cv.style.height = H + "px"; }
  const g = cv.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
  const all = [...PLOT.series.values()].flatMap(s => s.pts); if (!all.length) return;
  const x1 = PLOT.n, x0 = Math.max(1, x1 - PLOT.MAX + 1);
  let lo = Math.min(...all.map(p => p[1])), hi = Math.max(...all.map(p => p[1]));
  if (hi === lo) { hi += 1; lo -= 1; } const pad = (hi - lo) * .08; hi += pad; lo -= pad;
  const L = 52, R = 10, T = 30, B = 14, X = x => L + (x - x0) / Math.max(1, x1 - x0) * (W - L - R), Y = y => T + (hi - y) / (hi - lo) * (H - T - B);
  g.font = "10px " + getComputedStyle(document.body).getPropertyValue("--mono"); g.fillStyle = "rgba(255,255,255,.45)"; g.strokeStyle = "rgba(255,255,255,.07)"; g.lineWidth = 1;
  for (let i = 0; i <= 4; i++) { const v = lo + (hi - lo) * i / 4, y = Y(v); g.beginPath(); g.moveTo(L, y); g.lineTo(W - R, y); g.stroke();
    g.fillText(Math.abs(v) >= 1000 ? v.toExponential(1) : +v.toFixed(Math.abs(hi - lo) < 10 ? 2 : 1), 4, y + 3); }
  for (const s of PLOT.series.values()) {
    if (!s.pts.length) continue; g.strokeStyle = s.color; g.lineWidth = 1.8; g.beginPath();
    s.pts.forEach(([x, y], i) => i ? g.lineTo(X(x), Y(y)) : g.moveTo(X(x), Y(y))); g.stroke();
  }
  const leg = $("#plotLegend"); leg.innerHTML = "";
  for (const [k, s] of PLOT.series) leg.append(h("span", { style: `--c:${s.color}` }, h("i", {}), k, h("b", {}, s.pts.length ? String(+s.pts[s.pts.length - 1][1].toFixed(3)) : "")));
}
function serialWrite(text) {
  plotFeed(text);
  const scr = $("#serialScreen"); const stick = scr.scrollTop + scr.clientHeight >= scr.scrollHeight - 30;
  scr.append(document.createTextNode(text));
  if (scr.textContent.length > 300000) scr.textContent = scr.textContent.slice(-200000);
  if (stick) scr.scrollTop = scr.scrollHeight;
}
function serialSys(t) { const scr = $("#serialScreen"); scr.append(h("div", { class: "l-sys" }, t)); scr.scrollTop = scr.scrollHeight; }
function setTerm(which) {
  S.term = which;
  $$(".term-tabs > button").forEach(b => b.classList.toggle("on", b.dataset.term === which));
  $("#logScreen").hidden = which !== "log"; $("#serialScreen").hidden = which !== "serial";
  $("#serialForm").hidden = which !== "serial" && which !== "plot"; $("#plotScreen").hidden = which !== "plot";
  if (which === "plot") requestAnimationFrame(drawPlot);
}

/* ------------------------------------------------------------------ toasts + confetti */
function toast(title, body, kind = "", ms = 4500) {
  const t = h("div", { class: `toast ${kind}` }, h("b", {}, title), body || "");
  $("#toasts").append(t);
  setTimeout(() => { t.classList.add("out"); setTimeout(() => t.remove(), 300); }, ms);
}

function confetti() {
  const cv = $("#confetti"); const ctx = cv.getContext("2d");
  cv.width = innerWidth; cv.height = innerHeight;
  const btn = $("#zapBtn").getBoundingClientRect();
  const colors = ["#ff3df2", "#29f6ff", "#b6ff3b", "#ffb13b", "#8b5cff", "#ffffff"];
  const parts = Array.from({ length: 170 }, () => ({
    x: btn.left + btn.width / 2, y: btn.top + 10, vx: (Math.random() - .5) * 18, vy: -Math.random() * 19 - 6,
    r: Math.random() * 6 + 3, c: colors[Math.floor(Math.random() * colors.length)], a: Math.random() * 6, va: (Math.random() - .5) * .4,
    shape: Math.random() < .3 ? "bolt" : "rect",
  }));
  let frame = 0;
  (function tick() {
    ctx.clearRect(0, 0, cv.width, cv.height);
    for (const p of parts) {
      p.vy += .45; p.vx *= .99; p.x += p.vx; p.y += p.vy; p.a += p.va;
      ctx.save(); ctx.translate(p.x, p.y); ctx.rotate(p.a); ctx.fillStyle = p.c;
      if (p.shape === "bolt") { ctx.font = `${p.r * 3}px serif`; ctx.fillText("⚡", 0, 0); }
      else ctx.fillRect(-p.r, -p.r / 2, p.r * 2, p.r);
      ctx.restore();
    }
    if (frame++ < 160) requestAnimationFrame(tick); else ctx.clearRect(0, 0, cv.width, cv.height);
  })();
}

/* ------------------------------------------------------------------ wiring */
function bindUI() {
  $("#tabs").addEventListener("click", e => {
    const b = e.target.closest("button"); if (!b) return;
    S.tab = b.dataset.tab; S.filter = "all"; wantAnim();
    renderTabs(); renderFilters(); renderCards(); renderLibs();
    if (S.tab === "libraries") refreshLibState();
  });
  $("#search").addEventListener("input", e => { S.search = e.target.value.trim(); wantAnim(); renderCards(); renderLibs(); });
  $("#portSel").addEventListener("change", e => { S.port = e.target.value || null; renderDevice(); renderFilters(); renderCards(); renderPad(); renderTools(); });
  $("#identifyBtn").addEventListener("click", () => S.port && run(API.identify(S.port)));
  $("#zapBtn").addEventListener("click", zap);
  $("#baudCtl").addEventListener("click", e => { const b = e.target.closest("button"); if (b) saveSettings({ baud: +b.dataset.baud }); });
  $("#optAutoId").addEventListener("change", e => saveSettings({ auto_identify: e.target.checked }));
  $("#optMonitor").addEventListener("change", e => saveSettings({ auto_monitor: e.target.checked }));
  $("#dlAllBtn").addEventListener("click", () => { setTerm("log"); run(API.download_all()); });
  $("#toolsBtn").addEventListener("click", openTools);
  $("#toolsDone").addEventListener("click", closeTools);
  $("#toolsModal").addEventListener("click", e => { if (e.target.id === "toolsModal") closeTools(); });
  $("#tBackup").addEventListener("click", () => { closeTools(); setTerm("log"); run(API.backup(S.port)); });
  $("#viewBtn").addEventListener("click", openView);
  $("#bmBackup").addEventListener("click", () => $("#tBackup").click());
  $("#bmWifi").addEventListener("click", () => $("#tWifi").click());
  $("#tView").addEventListener("click", () => { closeTools(); openView(); });
  $("#viewClose").addEventListener("click", closeView);
  $("#viewAgain").addEventListener("click", () => { S.boardFiles = {}; readContents(); });
  $("#viewModal").addEventListener("click", e => { if (e.target.id === "viewModal") closeView(); });
  $("#keysClose").addEventListener("click", () => { $("#keysModal").hidden = true; });
  $("#keysGo").addEventListener("click", makeKeys);
  $("#pairGo").addEventListener("click", pairBoards);
  $("#keysModal").addEventListener("click", e => { if (e.target.id === "keysModal") $("#keysModal").hidden = true; });
  $("#tRam").addEventListener("click", async () => { const r = await API.run_from_ram(S.port); if (r && r.cancelled) return; closeTools(); setTerm("log"); run(Promise.resolve(r)); });
  $("#tReset").addEventListener("click", () => {
    if (confirm(`Reset the saved settings on the board at ${S.port}? Saved Wi-Fi passwords and preferences are erased; the program stays.`)) {
      closeTools(); setTerm("log"); run(API.reset_settings(S.port));
    }
  });
  $("#tWipe").addEventListener("click", () => { closeTools(); wipeBoard(); });
  $("#tWifi").addEventListener("click", () => { closeTools(); const d = currentDevice(); openWifi(S.port, d && d.current && d.current.label); });
  $("#wifiSkip").addEventListener("click", closeWifi);
  $("#otaBtn").addEventListener("click", openOta);
  $("#scrBtn").addEventListener("click", openScreen);
  $("#tScreen").addEventListener("click", () => { $("#toolsModal").hidden = true; openScreen(); });
  $("#scrClose").addEventListener("click", () => { $("#scrModal").hidden = true; });
  $("#scrType").addEventListener("change", () => { scrFillScreen(false); scrPins(true); });
  $("#scrSize").addEventListener("change", () => scrCheck());
  $("#scrHeader").addEventListener("change", () => scrPins(false));
  $("#scrAddr").addEventListener("change", () => scrCheck());
  $("#scrChipSel").addEventListener("change", e => { S.scr.chip = e.target.value; scrPins(true); });
  $("#scrSuggest").addEventListener("click", () => scrPins(true));
  $("#scrProject").addEventListener("change", () => {
    const id = $("#scrProject").value, saved = id && S.scr.cat.saved[id.split(":")[1]];
    if (saved) { S.scr.setup = JSON.parse(JSON.stringify(saved)); $("#scrType").value = saved.screen; scrFillScreen(true); scrPins(false); }
    else scrPlan();
  });
  $("#scrGo").addEventListener("click", scrGo);
  $("#scrFromBoard").addEventListener("click", scrFromBoard);
  $("#plotPause").addEventListener("click", e => { PLOT.paused = !PLOT.paused; e.currentTarget.textContent = PLOT.paused ? "▶ Resume" : "⏸ Pause"; });
  $("#plotClear").addEventListener("click", () => { PLOT.series.clear(); PLOT.n = 0; drawPlot(); $("#plotLegend").innerHTML = ""; });
  window.addEventListener("resize", () => { if (S.term === "plot") requestAnimationFrame(drawPlot); });
  $("#otaClose").addEventListener("click", closeOta);
  $("#otaRescan").addEventListener("click", () => { if (!S.busy) run(API.ota_scan()); });
  $("#otaModal").addEventListener("click", e => { if (e.target.id === "otaModal") closeOta(); });
  $("#otaForm").addEventListener("submit", async e => {
    e.preventDefault();
    if (S.busy) { if (S.busy === "Wi-Fi flash") API.cancel(); return; }
    const it = selectedItem(); if (!it) return;
    const ip = $("#otaIp").value.trim(); if (!ip) { $("#otaIp").focus(); return; }
    let options = {};
    try { options = collectOptions(it); } catch (err) { $("#otaStatus").textContent = "⚠ " + err.message; return; }
    const t = S.otaTarget && S.otaTarget.ip === ip ? S.otaTarget : {};
    setTerm("log");
    run(API.ota_flash(it.id, { ip, name: t.name, port: t.port, chip: $("#otaChip").value, method: $("#otaMethod").value,
      password: $("#otaPass").value }, { options }));
  });
  $("#wifiRescan").addEventListener("click", () => { if (!S.busy) run(API.wifi_scan(S.wifiPort)); });
  $("#wifiShow").addEventListener("click", () => { const i = $("#wifiPass"); i.type = i.type === "password" ? "text" : "password"; });
  $("#wifiModal").addEventListener("click", e => { if (e.target.id === "wifiModal") closeWifi(); });
  $("#wifiForm").addEventListener("submit", async e => {
    e.preventDefault();
    if ($("#wifiGo").textContent === "Done") { S.wifiConnected = false; closeWifi(); return; }
    if (S.busy) return;
    const ssid = $("#wifiSsid").value.trim(); if (!ssid) { $("#wifiSsid").focus(); return; }
    $("#wifiGo").disabled = true;
    const r = await run(API.wifi_setup(S.wifiPort, ssid, $("#wifiPass").value));
    if (r && r.ok === false) $("#wifiGo").disabled = false;
  });
  const wipeBoard = () => {
    if (!S.port) return;
    if (confirm(`Erase EVERYTHING on the board at ${S.port}? Its current firmware and saved settings will be gone.`)) { setTerm("log"); run(API.erase(S.port)); }
  };

  $$(".term-tabs > button").forEach(b => b.addEventListener("click", () => setTerm(b.dataset.term)));
  $("#termClear").addEventListener("click", () => { (S.term === "log" ? $("#logScreen") : $("#serialScreen")).innerHTML = ""; });
  $("#monBaud").addEventListener("change", e => saveSettings({ monitor_baud: +e.target.value }));
  $("#monToggle").addEventListener("click", async () => {
    if (S.monitor.state === "open" || S.monitor.state === "opening") return API.monitor_stop();
    if (!S.port) return toast("No board", "Plug in a board first.", "err");
    setTerm("serial"); run(API.monitor_start(S.port, +$("#monBaud").value));
  });
  $("#serialForm").addEventListener("submit", e => {
    e.preventDefault(); const v = $("#serialInput").value; if (!v) return;
    API.monitor_send(v); serialSys(`» ${v}`); $("#serialInput").value = "";
  });

  // uploads
  $("#uploadBtn").addEventListener("click", openUpload);
  $("#upFiles").addEventListener("click", () => pickUpload(false));
  $("#linkForm").addEventListener("submit", async e => {
    e.preventDefault();
    if (S.busy) { if ($("#linkGo").textContent === "Cancel") await API.cancel(); return; }
    const url = $("#linkInput").value.trim(); if (!url) { $("#linkInput").focus(); return; }
    $("#linkStatus").textContent = "Starting…"; $("#linkStatus").className = "";
    const r = await run(API.import_link(url));
    if (r && r.ok === false) $("#linkStatus").textContent = "";
  });
  $("#upFolder").addEventListener("click", () => pickUpload(true));
  $("#upOpenFolder").addEventListener("click", () => API.open_folder("library"));
  $("#upDone").addEventListener("click", closeUpload);
  $("#padClose").addEventListener("click", () => { if (!S.busy) select(null); });
  $("#uploadModal").addEventListener("click", e => { if (e.target.id === "uploadModal") closeUpload(); });
  bindDragDrop();
  document.addEventListener("keydown", e => {
    if (e.key === "Escape") {
      if (!$("#scrModal").hidden) $("#scrModal").hidden = true;
      else if (!$("#otaModal").hidden) closeOta();
      else if (!$("#wifiModal").hidden) closeWifi();
      else if (!$("#toolsModal").hidden) closeTools();
      else if (!$("#uploadModal").hidden) closeUpload();
      else if (S.selected && !S.busy && !/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName || "")) select(null);
      else if (/^(INPUT|TEXTAREA)$/.test(document.activeElement?.tagName || "")) document.activeElement.blur();
    }
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) zap();
  });
}

/* ------------------------------------------------------------------ startup / demo mode */
const PARAMS = new URLSearchParams(location.search);
if (PARAMS.has("demo")) {
  API = makeDemoApi();
  document.addEventListener("DOMContentLoaded", async () => {
    await init();
    if (PARAMS.get("scene")) { document.body.classList.add("shot"); setTimeout(() => runScene(PARAMS.get("scene")), 3200); }
  });
} else {
  window.addEventListener("pywebviewready", () => { API = window.pywebview.api; init(); });
}

/* Demo API: lets the UI run in a normal browser with a simulated ESP32-S3 (open index.html?demo). */
function makeDemoApi() {
  const q = []; const push = e => q.push(e);
  let catalog = null;
  const sketches = [
    { id: "pkg:blink", source: "sketch", name: "Blink", icon: "💡", category: "Basics", tagline: "Hello world of hardware.", description: "Blinks the on-board LED.", chips: [], cached: [], options: [{ key: "LED_PIN", label: "LED pin", type: "int", default: -1, hint: "-1 = board's built-in LED" }, { key: "BLINK_MS", label: "Blink speed (ms)", type: "int", default: 500 }], libraries: [] },
    { id: "pkg:neopixel-rainbow", source: "sketch", name: "NeoPixel Rainbow", icon: "🌈", category: "LEDs", tagline: "Rainbow on a WS2812 strip.", description: "Rainbow animation.", chips: [], cached: [], options: [{ key: "LED_PIN", label: "Data pin", type: "int", default: 5 }, { key: "NUM_LEDS", label: "LED count", type: "int", default: 30 }], libraries: ["Adafruit NeoPixel"] },
    { id: "pkg:wifi-dashboard", source: "sketch", name: "Wi-Fi Dashboard", icon: "📶", category: "Wi-Fi", tagline: "Live web page served by your board.", description: "Join Wi-Fi and serve a dashboard.", chips: [], cached: [], options: [{ key: "WIFI_SSID", label: "Wi-Fi name", type: "text", required: true }, { key: "WIFI_PASS", label: "Wi-Fi password", type: "password" }], libraries: [] },
  ];
  return {
    async bootstrap() {
      catalog = await fetch("../catalog.json").then(r => r.json()).catch(() => ({ firmware: [], libraries: [] }));
      // real metadata for the bundled sketches (falls back to the built-in three)
      const ids = ["blink", "chip-info", "wifi-scanner", "wifi-dashboard", "access-point-panel", "ble-scanner", "neopixel-rainbow", "dht-sensor", "i2c-scanner", "oled-hello"];
      const metas = await Promise.all(ids.map(id => fetch(`../examples/sketches/${id}/package.json`).then(r => r.ok ? r.json() : null).catch(() => null)));
      if (metas.every(Boolean)) sketches.splice(0, sketches.length, ...metas.map((m, i) => ({ id: "pkg:" + ids[i], source: "sketch", name: m.name, icon: m.icon, category: m.category, tagline: m.tagline, description: m.description, chips: m.chips || [], cached: [], options: m.options || [], libraries: m.libraries || [] })));
      const pyIds = ["python-blink", "python-web-switch", "python-climate"];
      const mpChips = Object.keys((catalog.firmware.find(f => f.id === "micropython") || { builds: {} }).builds);
      const pyMetas = await Promise.all(pyIds.map(id => fetch(`../examples/micropython/${id}/package.json`).then(r => r.ok ? r.json() : null).catch(() => null)));
      const now = (other, near) => ({ channel: 6, tag: "R433", pmk: { name: "PROJECT_PMK", file: "settings.py", line: 72, fp: "EDB51C" }, lmk: { name: "PROJECT_LMK", file: "settings.py", line: 73, fp: near ? "19F0C2" : "8ACF98" },
        warnings: [], paired: near ? [] : [{ id: "pkg:" + other.toLowerCase().replace(" ", "-"), name: other }], near: near ? [{ id: "pkg:x", name: "Old Sender", differs: ["LMK"] }] : [], editable: true });
      sketches.push({ id: "pkg:receiver-board", source: "python", kind: "micropython", name: "Receiver Board", icon: "🐍", category: "My Python", tagline: "MicroPython · 8 files", description: "Your own MicroPython project.", chips: mpChips, cached: [], options: [], libraries: [], removable: true, espnow: now("Transmitter Board") },
        { id: "pkg:transmitter-board", source: "python", kind: "micropython", name: "Transmitter Board", icon: "🐍", category: "My Python", tagline: "MicroPython · 8 files", description: "Your own MicroPython project.", chips: mpChips, cached: [], options: [], libraries: [], removable: true, espnow: now("Receiver Board") },
        { id: "pkg:old-sender", source: "sketch", kind: "sketch", name: "Old Sender", icon: "🧪", category: "Arduino Sketch", tagline: "", description: "An older sender sketch.", chips: [], cached: [], options: [], libraries: [], removable: true, espnow: Object.assign(now("", true), { channel: 1, warnings: ["PMK_KEY_STR is a well-known example key. Anyone could use it - make new keys."] }) });
      pyMetas.forEach((m, i) => m && sketches.push({ id: "pkg:" + pyIds[i], source: "python", name: m.name, icon: m.icon, category: m.category, tagline: m.tagline, description: m.description, chips: mpChips, cached: [], options: m.options || [], libraries: [] }));
      const items = catalog.firmware.map(f => ({ id: "fw:" + f.id, source: "firmware", name: f.name, icon: f.icon, category: f.category, tagline: f.tagline, description: f.description, homepage: f.homepage, chips: Object.keys(f.builds), cached: f.id === "tasmota" ? ["esp32s3"] : [], erase: f.erase, options: [], libraries: [] }));
      setTimeout(() => { push({ type: "ports", ports: [{ device: "COM7", description: "USB-Enhanced-SERIAL CH9102", likely: true, bridge: "CH340 / CH9102", native_usb: false }, { device: "COM1", description: "Communications Port", likely: false, bridge: "Built-in / unknown" }], devices: {}, appeared: ["COM7"] }); push({ type: "device", port: "COM7", state: "probing" }); }, 900);
      const dev = { type: "device", port: "COM7", state: "ready", chip: "esp32s3", chip_label: "ESP32-S3", description: "ESP32-S3 (QFN56) (revision v0.2)", features: "WiFi, BLE, Embedded PSRAM 8MB", mac: "F4:12:FA:9C:3E:08", flash: "16MB", psram: true, security: { supported: true, flash_encryption: false, secure_boot: false, secure_download: false }, partitions: [{ type: 1, subtype: 2, offset: 0x9000, size: 0x5000, label: "nvs" }, { type: 0, subtype: 0x10, offset: 0x10000, size: 0x300000, label: "app0" }] };
      const picks = [
        { id: "fw:tasmota", kind: "pick", name: "Tasmota", reason: "Smart-home control from your phone, no coding" },
        { id: "pkg:neopixel-rainbow", kind: "pick", name: "NeoPixel Rainbow", reason: "Lights up the RGB LED most ESP32-S3 dev boards have" },
        { id: "pkg:wifi-dashboard", kind: "pick", name: "Wi-Fi Dashboard", reason: "Control the board from a web page over Wi-Fi" }];
      setTimeout(() => push({ ...dev, checking: true, current: null, suggestions: [{ id: "fw:micropython", kind: "pick", name: "MicroPython", reason: "Write programs in Python, straight over USB" }, ...picks] }), 2000);
      setTimeout(() => push({ ...dev, checking: false, current: { name: "MicroPython", id: "micropython", version: "v1.24.1", label: "MicroPython v1.24.1", empty: false },
        suggestions: [{ id: "fw:micropython", kind: "update", name: "MicroPython", reason: "MicroPython v1.24.1 is on it now. Flash the latest version" }, ...picks] }), 2700);
      return { items: [...items, ...sketches], libraries: catalog.libraries, ports: [], devices: {}, settings: { baud: 460800, auto_identify: true, auto_monitor: true, monitor_baud: 115200, sketch_options: {} }, chips: { esp32: "ESP32", esp32s2: "ESP32-S2", esp32s3: "ESP32-S3", esp32c2: "ESP32-C2", esp32c3: "ESP32-C3", esp32c5: "ESP32-C5", esp32c6: "ESP32-C6", esp32c61: "ESP32-C61", esp32h2: "ESP32-H2", esp32p4: "ESP32-P4", esp8266: "ESP8266" }, busy: null };
    },
    async poll() { return q.splice(0); },
    async items() { return null; },
    async library_state() { return { cli: true, installed: { "Adafruit NeoPixel": "1.12.3", "Adafruit GFX Library": "1.12.1" }, uploaded: [{ name: "ArduinoJson", folder: "ArduinoJson", version: "7.2.0", description: "A simple and efficient JSON library for embedded C++.", category: "Uploaded", uploaded: true }] }; },
    async save_settings(p) { return Object.assign(S.settings, p); },
    async identify() { return { ok: true }; },
    async run_from_ram() { return { ok: false, cancelled: true }; },
    async upload_many(id, ports, o) { return this.upload(id, ports[0], o); },
    async upload(id) {
      let p = 0;
      push({ type: "job", job: "Upload", stage: "connect", text: "Connecting to COM7…", progress: null });
      const t = setInterval(() => {
        p += 4;
        push({ type: "job", job: "Upload", stage: p < 30 ? "download" : "flash", text: p < 30 ? "Downloading…" : "Writing firmware…", progress: p });
        if (p >= 100) { clearInterval(t); push({ type: "log", text: "✔ flashed!", level: "success" }); push({ type: "job", job: "Upload", stage: "done", text: "It's on your ESP32-S3", progress: 100 }); }
      }, 90);
      return { ok: true };
    },
    async cancel() { }, async erase() { return { ok: true }; }, async backup() { return { ok: true }; }, async reset_settings() { return { ok: true }; }, async download_all() { return { ok: true }; },
    async setup_toolchain() { return { ok: true }; }, async install_library() { return { ok: true }; }, async uninstall_library() { return { ok: true }; },
    async monitor_start() { return { ok: true }; }, async monitor_stop() { return { ok: true }; }, async monitor_send() { },
    __demo: true,
    async board_contents(port) {
      push({ type: "job", job: "Board contents", stage: "read", text: "Reading nvs...", progress: null });
      setTimeout(() => {
        push({ type: "board_contents", port, chip: "esp32s3", chip_label: "ESP32-S3", flash: "16MB", flash_size: 0x1000000, time: "22:51:07", notes: [],
          bootloader: { offset: 0x0, size: 0x8000, used: 20928 },
          partitions: [
            { label: "nvs", type: 1, subtype: 2, offset: 0x9000, size: 0x6000, group: "nvs", title: "Saved settings", note: "Wi-Fi details and preferences (NVS)", used: 12288, settings: [
              { namespace: "nvs.net80211", key: "sta.ssid", type: "Wi-Fi name", value: "Hammers", secret: false },
              { namespace: "nvs.net80211", key: "sta.pswd", type: "data", value: "hidden (12 characters)", secret: true },
              { namespace: "relay", key: "peer", type: "data", value: "24 6f 28 aa bb cc", secret: false, size: 6 },
              { namespace: "relay", key: "boots", type: "u32", value: 42, secret: false }] },
            { label: "phy_init", type: 1, subtype: 1, offset: 0xf000, size: 0x1000, group: "other", title: "Radio calibration", note: "Wi-Fi / Bluetooth calibration data" },
            { label: "factory", type: 0, subtype: 0, offset: 0x10000, size: 0x1f0000, group: "app", title: "Program", note: "Factory program slot", used: 1729104, running: true,
              app: { label: "MicroPython v1.24.1", built: "Nov 29 2024 17:41:04", idf: "v5.2.2", empty: false } },
            { label: "(after partitions)", type: 1, subtype: 0, offset: 0x200000, size: 0xe00000, group: "fs", title: "Files", note: "MicroPython filesystem in the space after the partitions", format: "littlefs", virtual: true }] });
        push({ type: "job", job: "Board contents", stage: "done", text: "4 partitions · 1 program · 4 saved settings", progress: 100 });
      }, 700);
      return { ok: true };
    },
    async board_files(port, r) {
      [20, 60, 100].forEach((pc, i) => setTimeout(() => push({ type: "job", job: "Board files", stage: pc < 100 ? "read" : "done", text: pc < 100 ? `Reading files from ${r.label} · ${pc * 20} / 2048 KB` : "5 files in " + r.label, progress: pc }), 300 * (i + 1)));
      setTimeout(() => push({ type: "board_files", port, label: r.label, format: "littlefs", folder: "demo", files: [
        { path: "boot.py", size: 139, text: "# This file is executed on every boot\nimport esp\nesp.osdebug(None)\n" },
        { path: "main.py", size: 1874, text: "import network, time\nfrom machine import Pin\nfrom microdot import Microdot\nimport config\n\nled = Pin(config.LED_PIN, Pin.OUT)\nwlan = network.WLAN(network.STA_IF)\nwlan.active(True)\nwlan.connect(config.WIFI_SSID, config.WIFI_PASS)\nwhile not wlan.isconnected():\n    time.sleep(0.2)\nprint('Open http://%s/' % wlan.ifconfig()[0])\n\napp = Microdot()\n\n@app.route('/')\ndef index(req):\n    return open('www/index.html').read(), 200, {'Content-Type': 'text/html'}\n" },
        { path: "config.py", size: 88, text: "WIFI_SSID = \"MyHomeWiFi\"\nWIFI_PASS = \"********\"\nLED_PIN = 48\n" },
        { path: "lib/microdot.py", size: 41203, text: "# Microdot web framework\n..." },
        { path: "www/index.html", size: 2310, text: "<!doctype html>\n<title>Web Switch</title>\n<h1>💡 Web Switch</h1>\n<button onclick=\"fetch('/on')\">On</button>\n<button onclick=\"fetch('/off')\">Off</button>\n" }] }), 950);
      return { ok: true };
    },
    async open_board_files() { return { ok: true }; },
    async screen_catalog() {
      const d = await demoScreens();
      return { ...d.catalog, saved: {}, projects: [{ id: "pkg:weather-station", name: "Weather Station", kind: "sketch", user: true },
        { id: "pkg:receiver-board", name: "Receiver Board", kind: "micropython", user: true },
        { id: "pkg:oled-hello", name: "OLED Hello", kind: "sketch", user: false }] };
    },
    async screen_pins(chip, st) {
      const d = await demoScreens(), roles = d.roles[st.header];
      return { ok: true, roles, suggested: d.suggested[`${st.screen}/${st.header}`] || {}, menus: Object.fromEntries(roles.map(r => [r.role, d.menu])) };
    },
    async screen_check(chip, st) {
      const d = await demoScreens(), pins = {}, seen = {};
      for (const r of d.roles[st.header]) {
        const g = (st.pins || {})[r.role], list = [];
        if (g == null || g < 0) { if (!r.optional) list.push({ level: "error", text: "pick a pin" }); }
        else {
          const m = d.menu.find(x => x.gpio === g);
          if (m && m.note) list.push({ level: m.level, text: m.note });
          if (seen[g]) list.unshift({ level: "error", text: `GPIO${g} is already the ${seen[g]} pin` });
          seen[g] = r.role;
        }
        pins[r.role] = list;
      }
      return { ok: true, pins, mp_driver: ["ssd1306", "ssd1309", "sh1106", "sh1107", "st7789", "lcd_i2c", "pcd8544"].includes(st.screen) ? "driver.py" : null };
    },
    async screen_plan(id, st) {
      const p = st.pins || {};
      if (id === "pkg:oled-hello") return { ok: true, mode: "options", lines: [], adds: [], notes: [], libs: ["Adafruit SSD1306"], options: { SDA_PIN: { label: "SDA pin", value: p.sda }, SCL_PIN: { label: "SCL pin", value: p.scl } } };
      const size = (st.size || "240x320").split("x");
      return { ok: true, mode: "rewrite", libs: ["Adafruit ST7789"], adds: [], notes: [], lines: [
        { file: "weather-station.ino", line: 12, before: "#define TFT_CS    5", after: `#define TFT_CS    ${p.cs}` },
        { file: "weather-station.ino", line: 13, before: "#define TFT_DC    2", after: `#define TFT_DC    ${p.dc}` },
        { file: "weather-station.ino", line: 14, before: "#define TFT_RST   4", after: `#define TFT_RST   ${p.rst}` },
        { file: "weather-station.ino", line: 31, before: "", after: `SPI.begin(${p.sck}, -1, ${p.mosi}, ${p.cs});  // screen pins, added by ESP32 Flasher` },
        { file: "weather-station.ino", line: 31, before: "", after: `pinMode(${p.bl}, OUTPUT); digitalWrite(${p.bl}, HIGH);  // screen backlight on, added by ESP32 Flasher` },
        { file: "weather-station.ino", line: 33, before: "tft.init(240, 240);", after: `tft.init(${size[0]}, ${size[1]});` }] };
    },
    async screen_apply(id) { return { ok: true, mode: "rewrite", done: [], item_id: id }; },
    async screen_new() { return { ok: true, item_id: "pkg:blink" }; },
    async screen_from_board() {
      [30, 70].forEach((pc, i) => setTimeout(() => push({ type: "job", job: "Board scripts", stage: "read", text: `Reading files · ${pc * 20} / 2048 KB`, progress: pc }), 300 * (i + 1)));
      setTimeout(() => push({ type: "job", job: "Board scripts", stage: "done", text: "3 scripts copied off the board", progress: 100 }), 1000);
      return { ok: true };
    },
    async espnow_lines() { return { ok: true, lines: [{ file: "settings.py", line: 70, text: "WIFI_CHANNEL = 6" }, { file: "settings.py", line: 71, text: 'PROJECT_TAG = b"R433"' }, { file: "settings.py", line: 72, text: 'PROJECT_PMK = b"\\x..demo.."' }] }; },
    async espnow_pair(pairs) {
      const steps = [["connect", "Checking board 1 of 2...", null], ["connect", "Checking board 2 of 2...", null], ["flash", "Board 1 · copying files", 40], ["flash", "Board 2 · copying files", 80]];
      steps.forEach((st, i) => setTimeout(() => push({ type: "job", job: "Pairing", stage: st[0], text: st[1], progress: st[2] }), 350 * (i + 1)));
      setTimeout(() => push({ type: "job", job: "Pairing", stage: "done", text: `Paired ${pairs.length} boards with new keys`, progress: 100 }), 1900);
      return { ok: true };
    },
    async espnow_new_keys(ids) {
      push({ type: "log", text: "🔑 New ESP-NOW keys written into Receiver Board and Transmitter Board.", level: "success" });
      return { ok: true, changed: ids.map(i => ({ name: i.replace("pkg:", "") })), fp: "A3C283" };
    },
    async ota_scan() {
      setTimeout(() => push({ type: "job", job: "Wi-Fi flash", stage: "connect", text: "Looking for boards on your network...", progress: null }), 100);
      setTimeout(() => { push({ type: "ota_devices", devices: [
        { name: "wled-kitchen", ip: "192.168.1.57", port: 80, kind: "wled", method: "http", chip: "esp32" },
        { name: "garden-sensor", ip: "192.168.1.60", port: 3232, kind: "arduino", method: "espota", chip: "esp32s3" },
        { name: "tasmota-plug-4F21", ip: "192.168.1.71", port: 80, kind: "http", method: "tasmota", chip: null }] });
        push({ type: "job", job: "Wi-Fi flash", stage: "done", text: "Found 3 boards on the network", progress: 100 }); }, 900);
      return { ok: true };
    },
    async ota_flash(id, t) {
      [10, 45, 80, 100].forEach((p, i) => setTimeout(() => push({ type: "job", job: "Wi-Fi flash", stage: p < 100 ? "flash" : "done",
        text: p < 100 ? `Sending over Wi-Fi · ${p * 12} / 1200 KB` : `Sent to ${t.name || t.ip}`, progress: p }), 400 * (i + 1)));
      return { ok: true };
    },
    async wifi_scan(port) {
      setTimeout(() => push({ type: "job", job: "Wi-Fi setup", stage: "connect", text: "Looking for Wi-Fi networks...", progress: null }), 200);
      setTimeout(() => { push({ type: "improv", port, info: { firmware: "WLED", version: "16.0.1" }, networks: [{ ssid: "MyHomeWiFi", rssi: -48, secure: true }, { ssid: "Garage-IoT", rssi: -63, secure: true }, { ssid: "Neighbours 2.4G", rssi: -81, secure: true }, { ssid: "CoffeeShop Guest", rssi: -85, secure: false }] });
        push({ type: "job", job: "Wi-Fi setup", stage: "done", text: "Found 4 Wi-Fi networks", progress: 100 }); }, 900);
      return { ok: true };
    },
    async wifi_setup(port, ssid) {
      setTimeout(() => push({ type: "job", job: "Wi-Fi setup", stage: "connect", text: `Connecting the board to ${ssid}...`, progress: null }), 200);
      setTimeout(() => { push({ type: "improv", port, connected: true, ssid, urls: ["http://192.168.1.57"] });
        push({ type: "job", job: "Wi-Fi setup", stage: "done", text: `Connected to ${ssid} · http://192.168.1.57`, progress: 100 }); }, 1500);
      return { ok: true };
    },
    async import_link(url) {
      const steps = [["download", "Looking at the link...", null], ["download", "Downloading manifest.json · 0.0 MB", 100], ["done", "Imported 1 item from the link", 100]];
      steps.forEach((s, i) => setTimeout(() => push({ type: "job", job: "Import link", stage: s[0], text: s[1], progress: s[2] }), 400 * (i + 1)));
      setTimeout(() => push({ type: "uploaded", results: [{ status: "added", kind: "firmware", name: "ESPHome 26.9.2", where: "library/firmware/esphome-26-9-2", detail: "install manifest v26.9.2 · ESP32, ESP32-S3, ESP32-C3", id: null }] }), 1300);
      return { ok: true };
    },
    async pick_upload() { return this.upload_files(["weather-station.ino", "tasmota32s3.factory.bin", "ArduinoJson-7.2.0.zip", "notes.txt"]); },
    async upload_files() {
      setTimeout(() => push({ type: "uploaded", results: [
        { status: "added", kind: "sketch", name: "Weather Station", detail: "Arduino sketch, 2 tabs", where: "library/sketches/weather-station", id: "pkg:weather-station" },
        { status: "added", kind: "firmware", name: "Tasmota32s3 Factory", detail: "ESP32-S3 · complete image at 0x0", where: "library/firmware/tasmota32s3-factory", id: "pkg:tasmota32s3-factory" },
        { status: "added", kind: "library", name: "ArduinoJson", detail: "Arduino library v7.2.0", where: "library/arduino-libraries/ArduinoJson", id: null },
        { status: "skipped", kind: null, name: "notes.txt", detail: "'.txt' files aren't supported - upload .bin, .ino, .zip, library source or a folder", where: null, id: null },
      ] }), 300);
      return { ok: true };
    },
    async remove_package() { return { ok: false }; }, async remove_user_library() { return { ok: true }; },
    async open_folder() { }, async open_url() { },
  };
}

/* Demo scenes for README screenshots (index.html?demo&scene=flash|sketch|upload|libraries). */
function runScene(name) {
  const tab = t => document.querySelector(`#tabs [data-tab="${t}"]`).click();
  if (name !== "main") document.querySelectorAll(".toast").forEach(t => t.remove());
  if (name === "flash") {
    select("fw:tasmota");
    const lines = [["━━━ Flashing Tasmota → COM7 ━━━", "accent"], ["Using cached tasmota32s3.factory.bin (3.0 MB)", "info"],
      ["esptool v5.3.1 · Connecting....", "dim"], ["Connected to ESP32-S3 on COM7", "dim"], ["Chip type: ESP32-S3 (QFN56) (revision v0.2)", "dim"],
      ["Features: Wi-Fi, BT 5 (LE), Dual Core + LP Core, 240MHz, Embedded PSRAM 8MB", "dim"], ["Changing baud rate to 460800...", "dim"],
      ["Flash will be erased from 0x00000000 to 0x002effff...", "dim"], ["Compressed 3074224 bytes to 1975630...", "dim"]];
    lines.forEach(([t, l]) => handle({ type: "log", text: t, level: l }));
    handle({ type: "job", job: "Upload", stage: "flash", text: "Writing firmware...", progress: 64 });
  } else if (name === "sketch") {
    tab("sketch"); select("pkg:wifi-dashboard");
    const inp = document.querySelector("#padOpts input"); if (inp) inp.value = "MyHomeWiFi";
  } else if (name === "upload") {
    tab("custom"); API.pick_upload();
  } else if (name === "libraries") {
    tab("libraries");
  } else if (name === "python") {
    tab("python"); select("pkg:python-web-switch");
    const inp = document.querySelector("#padOpts input"); if (inp) inp.value = "MyHomeWiFi";
    [["━━━ Python Web Switch → COM7 ━━━", "accent"], ["MicroPython v1.24.1 is answering on COM7", "info"],
     ["Copying Python Web Switch to the board: config.py, main.py", "accent"], ["cp config.py :config.py", "dim"], ["cp main.py :main.py", "dim"],
     ["✔ Python Web Switch copied to ESP32-S3 and restarted!", "success"], ["Open http://192.168.1.42/ on your phone (same Wi-Fi)", "info"]]
      .forEach(([t, l]) => handle({ type: "log", text: t, level: l }));
  } else if (name === "tools") {
    openTools();
  } else if (name === "viewer") {
    openView();
    setTimeout(() => {
      const c = S.contents; if (!c) return;
      const fs = c.partitions.find(p => p.group === "fs");
      API.board_files(c.port, { label: fs.label, offset: fs.offset, size: fs.size, subtype: 0 });
      setTimeout(() => { const li = $$(".vfiles li")[1]; if (li) li.click(); $("#viewList").scrollTop = 9999; document.querySelectorAll(".toast").forEach(t => t.remove()); }, 1400);
    }, 1000);
  } else if (name === "espnow") {
    tab("python"); select("pkg:receiver-board");
    setTimeout(() => { const sc = $(".pad-scroll"), box = $("#padNow"); if (sc && box) sc.scrollTop = box.offsetTop - sc.offsetTop - 8; }, 400);
    [["Upload: added micropython 'Receiver Board' -> library/micropython/receiver-board", "ok"],
     ["📶 ESP-NOW link: channel 6 · tag R433 · encrypted · pairs with Transmitter Board", "accent"],
     ["   Flash every board in the pair, so they all have the same keys.", "dim"],
     ["Upload: added sketch 'Old Sender' -> library/sketches/old-sender", "ok"],
     ["📶 ESP-NOW link: channel 1 · encrypted · no other project in your library has the same keys", "accent"],
     ["   ⚠ PMK_KEY_STR is a well-known example key. Anyone could use it - make new keys.", "warn"]]
      .forEach(([t, l]) => handle({ type: "log", text: t, level: l }));
  } else if (name === "pair") {
    S.ports = [{ device: "COM7", likely: true, description: "CH340" }, { device: "COM9", likely: true, description: "CP2102" }];
    S.devices = Object.assign({}, S.devices, { COM9: { chip: "esp32", chip_label: "ESP32", mac: "24:6F:28:5A:91:C3", flash: "4MB" } });
    if (S.devices.COM7) S.devices.COM7.mac = S.devices.COM7.mac || "F4:12:FA:9C:3E:08";
    tab("python"); select("pkg:receiver-board"); openKeys(selectedItem());
  } else if (name === "ota") {
    select("pkg:blink"); openOta();
  } else if (name === "screen") {
    S.scr = { setup: { screen: "st7789", size: "240x320", header: "spi8" }, project: "pkg:weather-station" };
    setTimeout(() => openScreen(), 200);
  } else if (name === "plot") {
    setTerm("plot");
    let i = 0;
    const feed = () => { for (let k = 0; k < 6; k++, i++) {
      const t = 21 + 2.2 * Math.sin(i / 23) + Math.sin(i / 5) * 0.35, hum = 48 + 6 * Math.cos(i / 31) + Math.sin(i / 7) * 0.8, lux = 30 + 18 * Math.max(0, Math.sin(i / 17));
      serialWrite(`temp:${t.toFixed(2)},humidity:${hum.toFixed(1)},light:${lux.toFixed(1)}\n`); } };
    for (let r = 0; r < 40; r++) feed();
    [["━━━ Weather Station → COM7 ━━━", "accent"], ["✔ Flashed and verified ✓", "success"], ["Serial monitor open at 115200 baud", "info"]]
      .forEach(([t, l]) => handle({ type: "log", text: t, level: l }));
  }
}

/* ------------------------------------------------------------------ screen setup */
const WIRE = { vcc: "#ff4d4d", gnd: "#8a8a9a", sda: "#4da3ff", scl: "#ffd93d", sck: "#ffd93d", mosi: "#4da3ff", miso: "#b48cff",
  cs: "#ff9f43", dc: "#7bed9f", rst: "#f1f2f6", bl: "#ff6bcb", t_cs: "#3ae0e0", t_irq: "#3ae0e0", t_clk: "#ffd93d", t_din: "#4da3ff", t_do: "#b48cff", busy: "#a29bfe" };
const SCR_NEW = { "new:sketch": "sketch", "new:micropython": "micropython" };

async function openScreen() {
  const cat = await API.screen_catalog();
  S.scr = Object.assign(S.scr || {}, { cat });
  const dev = currentDevice();
  const chips = Object.keys(cat.chips);
  S.scr.chip = dev && cat.chips[dev.chip] ? dev.chip : (chips.includes(S.scr.chip) ? S.scr.chip : "esp32");
  $("#scrChip").textContent = dev ? `${dev.chip_label} on ${portName(S.port)}` : "no board plugged in";
  $("#scrChipWrap").hidden = !!(dev && cat.chips[dev.chip]);
  const cs = $("#scrChipSel"); cs.innerHTML = "";
  chips.forEach(c => cs.append(h("option", { value: c, selected: c === S.scr.chip }, S.chips[c] || c)));
  // projects
  const sel = $("#scrProject"); sel.innerHTML = "";
  sel.append(h("option", { value: "" }, "— choose a project —"));
  const mine = cat.projects.filter(p => p.user), ex = cat.projects.filter(p => !p.user);
  if (mine.length) sel.append(h("optgroup", { label: "Your projects" }, ...mine.map(p => h("option", { value: p.id }, `${p.kind === "sketch" ? "🧪" : "🐍"} ${p.name}`))));
  if (ex.length) sel.append(h("optgroup", { label: "Examples with pin settings" }, ...ex.map(p => h("option", { value: p.id }, `${p.kind === "sketch" ? "🧪" : "🐍"} ${p.name}`))));
  sel.append(h("optgroup", { label: "Start fresh" },
    h("option", { value: "new:sketch" }, "✨ New Arduino screen test"),
    h("option", { value: "new:micropython" }, "✨ New MicroPython screen test")));
  const it = selectedItem();
  const pick = it && cat.projects.some(p => p.id === it.id) ? it.id : (S.scr.project && [...sel.options].some(o => o.value === S.scr.project) ? S.scr.project : "");
  sel.value = pick;
  const saved = pick ? cat.saved[pick.split(":")[1]] : null;
  S.scr.setup = saved ? JSON.parse(JSON.stringify(saved)) : (S.scr.setup || { screen: "ssd1306" });
  const ts = $("#scrType"); ts.innerHTML = "";
  const groups = { OLED: "OLED", LCD: "LCD", TFT: "Colour TFT" };
  Object.entries(groups).forEach(([g, label]) => {
    const list = cat.screens.filter(s => (s.group || "TFT") === g && !s.epaper);
    if (list.length) ts.append(h("optgroup", { label }, ...list.map(s => h("option", { value: s.id }, s.name))));
  });
  const ep = cat.screens.filter(s => s.epaper);
  if (ep.length) ts.append(h("optgroup", { label: "E-paper" }, ...ep.map(s => h("option", { value: s.id }, s.name))));
  ts.value = S.scr.setup.screen || "ssd1306";
  scrFillScreen(true);
  $("#scrStatus").textContent = ""; $("#scrStatus").className = "wifi-status";
  $("#scrFromBoard").disabled = !S.port || !!S.busy;
  $("#scrModal").hidden = false;
  await scrPins(!saved && !(S.scr.setup.pins && Object.keys(S.scr.setup.pins).length));
}
let demoScreensData = null;
async function demoScreens() {
  if (!demoScreensData) demoScreensData = await fetch("demo-screens.json").then(r => r.json());
  return demoScreensData;
}
function scrScreen() { return S.scr.cat.screens.find(s => s.id === $("#scrType").value) || S.scr.cat.screens[0]; }
function scrFillScreen(keep) {
  const sc = scrScreen(), st = S.scr.setup;
  const sz = $("#scrSize"); sz.innerHTML = "";
  sc.sizes.forEach(s => sz.append(h("option", { value: s.id }, s.label)));
  if (keep && sc.sizes.some(s => s.id === st.size)) sz.value = st.size;
  const hd = $("#scrHeader"); hd.innerHTML = "";
  sc.headers.forEach(k => hd.append(h("option", { value: k }, S.scr.cat.headers[k].label)));
  if (keep && sc.headers.includes(st.header)) hd.value = st.header;
  const addrs = (sc.addrs || [0x3C, 0x3D]).map(a => "0x" + a.toString(16).toUpperCase());
  $("#scrAddr").innerHTML = "";
  addrs.forEach(a => $("#scrAddr").append(h("option", { value: a }, a)));
  $("#scrAddr").value = keep && addrs.includes(st.addr) ? st.addr : addrs[0];
  $("#scrNote").textContent = sc.note || "";
  scrRead();
}
function scrRead() {
  const st = S.scr.setup;
  st.screen = $("#scrType").value; st.size = $("#scrSize").value; st.header = $("#scrHeader").value;
  const bus = S.scr.cat.headers[st.header].bus;
  $("#scrAddrWrap").hidden = bus !== "i2c";
  if (bus === "i2c") st.addr = $("#scrAddr").value; else delete st.addr;
  return st;
}
async function scrPins(fresh) {
  const st = scrRead();
  const r = await API.screen_pins(S.scr.chip, st);
  if (!r || !r.ok) { $("#scrRows").innerHTML = ""; scrStatus((r && r.error) || "Can't set up pins for this board.", "err"); return; }
  S.scr.roles = r.roles; S.scr.menus = r.menus; S.scr.suggested = r.suggested;
  const have = st.pins || {};
  const roles = r.roles.map(x => x.role);
  st.pins = fresh ? { ...r.suggested } : Object.fromEntries(roles.map(k => [k, k in have ? have[k] : r.suggested[k] ?? -1]));
  renderScrRows();
  await scrCheck();
}
function renderScrRows() {
  const st = S.scr.setup, hdr = S.scr.cat.headers[st.header], roles = S.scr.cat.roles;
  const box = $("#scrRows"); box.innerHTML = "";
  const byRole = Object.fromEntries(S.scr.roles.map(r => [r.role, r]));
  hdr.pins.forEach(p => {
    const role = roles[p.role], color = WIRE[p.role] || "#888";
    let ctl;
    if (role.power) ctl = h("span", { class: "fixed" }, p.role === "gnd" ? "GND" : (scrScreen().vcc || "3V3  (5V only if the screen says so)"));
    else if (role.same) {
      const g = st.pins[role.same];
      ctl = h("span", { class: "fixed" }, `same wire as ${roles[role.same].title.toLowerCase()}${g >= 0 ? ` (GPIO${g})` : ""}`);
    } else {
      const menu = S.scr.menus[p.role] || [];
      const sel = h("select", { "data-role": p.role, onchange: e => { st.pins[p.role] = Number(e.target.value); renderScrRows(); scrCheck(); } });
      if (byRole[p.role] && byRole[p.role].optional) sel.append(h("option", { value: -1 }, "— " + byRole[p.role].optional + " —"));
      else if (!(st.pins[p.role] >= 0)) sel.append(h("option", { value: -1 }, "— pick a pin —"));
      menu.forEach(m => {
        const star = S.scr.suggested[p.role] === m.gpio ? " ★" : "";
        const mark = m.level === "error" ? " ✕" : m.level === "warn" ? " ⚠" : "";
        sel.append(h("option", { value: m.gpio, disabled: m.level === "error" && st.pins[p.role] !== m.gpio, title: m.note }, m.name + star + mark));
      });
      sel.value = String(st.pins[p.role] ?? -1);
      ctl = sel;
    }
    box.append(h("div", { class: "scr-row", "data-role": p.role, style: `--w:${color}` },
      h("span", { class: "wire" }), h("span", { class: "lbl" }, p.label, h("small", {}, role.title)), h("span", { class: "arrow" }, "→"), ctl,
      h("div", { class: "msg" })));
  });
}
let scrPlanTimer = null;
async function scrCheck() {
  const st = scrRead();
  const r = await API.screen_check(S.scr.chip, st);
  S.scr.ok = !!(r && r.ok && r.pins && Object.values(r.pins).every(list => list.every(p => p.level !== "error")));
  S.scr.mp = !!(r && r.mp_driver);
  $$("#scrRows .scr-row").forEach(row => {
    const probs = (r && r.pins && r.pins[row.dataset.role]) || [];
    const worst = probs.find(p => p.level === "error") || probs.find(p => p.level === "warn") || probs[0];
    row.classList.remove("error", "warn");
    if (worst && worst.level !== "info") row.classList.add(worst.level);
    const msg = row.querySelector(".msg");
    msg.className = "msg " + (worst ? worst.level : "");
    msg.textContent = worst ? worst.text : "";
  });
  clearTimeout(scrPlanTimer); scrPlanTimer = setTimeout(scrPlan, 150);
}
function scrStatus(text, kind = "") { const st = $("#scrStatus"); st.textContent = text; st.className = "wifi-status " + kind; }
async function scrPlan() {
  const box = $("#scrPlan"), proj = $("#scrProject").value, go = $("#scrGo");
  S.scr.project = proj; box.innerHTML = ""; scrStatus("");
  go.textContent = SCR_NEW[proj] ? "✨ Make the test project" : "✍️ Write into project";
  go.disabled = !proj || !S.scr.ok;
  if (!S.scr.ok) { if (proj) scrStatus("Fix the pins marked in red first.", "err"); return; }
  if (!proj) { box.append(h("div", { class: "head" }, "Choose the project the screen is for. A ✨ screen test is a quick way to check the wiring.")); return; }
  const sc = scrScreen();
  if (SCR_NEW[proj]) {
    const ard = SCR_NEW[proj] === "sketch";
    if (!ard && !S.scr.mp) {
      box.append(h("div", { class: "warn" }, `⚠ The app has no MicroPython driver for this ${sc.name} setup, so it can't make a MicroPython test. Pick the Arduino screen test instead.`));
      go.disabled = true; return;
    }
    box.append(h("div", { class: "head" }, `Makes a new ${ard ? "Arduino sketch" : "MicroPython project"} “Screen test (${sc.name})” in your library that starts the screen and shows it's working.`),
      h("div", { class: "add" }, ard ? "+ screen.h (pins, the screen object and screenBegin())  + a sketch that uses it" : "+ screen.py (pins and get_screen())  + the screen driver  + main.py"));
    return;
  }
  const r = await API.screen_plan(proj, scrRead(), S.scr.chip);
  if (!r || !r.ok) { scrStatus("⚠ " + ((r && r.error) || "Couldn't read that project."), "err"); go.disabled = true; return; }
  const head = { options: "This project has settings fields for its pins, so those are filled in (nothing in its code changes):",
    rewrite: `Found screen code (${(r.libs || []).join(", ")}). These lines change:`,
    tft_espi: "This sketch uses TFT_eSPI. Its pins are passed to the compiler when the app builds it:",
    generate: "No screen code yet, so the app adds it:" }[r.mode];
  box.append(h("div", { class: "head" }, head));
  Object.entries(r.options || {}).forEach(([k, o]) => box.append(h("div", { class: "add" }, `${o.label || k}: ${k.endsWith("ADDR") ? "0x" + o.value.toString(16).toUpperCase() : o.value}`)));
  (r.lines || []).forEach(l => box.append(h("div", { class: "chg" }, h("i", {}, `${l.file}:${l.line}`),
    l.before ? h("del", {}, "− " + l.before) : null, h("ins", {}, "+ " + l.after))));
  (r.adds || []).forEach(a => box.append(h("div", { class: "add" }, `+ ${a.file}  (${a.what})`)));
  if (r.mode === "tft_espi") box.append(h("div", { class: "add" }, (r.build_flags || []).filter(f => /TFT_(MOSI|SCLK|CS|DC|RST|BL|MISO)=|TOUCH_CS|DRIVER/.test(f)).join("  ")));
  if (r.mode === "rewrite" && !(r.lines || []).length) box.append(h("div", { class: "add" }, "✓ The code already matches this wiring."));
  (r.notes || []).forEach(n => box.append(h("div", { class: "warn" }, "⚠ " + n)));
  go.disabled = r.mode === "rewrite" && !(r.lines || []).length && !(r.adds || []).length;
}
async function scrGo() {
  const proj = $("#scrProject").value, st = scrRead();
  if (!proj || !S.scr.ok) return;
  $("#scrGo").disabled = true;
  let r;
  if (SCR_NEW[proj]) r = await API.screen_new(SCR_NEW[proj], st, S.scr.chip);
  else r = await API.screen_apply(proj, st, S.scr.chip);
  if (!r || !r.ok) { scrStatus("⚠ " + ((r && r.error) || "Something went wrong."), "err"); $("#scrGo").disabled = false; return; }
  if (r.sketch_options) (S.settings.sketch_options = S.settings.sketch_options || {})[r.item_id.split(":")[1]] = r.sketch_options;
  await refreshItems();
  $("#scrModal").hidden = true;
  const name = (S.items.find(i => i.id === r.item_id) || {}).name || "the project";
  if (S.items.some(i => i.id === r.item_id)) { setTab(S.items.find(i => i.id === r.item_id)); select(r.item_id); }
  toast("🖥️ Screen set up", `${name} is ready for your ${scrScreen().name}. Press FLASH IT to put it on the board.`, "ok", 8000);
}
function setTab(it) {
  if (!it) return;
  const tab = it.removable ? "custom" : it.source;
  if (S.tab !== tab) { S.tab = tab; S.filter = "all"; wantAnim(); renderTabs(); renderFilters(); renderCards(); }
}
async function scrFromBoard() {
  if (S.busy === "Board scripts") { API.cancel(); return; }
  if (!S.port) { scrStatus("Plug in the board first.", "err"); return; }
  scrStatus("Reading the board…", "busy");
  const r = await run(API.screen_from_board(S.port));
  if (r && r.ok === false) scrStatus("⚠ " + r.error, "err");
}
async function scrProjectReady(id) {
  if ($("#scrModal").hidden) return;
  const cat = await API.screen_catalog(); S.scr.cat = cat;
  const p = cat.projects.find(x => x.id === id);
  if (!p) return;
  const sel = $("#scrProject");
  let grp = sel.querySelector('optgroup[label="Your projects"]');
  if (!grp) { grp = h("optgroup", { label: "Your projects" }); sel.insertBefore(grp, sel.children[1] || null); }
  if (![...sel.options].some(o => o.value === id)) grp.append(h("option", { value: id }, `🐍 ${p.name}`));
  sel.value = id; scrPlan();
}
