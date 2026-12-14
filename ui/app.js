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
  Object.assign(S, { items: data.items, libraries: data.libraries, ports: data.ports, devices: data.devices || {},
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
      S.ports = e.ports; S.devices = e.devices || S.devices;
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
    case "libraries_changed": refreshLibState(); break;
    case "uploaded":
      if (e.user_libraries) { S.libState.uploaded = e.user_libraries; renderTabs(); renderFilters(); renderLibs(); }
      showUploadResults(e.results || []);
      break;
  }
}

const STAGE_LABEL = { connect: "Connecting", download: "Downloading", compile: "Building", erase: "Erasing", flash: "Flashing" };

function onJob(e) {
  const terminal = ["done", "error", "cancelled"].includes(e.stage);
  S.busy = terminal ? null : (e.job || S.busy || "Working");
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
  $("#identifyBtn").disabled = !S.port || !!S.busy;
}

function renderDevice() {
  const box = $("#device"); const dev = currentDevice(); const p = portInfo();
  let state, name, desc, text = "????", sub = "no board";
  if (!S.ports.length) { state = "none"; name = "No board yet"; desc = "Plug an ESP32 into a USB port"; }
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
  $("#identifyBtn").disabled = !S.port || !!S.busy;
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
    const ready = it.source === "firmware" ? (it.cached.length ? `● ${it.cached.length} offline` : "☁ auto-download") : it.source === "sketch" ? "⚙ builds for your chip" : it.source === "python" ? "🐍 copies to board" : "💾 ready to flash";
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

function renderPad() {
  const it = selectedItem();
  const fitEl = $("#padFit");
  if (!it) {
    $("#padIcon").textContent = "❔"; $("#padName").textContent = "Pick something to flash";
    fitEl.textContent = "Choose a firmware or sketch above"; fitEl.className = "pad-fit";
    $("#padDesc").textContent = ""; $("#padLibs").innerHTML = ""; $("#padOpts").innerHTML = ""; $("#padLink").hidden = true;
    $("#padClose").hidden = true; $("#padIcon").style.background = "";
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
  renderZap();
}

function renderOptions(it) {
  const form = $("#padOpts"); form.innerHTML = "";
  const saved = (S.settings.sketch_options || {})[it.id.split(":")[1]] || {};
  for (const o of it.options || []) {
    const val = saved[o.key] !== undefined ? saved[o.key] : (o.default !== undefined ? o.default : "");
    let input;
    if (o.type === "bool") input = h("input", { type: "checkbox", "data-key": o.key, checked: !!val && val !== "0", style: "height:18px;width:18px" });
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
  $("#identifyBtn").disabled = !S.port || !!S.busy;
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
  log(`━━━ Flashing ${it.name} → ${S.port} ━━━`, "accent");
  $("#meter").classList.remove("err", "okall");
  run(API.upload(it.id, S.port, { erase: $("#optErase").checked, baud: S.settings.baud, options }));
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
const KIND_ICON = { firmware: "💾", sketch: "🧪", library: "📚" };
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
  $("#tBackup").disabled = !can; $("#tWipe").disabled = !can;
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
function serialWrite(text) {
  const scr = $("#serialScreen"); const stick = scr.scrollTop + scr.clientHeight >= scr.scrollHeight - 30;
  scr.append(document.createTextNode(text));
  if (scr.textContent.length > 300000) scr.textContent = scr.textContent.slice(-200000);
  if (stick) scr.scrollTop = scr.scrollHeight;
}
function serialSys(t) { const scr = $("#serialScreen"); scr.append(h("div", { class: "l-sys" }, t)); scr.scrollTop = scr.scrollHeight; }
function setTerm(which) {
  S.term = which;
  $$(".term-tabs > button").forEach(b => b.classList.toggle("on", b.dataset.term === which));
  $("#logScreen").hidden = which !== "log"; $("#serialScreen").hidden = which !== "serial"; $("#serialForm").hidden = which !== "serial";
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
  $("#tReset").addEventListener("click", () => {
    if (confirm(`Reset the saved settings on the board at ${S.port}? Saved Wi-Fi passwords and preferences are erased; the program stays.`)) {
      closeTools(); setTerm("log"); run(API.reset_settings(S.port));
    }
  });
  $("#tWipe").addEventListener("click", () => { closeTools(); wipeBoard(); });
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
  $("#upFolder").addEventListener("click", () => pickUpload(true));
  $("#upOpenFolder").addEventListener("click", () => API.open_folder("library"));
  $("#upDone").addEventListener("click", closeUpload);
  $("#padClose").addEventListener("click", () => { if (!S.busy) select(null); });
  $("#uploadModal").addEventListener("click", e => { if (e.target.id === "uploadModal") closeUpload(); });
  bindDragDrop();
  document.addEventListener("keydown", e => {
    if (e.key === "Escape") {
      if (!$("#toolsModal").hidden) closeTools();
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
      return { items: [...items, ...sketches], libraries: catalog.libraries, ports: [], devices: {}, settings: { baud: 460800, auto_identify: true, auto_monitor: true, monitor_baud: 115200, sketch_options: {} }, chips: { esp32: "ESP32", esp32s2: "ESP32-S2", esp32s3: "ESP32-S3", esp32c3: "ESP32-C3", esp32c6: "ESP32-C6", esp32h2: "ESP32-H2" }, busy: null };
    },
    async poll() { return q.splice(0); },
    async items() { return null; },
    async library_state() { return { cli: true, installed: { "Adafruit NeoPixel": "1.12.3", "Adafruit GFX Library": "1.12.1" }, uploaded: [{ name: "ArduinoJson", folder: "ArduinoJson", version: "7.2.0", description: "A simple and efficient JSON library for embedded C++.", category: "Uploaded", uploaded: true }] }; },
    async save_settings(p) { return Object.assign(S.settings, p); },
    async identify() { return { ok: true }; },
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
  }
}
