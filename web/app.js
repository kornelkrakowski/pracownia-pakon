"use strict";

const $ = id => document.getElementById(id);
const $$ = selector => Array.from(document.querySelectorAll(selector));
const glyph = {
  flag: "M5 21V4 M5 5c5-4 9 4 14 0v9c-5 4-9-4-14 0",
  layers: "M3 7l9-4 9 4-9 4z M3 12l9 4 9-4 M3 17l9 4 9-4",
  pencil: "M4 16l-.5 4.5L8 20 20 8l-4-4z M14 6l4 4",
  up: "M5 14l7-7 7 7", down: "M5 10l7 7 7-7",
  aperture: "M12 3A9 9 0 1 1 11.99 3 M12 3l5 9 M20 8l-10 .1 M20 16l-5-8.6 M12 21l-5-9 M4 16h10 M4 8l5 8.6",
  grid: "M3.5 3.5h7v7h-7z M13.5 3.5h7v7h-7z M3.5 13.5h7v7h-7z M13.5 13.5h7v7h-7z",
  scanner: "M3 14h18v6H3z M4 11l2-6h11l3 6 M16 17h2",
  folder: "M3 6h6l2 2h9v11H3z",
  chevron: "M6 9l6 6 6-6",
  plus: "M12 5v14 M5 12h14",
  export: "M12 15V3 M7.5 7.5L12 3l4.5 4.5 M4 13v6h16v-6",
  film: "M3 4h18v16H3z M6.5 4v16 M17.5 4v16 M3 9h3.5 M3 15h3.5 M17.5 9H21 M17.5 15H21",
  frame: "M3 5h18v14H3z",
  left: "M14.5 5l-7 7 7 7",
  right: "M9.5 5l7 7-7 7",
  fit: "M3 9V4h5 M16 4h5v5 M21 15v5h-5 M8 20H3v-5",
  reverse: "M3 8h17l-4-4 M21 16H4l4 4",
  trash: "M4 6h16 M9 6V4h6v2 M6 6l1 14h10l1-14 M10 10v7 M14 10v7",
  sliders: "M3 6h5 M11 6h10 M3 12h11 M17 12h4 M3 18h3 M9 18h12 M8 3v6 M14 9v6 M6 15v6",
  reset: "M4 9a8 8 0 1 1 0 7 M4 4v5h5",
  refresh: "M3 9a9 9 0 0 1 16-4l2 3 M21 3v5h-5 M21 15a9 9 0 0 1-16 4l-2-3 M3 21v-5h5",
  sun: "M12 7a5 5 0 1 1-.01 0 M12 1v3 M12 20v3 M1 12h3 M20 12h3 M4 4l2 2 M18 18l2 2 M4 20l2-2 M18 6l2-2",
  palette: "M12 3a9 9 0 1 0 0 18c3 0 3-2 2-3s-1-3 2-3h1a4 4 0 0 0 4-4c0-5-5-8-9-8z M7 10h.1 M11 7h.1 M16 8h.1 M6.5 14h.1",
  rotateLeft: "M4 9a8 8 0 1 1 0 7 M4 4v5h5",
  rotateRight: "M20 9a8 8 0 1 0 0 7 M20 4v5h-5",
  flip: "M12 2v20 M3 18l6-12v12z M21 18L15 6v12z",
  crop: "M6 2v16h16 M2 6h16v16",
  usb: "M12 21V3 M9 6l3-3 3 3 M12 16l5-4V8 M12 13L7 9V7 M6 6h2 M16 7h2",
  log: "M3 4h18v16H3z M6 8l3 3-3 3 M11 15h6",
  monitor: "M3 4h18v13H3z M8 21h8 M12 17v4",
  close: "M5 5l14 14 M19 5L5 19",
  save: "M4 3h12l4 4v14H4z M8 3v6h8V3 M8 21v-8h8v8"
};
function drawIcons(root = document) {
  root.querySelectorAll("i[data-icon]").forEach(icon => {
    if (icon.firstChild || !glyph[icon.dataset.icon]) return;
    const c = document.createElement("canvas");
    c.width = c.height = 48;
    c.setAttribute("aria-hidden", "true");
    const ctx = c.getContext("2d");
    ctx.scale(2, 2);
    ctx.strokeStyle = getComputedStyle(icon).color;
    ctx.lineWidth = 1.6;
    ctx.lineCap = ctx.lineJoin = "round";
    ctx.stroke(new Path2D(glyph[icon.dataset.icon]));
    icon.setAttribute("aria-hidden", "true");
    icon.append(c);
  });
}

function refreshNavIcons() {
  document.querySelectorAll(".nav-tab i,.view-selector i").forEach(e => e.replaceChildren());
  drawIcons();
}
const defaults = {
  process: "positive",
  exposure: 0,
  contrast: 0,
  shadows: 0,
  highlights: 0,
  warmth: 0,
  tint: 0,
  saturation: 0,
  rotation: 0,
  flip: false,
  dust: 0
};
let state = {
    name: "Nowa rolka",
    frames: [],
    log: [],
    scanner: {}
  },
  selected = null,
  page = "project",
  zoom = false,
  connected = false;
let busy = 0,
  scanStarting = false,
  undoingScan = false,
  dialogAction = null,
  stripKey = null,
  previewKey = null,
  previousScan = false,
  pollTimer = null,
  timer = null,
  toastTimer = null,
  queue = Promise.resolve();
const edits = new Map(),
  savingEdits = [];
const frame = () => state.frames.find(f => f.id === selected);
const index = () => state.frames.findIndex(f => f.id === selected);
const settings = () => Object.assign({}, defaults, frame()?.settings || {}, ...savingEdits.filter(item => item.id === selected).map(item => item.update), edits.get(selected) || {});
const escaped = s => String(s ?? "").replace(/[&<>"']/g, c => ({
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
  "'": "&#39;"
})[c]);
const basename = s => String(s || "").split(/[\\/]/).pop();
const numberOfFrames = n => n + " " + (n === 1 ? "klatka" : n % 10 >= 2 && n % 10 <= 4 && !(n % 100 >= 12 && n % 100 <= 14) ? "klatki" : "klatek");
const previewURL = (f, size) => "/api/preview/" + encodeURIComponent(f.id) + "?size=" + size + "&v=" + encodeURIComponent(f.revision ?? 0);
function setStatus() {
  const scanning = !!state.scanning;
  $("statusLed").className = "status-led " + (!connected ? "error" : busy || scanning ? "busy" : "ready");
  const scanningName = state.rolls?.find(r => r.id === state.scanningRollId)?.name;
  $("statusText").textContent = !connected ? "Brak połączenia z pracownią" : scanning ? "Skanowanie · " + (scanningName || "w toku…") : busy ? "Przetwarzanie…" : "Gotowe";
}

function toast(message, error = false) {
  $("toast").textContent = String(message);
  $("toast").classList.toggle("error", error);
  $("toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $("toast").hidden = true, error ? 7500 : 4200);
}

async function request(path, body) {
  const response = await fetch("/api/" + path, body === undefined ? {
    cache: "no-store"
  } : {
    method: "POST",
    headers: {
      "Content-Type": "application/json"
    },
    body: JSON.stringify(body),
    cache: "no-store"
  });
  const result = await response.json().catch(() => ({
    error: "Nieprawidłowa odpowiedź lokalnej aplikacji."
  }));
  if (!response.ok || result.error) throw Error(result.error || "Nie udało się wykonać operacji.");
  return result;
}

function enqueue(fn) {
  const run = queue.then(fn);
  queue = run.catch(() => undefined);
  return run;
}

async function mutate(action, payload = {}, options = {}) {
  return enqueue(async () => {
    const result = await request(action, payload);
    const next = result.state;
    if (next) acceptState(next, options);
    return result;
  });
}

async function task(fn) {
  busy++;
  setStatus();
  try {
    return await fn();
  } catch (e) {
    toast(e.message, true);
  } finally {
    busy--;
    setStatus();
  }
}

function stageSetting(name, value) {
  if (!frame()) return;
  edits.set(selected, Object.assign({}, edits.get(selected), {
    [name]: value
  }));
  if (timer === null) timer = setTimeout(() => {
    flushEdits().catch(e => toast(e.message, true));
  }, 180);
}

async function flushEdits() {
  clearTimeout(timer);
  timer = null;
  const staged = Array.from(edits);
  edits.clear();
  const calls = staged.map(([id, update]) => {
    const item = {
      id,
      update
    };
    savingEdits.push(item);
    return mutate("update", {
      id,
      settings: update
    }).catch(e => {
      if (state.frames.some(f => f.id === id)) edits.set(id, Object.assign({}, update, edits.get(id)));
      throw e;
    }).finally(() => savingEdits.splice(savingEdits.indexOf(item), 1));
  });
  await Promise.all(calls);
  await queue;
}

function acceptState(next, {
  selectNew = false
} = {}) {
  const oldIds = new Set(state.frames.map(f => f.id)),
    changedRoll = state.activeRollId !== next.activeRollId,
    completedHere = state.scanningRollId === next.activeRollId,
    oldIndex = changedRoll ? 0 : index(),
    scanDone = previousScan && !next.scanning;
  state = next;
  showExportProgress($("batch-progress"), next.exportProgress);
  state.frames = state.frames || [];
  state.log = state.log || [];
  connected = true;
  const firstNew = state.frames.find(f => !oldIds.has(f.id));
  if ((selectNew || (scanDone && completedHere && !changedRoll)) && firstNew) {
    selected = firstNew.id;
    zoom = false;
  } else if (!frame()) {
    selected = state.frames[Math.max(0, Math.min(oldIndex, state.frames.length - 1))]?.id ?? null;
    zoom = false;
  }
  previousScan = !!state.scanning;
  if (scanDone && completedHere && firstNew && page === "scanner") page = "sheet";
  if (scanDone && next.scanError) toast(next.scanError, true);
  render();
  if (state.scanning && !pollTimer) pollTimer = setTimeout(pollScan, 850);
}

async function pollScan() {
  pollTimer = null;
  try {
    await enqueue(async () => acceptState(await request("state")));
  } catch (e) {
    toast(e.message, true);
    if (state.scanning) pollTimer = setTimeout(pollScan, 1800);
  }
}

function switchPage(next) {
  page = next;
  render();
  scheduleMonitor();
  if (next === "scanner" && !state.scanning) task(() => mutate("scanner"));
}

function choose(id, open = false) {
  if (!state.frames.some(f => f.id === id)) return;
  selected = id;
  zoom = false;
  if (open) page = "editor";
  render();
  document.querySelector("#strip .thumb.active")?.scrollIntoView({
    block: "nearest",
    inline: "nearest"
  });
}

function drawHistogram() {
  const img = $("preview"),
    canvas = $("histogram"),
    ctx = canvas.getContext("2d");
  canvas.width = Math.max(120, Math.round(canvas.clientWidth * 2));
  canvas.height = Math.max(70, Math.round(canvas.clientHeight * 2));
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  if (!frame() || !img.naturalWidth || img.dataset.loaded !== previewKey) {
    $("histEmpty").hidden = false;
    return;
  }
  const sample = document.createElement("canvas");
  const ratio = Math.min(1, 300 / Math.max(img.naturalWidth, img.naturalHeight));
  sample.width = Math.max(1, Math.round(img.naturalWidth * ratio));
  sample.height = Math.max(1, Math.round(img.naturalHeight * ratio));
  const sc = sample.getContext("2d", {
    willReadFrequently: true
  });
  sc.drawImage(img, 0, 0, sample.width, sample.height);
  const pixels = sc.getImageData(0, 0, sample.width, sample.height).data,
    bins = Array.from({
      length: 3
    }, () => new Array(128).fill(0));
  for (let i = 0; i < pixels.length; i += 4) for (let ch = 0; ch < 3; ch++) bins[ch][pixels[i + ch] >> 1]++;
  const max = Math.max(1, ...bins.flat());
  ctx.globalCompositeOperation = "screen";
  ["#dd806c", "#9fc789", "#809fcb"].forEach((color, ch) => {
    ctx.beginPath();
    ctx.moveTo(0, canvas.height);
    bins[ch].forEach((count, i) => ctx.lineTo(i * canvas.width / 127, canvas.height * (1 - Math.sqrt(count / max) * .97)));
    ctx.lineTo(canvas.width, canvas.height);
    ctx.closePath();
    ctx.fillStyle = color + "66";
    ctx.fill();
    ctx.strokeStyle = color + "b0";
    ctx.lineWidth = 1.5;
    ctx.stroke();
  });
  $("histEmpty").hidden = true;
}

function renderImage() {
  const f = frame(),
    img = $("preview");
  $("imageViewport").hidden = !f;
  $("emptyCanvas").hidden = !!f;
  $("imageViewport").classList.toggle("native", zoom);
  const crop = f?.crop || [0, 0, f?.width, f?.height],
    horizontal = (settings().rotation || 0) % 180 === 0;
  const w = horizontal ? crop[2] : crop[3],
    h = horizontal ? crop[3] : crop[2];
  $("zoomButton").querySelector("span").textContent = zoom ? Math.max(w, h) > 8192 ? "Powiększenie" : "1:1" : "Dopasuj";
  $("imageViewport").style.setProperty("--native-width", (w || 1) + "px");
  $("frameCaption").textContent = f ? frameLabel(f, index()) : "Brak klatki";
  $("pixelInfo").textContent = f && w && h ? w + " × " + h : "";
  const key = f ? previewURL(f, zoom ? Math.min(8192, Math.max(w, h, 32)) : 1600) : null;
  if (previewKey === key) return;
  previewKey = key;
  delete img.dataset.loaded;
  $("previewError").hidden = true;
  if (key) img.src = key;else img.removeAttribute("src");
  drawHistogram();
}

function renderFrames() {
  const key = JSON.stringify(state.frames.map(f => [f.id, f.name, f.revision, f.review]));
  if (key !== stripKey) {
    stripKey = key;
    const makeThumb = (f, i, existing) => {
      const button = existing.get(f.id) || document.createElement("button");
      button.className = "thumb";
      button.dataset.id = f.id;
      button.dataset.review = f.review || "neutral";
      button.title = frameLabel(f, i);
      button.setAttribute("aria-label", button.title);
      button.draggable = true;
      const img = button.querySelector("img") || new Image();
      img.alt = "";
      img.loading = "lazy";
      img.draggable = false;
      const url = previewURL(f, 160);
      if (img.getAttribute("src") !== url) img.src = url;
      const num = button.querySelector(".frame-no") || document.createElement("span");
      num.className = "frame-no";
      num.textContent = String(i + 1).padStart(2, "0");
      button.append(img, num);
      return button;
    };
    const add = document.createElement("button");
    add.className = "add-tile";
    add.dataset.command = "import";
    add.setAttribute("aria-label", "Dodaj pliki do rolki");
    add.title = "Dodaj pliki do rolki";
    add.innerHTML = '<i data-icon="plus"></i>';
    const existing = id => new Map(Array.from($(id).querySelectorAll(".thumb")).map(b => [b.dataset.id, b]));
    const strip = existing("strip");
    $("strip").replaceChildren(...state.frames.map((f, i) => makeThumb(f, i, strip)), add);
    drawIcons($("strip"));
  }
  $$(".thumb").forEach(b => {
    const active = b.dataset.id === selected;
    b.classList.toggle("active", active);
    b.setAttribute("aria-pressed", String(active));
  });
  renderReview();
  $("frameCount").textContent = numberOfFrames(state.frames.length);
}

function render() {
  document.body.dataset.view = page;
  $("projectView").hidden = page !== "project";
  $("darkroom").hidden = !["editor", "sheet"].includes(page);
  $("scannerView").hidden = page !== "scanner";
  $("editorView").hidden = page !== "editor";
  $("sheetView").hidden = page !== "sheet";
  $$(".nav-tab").forEach(b => {
    const active = b.dataset.page === page;
    b.classList.toggle("active", active);
    if (active) b.setAttribute("aria-current", "page");else b.removeAttribute("aria-current");
  });
  $("singleView").classList.toggle("selected", page === "editor");
  $("gridView").classList.toggle("selected", page === "sheet");
  refreshNavIcons();
  $("workspace-label").textContent = "Aktywna rolka";
  $("workspaceRoll").hidden = false;
  $("rollName").textContent = state.name || "Nowa rolka";
  $("dirtyMark").hidden = !state.dirty;
  const locked = state.scanning && state.scanningRollId === state.activeRollId;
  $$("[data-needs-frame]").forEach(b => b.disabled = !frame() || (locked && b.dataset.command !== "zoom"));
  const pos = index(),
    last = state.frames.length - 1;
  for (const [cmd, disabled] of Object.entries({
    prev: pos <= 0,
    moveLeft: locked || pos <= 0,
    next: pos < 0 || pos >= last,
    moveRight: locked || pos < 0 || pos >= last,
    reverse: locked || last < 1
  })) {
    $$('[data-command="' + cmd + '"]').forEach(b => b.disabled = disabled);
  }
  renderFrames();
  renderImage();
  renderControls();
  renderProjects();
  renderScanner();
  setStatus();
}

function makeAdjust(key, label, min = -100, max = 100, step = 1, zone = false) {
  const el = document.createElement("label");
  el.className = "adjust";
  const row = document.createElement("span"),
    output = document.createElement("output");
  row.append(document.createTextNode(label), output);
  const slider = document.createElement("input");
  slider.type = "range";
  slider.dataset.key = key;
  slider.min = min;
  slider.max = max;
  slider.step = step;
  slider.value = 0;
  if (zone) slider.dataset.zone = "true";
  const display = () => output.textContent = (Number(slider.value) > 0 ? "+" : "") + slider.value + (key === "exposure" ? " EV" : "");
  slider.addEventListener("input", () => {
    display();
    const value = Number(slider.value);
    if (zone) {
      const group = $("zoneChoice").value,
        zones = Object.assign({}, settings().zones || {});
      zones[group] = Object.assign({}, zones[group], {
        [key]: value
      });
      stageSetting("zones", zones);
    } else stageSetting(key, value);
  });
  slider.addEventListener("change", () => flushEdits().catch(e => toast(e.message, true)));
  el.append(row, slider);
  return el;
}

function buildControls() {
  $("lightControls").append(makeAdjust("exposure", "Ekspozycja", -3, 3, .05), makeAdjust("contrast", "Kontrast"), makeAdjust("shadows", "Cienie"), makeAdjust("highlights", "Światła"));
  $("colorControls").append(makeAdjust("warmth", "Temperatura"), makeAdjust("tint", "Odcień"), makeAdjust("saturation", "Nasycenie"));
  for (const [key, name] of [["red", "Czerwony"], ["green", "Zielony"], ["blue", "Niebieski"]]) $("zoneControls").append(makeAdjust(key, name, -100, 100, 1, true));
  for (const [key, label] of [["ir_path", "Kanał podczerwieni"], ["flat_path", "Klatka referencyjna"]]) {
    const row = document.createElement("div");
    row.className = "file-item";
    const add = document.createElement("button");
    add.className = "btn";
    add.dataset.command = key;
    add.title = label;
    add.innerHTML = '<i data-icon="folder"></i><span></span>';
    const reset = document.createElement("button");
    reset.className = "iconbtn";
    reset.dataset.command = key + "_clear";
    reset.setAttribute("aria-label", "Odłącz plik: " + label);
    reset.title = reset.getAttribute("aria-label");
    reset.innerHTML = '<i data-icon="close"></i>';
    row.append(add, reset);
    $("calibrationControls").append(row);
  }
  $("calibrationControls").append(makeAdjust("dust", "Usuwanie pyłu", 0, 100));

}

function renderControls() {
  const f = frame(),
    s = settings(),
    zone = $("zoneChoice").value;
  const editable = !!f && !(state.scanning && state.activeRollId === state.scanningRollId);
  $("process").value = s.process;
  $("zoneChoice").disabled = !editable;
  $$(".adjust input").forEach(el => {
    const k = el.dataset.key,
      value = el.dataset.zone ? s.zones?.[zone]?.[k] ?? 0 : s[k] ?? 0;
    const embeddedIR = /\.raw$/i.test(f?.sourceName || f?.source || "");
    el.disabled = !editable || k === "dust" && !s.ir_path && !embeddedIR;
    if (document.activeElement !== el || Number(el.value) !== value) el.value = value;
    el.parentElement.querySelector("output").textContent = (Number(el.value) > 0 ? "+" : "") + el.value + (k === "exposure" ? " EV" : "");
  });
  document.querySelector('[data-command="flip"]').classList.toggle("active", !!s.flip);
  const dxInfo = Object.entries({
    iso: "ISO",
    edge_name: "Oznaczenie krawędzi",
    edge_number: "Numer krawędzi",
    product: "Produkt",
    specifier: "Wariant filmu"
  }).filter(([key]) => f?.dx?.[key] != null && f.dx[key] !== "" && !isDxError(f.dx[key]));
  $("dxPanel").hidden = !dxInfo.length;
  $("dxData").replaceChildren();
  const stock = f?.stockName || f?.dx?.film_family;
  if (stock) {
    const dt = document.createElement("dt"),
      dd = document.createElement("dd");
    dt.textContent = "Materiał";
    dd.textContent = stock;
    $("dxData").append(dt, dd);
    $("dxPanel").hidden = false;
  }
  for (const [key, label] of dxInfo) {
    const dt = document.createElement("dt"),
      dd = document.createElement("dd");
    dt.textContent = label;
    dd.textContent = f.dx[key];
    $("dxData").append(dt, dd);
  }
  $("stockButton").hidden = !(Number(f?.dx?.product) > 0);
  $("stockButton").disabled = !editable;
  for (const [key, label] of [["ir_path", "Kanał podczerwieni"], ["flat_path", "Klatka referencyjna"]]) {
    const btn = document.querySelector('[data-command="' + key + '"]');
    btn.querySelector("span").textContent = s[key] ? basename(s[key]) : label;
    btn.title = s[key] || label;
    btn.disabled = !editable;
    document.querySelector('[data-command="' + key + '_clear"]').disabled = !editable || !s[key];
  }
}

function logNodes() {
  if (!state.log.length) {
    const p = document.createElement("p");
    p.className = "log-empty";
    p.textContent = "Brak wpisów w dzienniku.";
    return [p];
  }
  return state.log.slice().reverse().map(event => {
    const line = document.createElement("div"),
      time = document.createElement("time"),
      msg = document.createElement("span");
    line.className = "log-line";
    time.textContent = String(event.time || "").match(/\d\d:\d\d:\d\d/)?.[0] || event.time || "";
    msg.textContent = event.message ?? String(event);
    line.append(time, msg);
    return line;
  });
}

const filmOptions = '<option value="positive">Pozytyw / gotowy skan</option><option value="c41">Negatyw kolorowy · C-41</option><option value="ecn2">Negatyw kinowy · ECN-2</option><option value="bw">Negatyw czarno-biały</option>';
function dialog(title, content, submit, fn) {
  $("modalTitle").textContent = title;
  $("dialogContent").innerHTML = content + '<p id="modalError" class="dialog-error" role="alert" hidden></p>';
  $("modalSubmit").hidden = !fn;
  $("modalSubmit").disabled = false;
  $("modalCancel").textContent = fn ? "Anuluj" : "Zamknij";
  $("modalSubmit").textContent = submit;
  dialogAction = fn;
  $("modal").showModal();
}

function errorInModal(e) {
  if (!$("modal").open) {
    toast(e.message, true);
    return;
  }
  $("modalError").hidden = false;
  $("modalError").textContent = e.message;
}

async function nativePick(kind) {
  const data = await request("dialog", {
    kind
  });
  return data.paths || [];
}

function connectPicker(button, field, kind, multiple = false) {
  $(button).onclick = async () => {
    const b = $(button);
    b.disabled = true;
    try {
      const paths = await nativePick(kind);
      if (paths.length) $(field).value = multiple ? paths.join("\n") : paths[0];
    } catch (e) {
      errorInModal(e);
    } finally {
      b.disabled = false;
    }
  };
}

function requirePath(id) {
  const value = $(id).value.trim();
  if (!value) throw Error("Wybierz plik lub wpisz jego ścieżkę.");
  return value;
}

function importDialog() {
  const rollId = state.activeRollId;
  if (!rollId || rollId === state.scanningRollId) return;
  dialog("Importuj do rolki", '<p class="dialog-target"><i data-icon="film"></i>' + escaped(state.name) + '</p>' +
    '<button type="button" class="btn native-button" id="pickImages"><i data-icon="folder"></i>Wybierz pliki…</button>' +
    '<label class="field-label" for="importPaths">Ścieżki plików, każda w osobnym wierszu</label><textarea id="importPaths" class="pathbox" rows="3" spellcheck="false" placeholder="C:\\Skany\\klatka.tif"></textarea>' +
    '<label class="field-label" for="importMode">Rodzaj obrazów</label><select id="importMode"><option value="frames">Osobne klatki</option><option value="strip">Paski filmu do podziału</option></select>' +
    '<div id="formatField" hidden><label class="field-label" for="importFormat">Format klatek</label><select id="importFormat"><option value="auto">Wykryj automatycznie</option><option value="full">Pełna klatka</option><option value="half">Półklatka</option><option value="xpan">Panorama XPan</option></select></div>' +
    '<label class="field-label" for="importFilm">Materiał</label><select id="importFilm">' + filmOptions + '</select>', "Importuj", async () => {
    const paths = requirePath("importPaths").split(/\r?\n/).map(x => x.trim().replace(/^"(.*)"$/, "$1")).filter(Boolean);
    await flushEdits();
    const result = await mutate("import", {
      rollId,
      paths,
      mode: $("importMode").value,
      format: $("importFormat").value,
      film: $("importFilm").value
    }, {
      selectNew: true
    });
    if (state.activeRollId === rollId) switchPage("editor");
    toast(result.message || "Import ukończony.");
  });
  drawIcons($("modal"));
  connectPicker("pickImages", "importPaths", "images", true);
  $("importMode").onchange = () => $("formatField").hidden = $("importMode").value !== "strip";
}

function pathDialog(title, label, kind, submit, callback, current = "") {
  dialog(title, '<label class="field-label" for="pathValue">' + label + '</label><div class="input-row"><input id="pathValue" type="text" spellcheck="false"><button type="button" class="btn" id="pickPath">Wybierz…</button></div>', submit, () => callback(requirePath("pathValue")));
  $("pathValue").value = current;
  connectPicker("pickPath", "pathValue", kind);
}

function showExportProgress(container, snapshot) {
  container.hidden = snapshot?.status !== "running";
  if (container.hidden) return;
  const bar = container.querySelector("progress");
  bar.max = snapshot.total;
  bar.value = snapshot.completed;
  container.querySelector("label").textContent = snapshot.completed === snapshot.total
    ? "Kończenie eksportu…" : `Eksport klatek: ${snapshot.completed} / ${snapshot.total}`;
}

async function exportWithProgress(action, payload, total) {
  const panel = $("manual-progress");
  const previous = state.exportProgress?.id;
  let active = true;
  let timer;
  showExportProgress(panel, {status: "running", completed: 0, total});
  async function poll() {
    try {
      const {exportProgress} = await request("export-progress");
      if (active && exportProgress?.id !== previous && exportProgress?.status === "running") {
        showExportProgress(panel, exportProgress);
      }
    } catch {
      // The export request itself reports failures. A missed poll can be retried.
    } finally {
      if (active) timer = setTimeout(poll, 250);
    }
  }
  timer = setTimeout(poll, 100);
  try {
    return await mutate(action, payload);
  } finally {
    active = false;
    clearTimeout(timer);
    panel.hidden = true;
  }
}

function exportDialog(chosen = []) {
  const exportRoll = state.activeRollId;
  const selectedIds = chosen.map(item => item.id);
  const crossRoll = chosen.some(item => item.rollId !== exportRoll);
  const currentFrames = state.frames.map(f => f.id);
  const currentFrame = selected;
  const defaultScope = chosen.length ? "subset" : page === "project" || (page === "sheet" && $("sheet-scope").value === "project") || !currentFrames.length ? "project" : "all";
  dialog("Eksportuj klatki", '<span class="field-label">Zakres</span><div class="export-scope">' +
    (chosen.length ? '<label><input type="radio" name="scope" value="subset"><span><strong>Zaznaczenie na stykówce</strong><small>' + numberOfFrames(chosen.length) + '</small></span></label>' : "") +
    '<label><input type="radio" name="scope" value="project"><span><strong>Cały projekt</strong><small>' + escaped(state.projectName) + ' · ' + numberOfFrames(state.totalFrames || 0) + '</small></span></label>' +
    '<label><input type="radio" name="scope" value="all"><span><strong>Aktywna rolka</strong><small>' + escaped(state.name) + ' · ' + numberOfFrames(currentFrames.length) + '</small></span></label>' +
    '<label><input type="radio" name="scope" value="selected"><span><strong>Bieżąca klatka</strong><small>' + escaped(frame() ? frameLabel(frame(), index()) : "Brak wybranej klatki") + '</small></span></label></div>' +
    '<label class="field-label" for="fileFormat">Format plików</label><select id="fileFormat"><option value="tiff">TIFF · 16 bitów na kanał</option><option value="jpeg">JPEG · 8 bitów na kanał</option></select>' +
    '<label class="field-label" for="numbering">Numeracja</label><select id="numbering"><option value="order">Kolejność w rolce</option><option value="edge">Numer z krawędzi filmu (DX)</option></select>' +
    '<label class="field-label" for="exportDir">Folder docelowy</label><div class="input-row"><input id="exportDir" type="text" spellcheck="false"><button type="button" class="btn" id="pickDir">Wybierz…</button></div>' +
    '<div class="export-progress" id="manual-progress" hidden><label for="manual-export-bar"></label><progress id="manual-export-bar"></progress></div>', "Eksportuj", async () => {
    const directory = requirePath("exportDir");
    const scope = document.querySelector('input[name="scope"]:checked').value;
    await flushEdits();
    const payload = {
      format: $("fileFormat").value,
      directory,
      numbering: $("numbering").value
    };
    const projectExport = scope === "project" || (scope === "subset" && crossRoll);
    if (scope !== "project") payload.ids = scope === "subset" ? selectedIds : scope === "all" ? currentFrames : [currentFrame];
    if (!projectExport) payload.rollId = exportRoll;
    const result = await exportWithProgress(projectExport ? "export-project" : "export", payload,
      payload.ids?.length ?? state.totalFrames);
    toast(result.message || "Zapisano pliki w wybranym folderze.");
  });
  document.querySelector('input[name="scope"][value="' + defaultScope + '"]').checked = true;
  document.querySelector('input[name="scope"][value="all"]').disabled = !currentFrames.length;
  document.querySelector('input[name="scope"][value="selected"]').disabled = !currentFrame;
  connectPicker("pickDir", "exportDir", "directory");
}

function cropDialog() {
  const f = frame(),
    crop = f.crop || [0, 0, f.width, f.height];
  const fields = [["cropX", "Lewa krawędź", 0, f.width - 1], ["cropY", "Górna krawędź", 0, f.height - 1], ["cropW", "Szerokość", 1, f.width], ["cropH", "Wysokość", 1, f.height]];
  const rows = fields.map(([id, label, min, max], i) => '<div><label class="field-label" for="' + id + '">' + label + ' (px)</label><input type="number" id="' + id + '" min="' + min + '" max="' + max + '" step="1" required value="' + Number(crop[i]) + '"></div>').join("");
  dialog("Kadruj klatkę", '<div class="crop-view"><canvas id="cropPreview" aria-label="Podgląd kadru"></canvas></div><p class="form-hint">Przeciągnij po zdjęciu lub podaj kadr w pikselach obrazu źródłowego (' + Number(f.width) + ' × ' + Number(f.height) + ').</p><div class="form-grid">' + rows + '</div><button type="button" class="btn" style="margin-top:12px" id="fullCrop">Cały obraz</button>', "Zastosuj", async () => {
    const [x, y, w, h] = fields.map(([id]) => $(id).valueAsNumber);
    if (x + w > f.width || y + h > f.height) throw Error("Kadr wykracza poza granice obrazu.");
    await flushEdits();
    await mutate("update", {
      id: f.id,
      crop: [x, y, w, h]
    });
  });
  const surface = $("cropPreview"),
    ctx = surface.getContext("2d"),
    picture = new Image(),
    s = f.settings;
  // Coordinates are normalized within the existing source rectangle, then rotated and mirrored by the renderer.
  function transformed(x, y, undo = false) {
    if (undo && s.flip) x = 1 - x;
    const turns = ((undo ? 360 - s.rotation : s.rotation) || 0) / 90 % 4;
    if (turns === 1) [x, y] = [1 - y, x];else if (turns === 2) [x, y] = [1 - x, 1 - y];else if (turns === 3) [x, y] = [y, 1 - x];
    return [!undo && s.flip ? 1 - x : x, y];
  }
  function paint() {
    if (!picture.naturalWidth || !ctx || !surface.isConnected) return;
    ctx.drawImage(picture, 0, 0, surface.width, surface.height);
    const [left, top, width, height] = fields.map(([id]) => $(id).valueAsNumber);
    if (![left, top, width, height].every(Number.isFinite)) return;
    const [x1, y1] = transformed((left - crop[0]) / crop[2], (top - crop[1]) / crop[3]),
      [x2, y2] = transformed((left + width - crop[0]) / crop[2], (top + height - crop[1]) / crop[3]);
    const x = Math.min(x1, x2) * surface.width,
      y = Math.min(y1, y2) * surface.height,
      w = Math.abs(x2 - x1) * surface.width,
      h = Math.abs(y2 - y1) * surface.height;
    ctx.fillStyle = "#12130ecc";
    ctx.beginPath();
    ctx.rect(0, 0, surface.width, surface.height);
    ctx.rect(x, y, w, h);
    ctx.fill("evenodd");
    ctx.strokeStyle = "#f2b46d";
    ctx.lineWidth = 2;
    ctx.strokeRect(x + 1, y + 1, Math.max(0, w - 2), Math.max(0, h - 2));
  }
  picture.onload = () => {
    surface.width = picture.naturalWidth;
    surface.height = picture.naturalHeight;
    paint();
  };
  picture.src = previewURL(f, 650);
  const point = e => {
    const r = surface.getBoundingClientRect();
    return transformed(Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)), Math.max(0, Math.min(1, (e.clientY - r.top) / r.height)), true);
  };
  let start = null;
  let origin = null;
  surface.onpointerdown = e => {
    if (!picture.naturalWidth || e.button !== 0) return;
    start = point(e);
    origin = [e.clientX, e.clientY];
    surface.setPointerCapture(e.pointerId);
  };
  const drag = e => {
    if (!start) return;
    if (Math.hypot(e.clientX - origin[0], e.clientY - origin[1]) < 3) return;
    const end = point(e),
      left = Math.min(start[0], end[0]),
      top = Math.min(start[1], end[1]);
    const x = Math.min(crop[2] - 1, Math.floor(left * crop[2])),
      y = Math.min(crop[3] - 1, Math.floor(top * crop[3]));
    const w = Math.max(1, Math.ceil(Math.max(start[0], end[0]) * crop[2]) - x),
      h = Math.max(1, Math.ceil(Math.max(start[1], end[1]) * crop[3]) - y);
    fields.forEach(([id], i) => $(id).value = [crop[0] + x, crop[1] + y, w, h][i]);
    paint();
  };
  surface.onpointermove = drag;
  surface.onpointerup = e => {
    drag(e);
    start = null;
  };
  surface.onpointercancel = () => {
    start = null;
  };
  fields.forEach(([id]) => $(id).addEventListener("input", paint));
  $("fullCrop").onclick = () => {
    fields.forEach(([id], i) => $(id).value = [0, 0, f.width, f.height][i]);
    paint();
  };
}

function confirmAction(title, text, button, fn) {
  dialog(title, '<p class="form-hint">' + escaped(text) + '</p>', button, fn);
}

function projectOpen() {
  pathDialog("Otwórz projekt", "Plik projektu", "project-open", "Otwórz", async path => {
    if (state.dirty && !window.confirm("Porzucić niezapisane zmiany i otworzyć inny projekt?")) throw Error("Zachowano bieżący projekt.");
    await flushEdits();
    await mutate("open", {
      path
    });
    switchPage("project");
    toast("Otwarto projekt.");
  });
}

function projectSave(forceChoose) {
  const save = async path => {
    await flushEdits();
    await mutate("save", {
      path
    });
    toast("Zapisano projekt.");
  };
  if (!forceChoose && state.projectPath) return task(() => save(state.projectPath));
  pathDialog("Zapisz projekt", "Plik projektu", "project-save", "Zapisz", save, state.projectPath || "");
}

function updateSingle(data) {
  const id = selected;
  return task(async () => {
    await flushEdits();
    await mutate("update", {
      id,
      settings: data
    });
  });
}

function reorder(ids) {
  return task(async () => {
    await flushEdits();
    await mutate("order", {
      ids
    });
  });
}

function moveSelected(direction) {
  const newOrder = state.frames.map(f => f.id),
    from = index(),
    to = from + direction;
  if (from < 0 || to < 0 || to >= newOrder.length) return;
  [newOrder[from], newOrder[to]] = [newOrder[to], newOrder[from]];
  return reorder(newOrder);
}

function scan(newRoll = false) {
  if (scanStarting || state.scanning || $("scanButton").disabled) return;
  if ($("batch").checked && !$("batchDir").value.trim()) {
    toast("Wybierz folder dla rolek seryjnych.", true);
    $("batchDir").focus();
    return;
  }
  const payload = {
    rollId: $("scanTarget").value,
    batchDirectory: "",
    autoExport: null,
    driverMode: $("driverMode").value,
    film: $("scannerFilm").value,
    resolution: Number($("scanResolution").value),
    expectedFrames: Number($("expectedFrames").value),
    gapFraming: $("gapFraming").checked,
    film_format: $("filmFormat").value,
    ice: $("scanIce").checked,
    output: $("scanOutput").value
  };
  if ($("batch").checked) {
    payload.batchDirectory = $("batchDir").value.trim();
    payload.autoExport = $("batchExport").value || null;
  }
  scanStarting = true;
  scannerRules(state.scanner || {});
  return task(async () => {
    try {
      await flushEdits();
      await mutate(newRoll ? "scan-new-roll" : "scan", payload, { selectNew: true });
    } finally {
      scanStarting = false;
      scannerRules(state.scanner || {});
    }
  });
}

function undoLastScan() {
  const last = state.lastScan;
  if (!last || $("undoLastScan").disabled) return;
  const text = "Cofnąć ostatni skan rolki „" + last.rollName + "”? Liczba klatek usuwanych z projektu: " +
    last.frameCount + ". Pozostałe klatki w projekcie i pliki na dysku zostaną zachowane.";
  confirmAction("Cofnij ostatni skan", text, "Cofnij ostatni skan", async () => {
    undoingScan = true;
    scannerRules(state.scanner || {});
    try {
      await flushEdits();
      const result = await mutate("undo-last-scan", { scanId: last.id });
      forgetSheetFrames(result.removedIds);
      toast("Cofnięto ostatni skan. Usunięto z projektu klatki: " + result.removedIds.length + ".");
    } catch (error) {
      await enqueue(async () => acceptState(await request("state"))).catch(() => undefined);
      if (state.lastScan?.id !== last.id || state.scanning) $("modal").close();
      throw error;
    } finally {
      undoingScan = false;
      scannerRules(state.scanner || {});
    }
  });
  $("modalCancel").focus();
}

function command(cmd) {
  const f = frame(),
    s = settings();
  if (projectCommands.has(cmd)) return projectCommand(cmd);
  switch (cmd) {
    case "import":
      return importDialog();
    case "export":
      if ((state.totalFrames ?? state.frames.length) > 0) return exportDialog(page === "sheet" ? selectedForExport() : []);
      break;
    case "new":
      {
        const fresh = async () => {
          await flushEdits();
          await mutate("new");
          switchPage("project");
        };
        if (state.dirty || edits.size) return confirmAction("Utworzyć nowy projekt?", "Projekt ma niezapisane zmiany.", "Nowy projekt", fresh);
        return task(fresh);
      }
    case "open":
      return projectOpen();
    case "save":
      return projectSave(false);
    case "saveAs":
      return projectSave(true);
    case "bindStock":
      dialog("Ustawienia dla materiału DX", '<label class="field-label" for="stockName">Nazwa materiału</label><input id="stockName" type="text" required maxlength="120"><p class="form-hint">Nowe skany z tym samym kodem DX i procesem otrzymają ustawienia światła i koloru bieżącej klatki.</p>', "Zapisz", async () => {
        const name = $("stockName").value.trim();
        if (!name) throw Error("Wpisz nazwę materiału.");
        await flushEdits();
        await mutate("bind-stock", {
          id: f.id,
          name
        });
        toast("Zapisano ustawienia materiału.");
      });
      $("stockName").value = f.stockName || f.dx?.film_family || "";
      break;
    case "rename":
      dialog("Zmień nazwę rolki", '<label class="field-label" for="newName">Nazwa</label><input type="text" id="newName" maxlength="150" required>', "Zmień nazwę", async () => {
        const name = $("newName").value.trim();
        if (!name) throw Error("Wpisz nazwę rolki.");
        await flushEdits();
        await mutate("rename", {
          name
        });
      });
      $("newName").value = state.name;
      $("newName").select();
      break;
    case "prev":
      if (index() > 0) choose(state.frames[index() - 1].id);
      break;
    case "next":
      if (index() >= 0 && index() < state.frames.length - 1) choose(state.frames[index() + 1].id);
      break;
    case "zoom":
      zoom = !zoom;
      renderImage();
      break;
    case "rotateLeft":
    case "rotateRight":
      return updateSingle({
        rotation: ((s.rotation || 0) + (cmd === "rotateLeft" ? 270 : 90)) % 360
      });
    case "flip":
      return updateSingle({
        flip: !s.flip
      });
    case "crop":
      return cropDialog();
    case "reset":
      return confirmAction("Przywrócić ustawienia klatki?", "Korekcje barwne, tonalne, obrót, odbicie i pliki referencyjne tej klatki zostaną wyzerowane. Wybrany proces i kadr zostaną zachowane.", "Przywróć", async () => {
        const zoneZero = {
          red: 0,
          green: 0,
          blue: 0
        };
        await flushEdits();
        await mutate("update", {
          id: f.id,
          settings: {
            ...defaults,
            process: s.process,
            ir_path: null,
            flat_path: null,
            zones: {
              shadows: zoneZero,
              midtones: zoneZero,
              highlights: zoneZero
            }
          }
        });
      });
    case "moveLeft":
      return moveSelected(-1);
    case "moveRight":
      return moveSelected(1);
    case "reverse":
      return reorder(state.frames.map(f => f.id).reverse());
    case "remove":
      return confirmAction("Usunąć klatkę z rolki?", f.name + " zostanie usunięta z projektu. Plik źródłowy pozostanie na dysku.", "Usuń klatkę", async () => {
        await flushEdits();
        await mutate("remove", {
          ids: [f.id]
        });
      });
    case "log":
      dialog("Dziennik pracy", '<div id="logBody" class="form-log"></div>', "", null);
      $("logBody").replaceChildren(...logNodes());
      break;
    case "flat_path":
    case "ir_path":
      return pathDialog(cmd === "ir_path" ? "Kanał podczerwieni" : "Korekcja nierównego oświetlenia", "Plik referencyjny", cmd === "ir_path" ? "ir" : "flat", "Dołącz", async path => {
        await flushEdits();
        await mutate("update", {
          id: f.id,
          settings: {
            [cmd]: path
          }
        });
      }, s[cmd] || "");
    case "ir_path_clear":
    case "flat_path_clear":
      return updateSingle({
        [cmd.replace("_clear", "")]: null
      });
    case "refreshScanner":
      return task(() => mutate("scanner"));
    case "batchDir":
      return task(async () => {
        const paths = await nativePick("directory");
        if (paths.length) $("batchDir").value = paths[0];
      });
    case "scan":
      return scan();
    case "scanNewRoll":
      return scan(true);
    case "undoLastScan":
      return undoLastScan();
    case "cancelScan":
      return task(() => mutate("cancel"));
  }
}

function init() {
  buildControls();
  drawIcons();
  
  $("projectMenuButton").addEventListener("click", () => {
    $("projectMenu").hidden = !$("projectMenu").hidden;
    $("projectMenuButton").setAttribute("aria-expanded", String(!$("projectMenu").hidden));
  });
  document.addEventListener("click", e => {
    if (!e.target.closest(".project-tools") || e.target.closest("#projectMenu button")) {
      $("projectMenu").hidden = true;
      $("projectMenuButton").setAttribute("aria-expanded", "false");
    }
    const button = e.target.closest("button");
    if (!button || button.disabled) return;
    if (button.dataset.command === "scanNewRoll" && e.detail > 1) return;
    if (button.dataset.rollId) return selectRoll(button.dataset.rollId);
    if (button.dataset.recentPath) return openRecent(button.dataset.recentPath);
    if (button.hasAttribute("data-show-roll")) { $("sheet-scope").value = "roll"; $("review-filter").value = "all"; }
    if (button.dataset.page) return switchPage(button.dataset.page);
    if (button.dataset.command) return command(button.dataset.command);
    if (button.classList.contains("thumb")) choose(button.dataset.id, $("sheetGrid").contains(button));
  });
  $("modalClose").onclick = $("modalCancel").onclick = () => $("modal").close();
  $("modal").addEventListener("cancel", e => {
    if ($("modalSubmit").disabled) e.preventDefault();
  });
  $("modalForm").addEventListener("submit", async e => {
    e.preventDefault();
    if (!dialogAction || $("modalSubmit").disabled) return;
    $("modalSubmit").disabled = $("modalCancel").disabled = $("modalClose").disabled = true;
    $("modalError").hidden = true;
    const original = $("modalSubmit").textContent;
    $("modalSubmit").textContent = "Przetwarzanie…";
    busy++;
    setStatus();
    try {
      await dialogAction();
      $("modal").close();
    } catch (error) {
      errorInModal(error);
    } finally {
      busy--;
      setStatus();
      $("modalSubmit").disabled = $("modalCancel").disabled = $("modalClose").disabled = false;
      $("modalSubmit").textContent = original;
    }
  });
  $("zoneChoice").onchange = renderControls;
  $("process").onchange = () => updateSingle({
    process: $("process").value
  });
  initProjects();
  initReview();
  initMonitor();
  $("preview").onload = () => {
    if (!previewKey || $("preview").getAttribute("src") !== previewKey) return;
    $("preview").dataset.loaded = previewKey;
    $("previewError").hidden = true;
    drawHistogram();
  };
  $("preview").onerror = () => {
    if (previewKey) {
      $("previewError").textContent = "Nie udało się wczytać podglądu klatki.";
      $("previewError").hidden = false;
      drawHistogram();
    }
  };
  document.addEventListener("dragstart", e => {
    const thumb = e.target.closest(".thumb");
    if (thumb) e.dataTransfer.setData("application/x-pracownia-frame", thumb.dataset.id);
  });
  document.addEventListener("dragover", e => {
    if (e.target.closest(".thumb") && e.dataTransfer.types.includes("application/x-pracownia-frame")) e.preventDefault();
  });
  document.addEventListener("drop", e => {
    const target = e.target.closest(".thumb");
    if (!target) return;
    const dragged = e.dataTransfer.getData("application/x-pracownia-frame");
    if (!dragged) return;
    e.preventDefault();
    const ids = state.frames.map(f => f.id),
      from = ids.indexOf(dragged),
      to = ids.indexOf(target.dataset.id);
    if (from < 0 || to < 0 || from === to) return;
    ids.splice(to, 0, ids.splice(from, 1)[0]);
    reorder(ids);
  });
  document.addEventListener("keydown", e => {
    if ($("modal").open) return;
    if (e.key === "Escape") {
      $("projectMenu").hidden = true;
      $("projectMenuButton").setAttribute("aria-expanded", "false");
      return;
    }
    if (e.ctrlKey || e.metaKey) {
      const cmd = {
        s: e.shiftKey ? "saveAs" : "save",
        o: "open",
        i: "import"
      }[e.key.toLowerCase()];
      if (cmd) {
        e.preventDefault();
        command(cmd);
      }
      return;
    }
    if (/INPUT|SELECT|TEXTAREA/.test(e.target.tagName) || !["editor", "sheet"].includes(page)) return;
    if (handleReviewKey(e) || page === "sheet" || !frame()) return;
    const cmd = {
      ArrowLeft: "prev",
      ArrowRight: "next",
      Delete: "remove"
    }[e.key];
    if (cmd) {
      e.preventDefault();
      command(cmd);
    }
  });
  new ResizeObserver(() => {
    if (frame()) drawHistogram();
  }).observe($("histogram"));
  window.addEventListener("beforeunload", e => {
    if (state.dirty || edits.size || savingEdits.length || state.scanning) {
      e.preventDefault();
      e.returnValue = "";
    }
  });
  render();
  request("state").then(acceptState).catch(e => {
    connected = false;
    setStatus();
    toast(e.message, true);
  });
  setInterval(() => request("heartbeat", {}).catch(() => undefined), 20000);
}
init();
