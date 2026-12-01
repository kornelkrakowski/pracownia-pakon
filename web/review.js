"use strict";

const reviewNames = { neutral: "Bez oceny", pick: "Wybrana", reject: "Odrzucona" };
const sheetSelection = new Map();
let projectCatalog = [], catalogKey = "", pendingCatalog = "", catalogError = "";
let sheetKey = "", sheetContext = "", visibleItems = [], anchorFrame = null;

function isDxError(value) {
  return typeof value === "string" && /(?:^|[^a-z])dx[\s_-]*error(?:[^a-z]|$)/i.test(value);
}

function frameLabel(f, position) {
  const name = [f.name, f.sourceName].find(v => v && !isDxError(v));
  return name || "n" + String(position + 1).padStart(2, "0");
}

function projectSheetKey() {
  return JSON.stringify([state.projectPath, state.projectName, state.projectRevision,
    rolls().map(r => [r.id, r.name, r.frameCount, r.pickedCount, r.coverRevision])]);
}

function loadCatalog(key) {
  if (pendingCatalog === key || catalogKey === key) return;
  pendingCatalog = key;
  catalogError = "";
  request("project-frames").then(result => {
    if (pendingCatalog !== key || projectSheetKey() !== key) return;
    projectCatalog = result.rolls || [];
    catalogKey = key;
  }).catch(error => {
    if (pendingCatalog !== key) return;
    catalogKey = key;
    catalogError = error.message;
    projectCatalog = [];
  }).finally(() => {
    if (pendingCatalog === key) pendingCatalog = "";
    if (page === "sheet") renderReview();
  });
}

function selectedForExport() {
  return Array.from(sheetSelection, ([id, rollId]) => ({ id, rollId }));
}

function resetSelection() {
  sheetSelection.clear();
  anchorFrame = null;
}

function forgetSheetFrames(ids) {
  for (const id of ids) {
    sheetSelection.delete(id);
    if (anchorFrame === id) anchorFrame = null;
  }
  renderReview();
}

function markFrames(items, review) {
  if (!items.length || !Object.hasOwn(reviewNames, review)) return;
  const payload = { ids:items.map(item => item.id), review };
  const rollId = items[0].rollId;
  if (items.every(item => item.rollId === rollId)) payload.rollId = rollId;
  return task(async () => {
    await flushEdits();
    await mutate("frame-review", payload);
  });
}

function openSheetFrame(item) {
  return task(async () => {
    await flushEdits();
    if (item.rollId !== state.activeRollId) await mutate("roll-select", { id: item.rollId });
    choose(item.id, true);
  });
}

function reviewCard(item) {
  const card = document.createElement("article");
  card.className = "review-card";
  card.dataset.review = item.review;
  card.dataset.cardId = item.id;
  const selectedNow = sheetSelection.has(item.id);
  card.classList.toggle("checked", selectedNow);
  const position = String(item.position + 1).padStart(2, "0");
  const frameName = escaped(item.label), id = escaped(item.id);
  card.innerHTML = '<div class="tile-top"><label title="Zaznacz klatkę"><input type="checkbox" data-select-frame="' + id + '" aria-label="Zaznacz klatkę ' + frameName + '"' + (selectedNow ? ' checked' : '') + '></label>' +
    '<span class="tile-position">' + position + '</span><span class="tile-rating">' + (item.review === "neutral" ? "" : reviewNames[item.review]) + '</span></div>' +
    '<button class="review-image" data-frame-id="' + id + '" aria-label="Otwórz klatkę ' + frameName + ' w ciemni"><img draggable="false" src="' + escaped(previewURL(item, 400)) + '" alt="" loading="lazy" decoding="async"></button>' +
    '<div class="tile-bottom"><span title="' + frameName + '">' + frameName + '</span><div class="tile-marks">' +
    ['pick', 'reject'].map(mark => '<button data-review-frame="' + id + '" data-mark="' + mark + '" aria-pressed="' + (item.review === mark) + '" aria-label="' +
      (mark === "pick" ? 'Wybierz klatkę ' : 'Odrzuć klatkę ') + frameName + '" title="' + (mark === "pick" ? 'Wybierz (P)' : 'Odrzuć (X)') + '"' +
      (state.scanningRollId === item.rollId ? ' disabled' : '') + '>' + (mark === "pick" ? '⚑' : '×') + '</button>').join('') + '</div></div>';
  return card;
}

function groupSection(roll, items, allRolls) {
  const section = document.createElement("section");
  section.className = "sheet-section";
  if (allRolls) {
    const heading = document.createElement("h2");
    heading.className = "group-heading";
    heading.textContent = roll.name;
    const count = document.createElement("small");
    const film = filmCountText(rolls().find(r => r.id === roll.id));
    count.textContent = [numberOfFrames(roll.frames.length), film].filter(Boolean).join("  ·  ");
    heading.append(count);
    section.append(heading);
  }
  const grid = document.createElement("div");
  grid.className = "review-grid";
  grid.append(...items.map(reviewCard));
  section.append(grid);
  return section;
}

function renderReview() {
  const current = frame();
  for (const button of $$("[data-editor-review]")) {
    button.setAttribute("aria-pressed", String(current?.review === button.dataset.editorReview));
    button.disabled = !current || state.scanningRollId === state.activeRollId;
  }
  if (page !== "sheet") return;
  const allRolls = $("sheet-scope").value === "project", filter = $("review-filter").value;
  const context = allRolls ? "project" : "roll/" + state.activeRollId;
  if (context !== sheetContext) { resetSelection(); sheetContext = context; }
  const key = projectSheetKey();
  if (allRolls) loadCatalog(key);
  const loading = allRolls && catalogKey !== key;
  const groups = allRolls ? loading ? [] : projectCatalog : [{ id: state.activeRollId, name: state.name, frames: state.frames }];
  $("workspace-label").textContent = allRolls ? "Stykówka projektu" : "Stykówka rolki";
  $("rollName").textContent = (allRolls ? state.projectName : state.name) || "Stykówka";
  $("workspaceRoll").hidden = allRolls;
  const allIds = new Set(), sections = [];
  visibleItems = [];
  for (const roll of groups) {
    const items = roll.frames.map((f, position) => {
      allIds.add(f.id);
      if (sheetSelection.has(f.id)) sheetSelection.set(f.id, roll.id);
      return { id: f.id, revision: f.revision, label: frameLabel(f, position), position, rollId: roll.id, review: f.review || "neutral" };
    }).filter(item => filter === "all" || item.review === filter);
    if (items.length) sections.push({ roll, items });
    visibleItems.push(...items);
  }
  if (!loading && !(allRolls && catalogError)) {
    for (const id of sheetSelection.keys()) if (!allIds.has(id)) sheetSelection.delete(id);
  }
  const oldFocus = document.activeElement?.closest("#sheetGrid [data-card-id]");
  const oldControl = oldFocus && document.activeElement;
  const signature = JSON.stringify([allRolls, filter, visibleItems, sections.map(g => [g.roll.name, filmCountText(rolls().find(r => r.id === g.roll.id))]), state.scanningRollId]);
  if (signature !== sheetKey) {
    sheetKey = signature;
    $("sheetGrid").replaceChildren(...sections.map(g => groupSection(g.roll, g.items, allRolls)));
    if (oldFocus) {
      const match = $$("[data-card-id]").find(el => el.dataset.cardId === oldFocus.dataset.cardId);
      const selector = oldControl.dataset.selectFrame ? "[data-select-frame]" : oldControl.dataset.mark ? '[data-mark="' + oldControl.dataset.mark + '"]' : "[data-frame-id]";
      match?.querySelector(selector)?.focus({ preventScroll: true });
    }
  }
  for (const card of $("sheetGrid").querySelectorAll("[data-card-id]")) {
    const checked = sheetSelection.has(card.dataset.cardId);
    card.classList.toggle("checked", checked);
    card.querySelector("[data-select-frame]").checked = checked;
    card.querySelector("[data-frame-id]").draggable = !allRolls && state.scanningRollId !== state.activeRollId;
  }
  $("bulk-bar").hidden = !sheetSelection.size || loading || (allRolls && !!catalogError);
  $("selected-count").textContent = "Zaznaczenie · " + sheetSelection.size;
  $$("[data-bulk-review]").forEach(b => b.disabled = !!state.scanningRollId && Array.from(sheetSelection.values()).includes(state.scanningRollId));
  $("select-visible").disabled = !visibleItems.some(f => !sheetSelection.has(f.id));
  $("sheet-count").textContent = loading ? "Wczytywanie…" : numberOfFrames(visibleItems.length) + (filter === "all" ? "" : " z " + allIds.size);
  $("emptySheet").hidden = !!visibleItems.length;
  const failed = allRolls && catalogError;
  $("empty-sheet-title").textContent = loading ? "Wczytywanie klatek…" : failed ? "Nie wczytano stykówki" : allIds.size ? "Brak klatek z tą oceną" : "Pusta stykówka";
  $("empty-sheet-hint").textContent = loading ? "" : failed || (allIds.size ? "Zmień filtr, aby zobaczyć pozostałe klatki." : "Dodaj zdjęcia do rolki lub pobierz je ze skanera.");
  $("sheet-empty-action").hidden = loading;
  $("sheet-empty-action").dataset.action = failed ? "retry" : allIds.size ? "clear" : "import";
  $("sheet-empty-action").textContent = failed ? "Spróbuj ponownie" : allIds.size ? "Pokaż wszystkie" : "Wybierz pliki";
}

function handleReviewKey(e) {
  if (e.altKey || e.ctrlKey || e.metaKey || e.repeat) return false;
  const item = page === "sheet" ? visibleItems.find(f => f.id === e.target.closest("[data-card-id]")?.dataset.cardId) :
    frame() ? { id: selected, rollId: state.activeRollId } : null;
  if (!item) return false;
  const mark = { p: "pick", x: "reject", u: "neutral" }[e.key.toLowerCase()];
  if (mark && item.rollId !== state.scanningRollId) {
    e.preventDefault();
    markFrames([item], mark);
    return true;
  }
  if (page === "sheet" && ["ArrowLeft","ArrowRight","ArrowUp","ArrowDown"].includes(e.key)) {
    const cards = $$("[data-frame-id]");
    const focused = cards.findIndex(c => c.dataset.frameId === item.id);
    const grid = e.target.closest(".review-grid");
    const columns = grid ? getComputedStyle(grid).gridTemplateColumns.split(" ").length : 1;
    const step = { ArrowLeft:-1, ArrowRight:1, ArrowUp:-columns, ArrowDown:columns }[e.key];
    cards[Math.max(0, Math.min(cards.length - 1, focused + step))]?.focus();
    e.preventDefault();
    return true;
  }
  return false;
}

function initReview() {
  $("sheet-scope").onchange = () => { renderReview(); renderFilmCount(activeRoll()); };
  $("review-filter").onchange = renderReview;
  $("select-visible").onclick = () => { for (const f of visibleItems) sheetSelection.set(f.id, f.rollId); renderReview(); };
  $("clear-selection").onclick = () => { resetSelection(); renderReview(); };
  $("export-selected").onclick = () => exportDialog(selectedForExport());
  $("sheet-empty-action").onclick = () => {
    const action = $("sheet-empty-action").dataset.action;
    if (action === "retry") { catalogKey = ""; renderReview(); }
    else if (action === "clear") { $("review-filter").value = "all"; renderReview(); }
    else importDialog();
  };
  const grid = $("sheetGrid");
  grid.addEventListener("dragstart", e => {
    const tile = e.target.closest("[data-frame-id]");
    if (tile?.draggable) e.dataTransfer.setData("application/x-pracownia-frame", tile.dataset.frameId);
  });
  grid.addEventListener("dragover", e => {
    if ($("sheet-scope").value === "roll" && e.target.closest("[data-card-id]") && e.dataTransfer.types.includes("application/x-pracownia-frame")) e.preventDefault();
  });
  grid.addEventListener("drop", e => {
    const target = e.target.closest("[data-card-id]");
    if ($("sheet-scope").value !== "roll" || !target || state.scanningRollId === state.activeRollId) return;
    const ids = state.frames.map(f => f.id);
    const from = ids.indexOf(e.dataTransfer.getData("application/x-pracownia-frame"));
    const to = ids.indexOf(target.dataset.cardId);
    if (from < 0 || to < 0 || from === to) return;
    e.preventDefault();
    ids.splice(to, 0, ids.splice(from, 1)[0]);
    reorder(ids);
  });
  grid.addEventListener("click", e => {
    const card = e.target.closest("[data-card-id]");
    const item = card && visibleItems.find(f => f.id === card.dataset.cardId);
    if (!item) return;
    const control = e.target.closest("button, input");
    if (control?.dataset.selectFrame) {
      const anchor = anchorFrame && visibleItems.findIndex(f => f.id === anchorFrame);
      const pos = visibleItems.indexOf(item);
      const range = e.shiftKey && typeof anchor === "number" && anchor >= 0 ? visibleItems.slice(Math.min(anchor, pos), Math.max(anchor, pos) + 1) : [item];
      for (const f of range) {
        if (control.checked) sheetSelection.set(f.id, f.rollId);
        else sheetSelection.delete(f.id);
      }
      anchorFrame = item.id;
      renderReview();
    } else if (control?.dataset.mark) {
      const mark = control.dataset.mark;
      markFrames([item], item.review === mark ? "neutral" : mark);
    } else if (control?.dataset.frameId) openSheetFrame(item);
  });
  document.querySelectorAll("[data-bulk-review]").forEach(b => b.onclick = () => markFrames(selectedForExport(), b.dataset.bulkReview));
  document.querySelectorAll("[data-editor-review]").forEach(b => b.onclick = () => {
    if (!frame()) return;
    const mark = b.dataset.editorReview;
    markFrames([{ id:selected, rollId:state.activeRollId }], frame().review === mark ? "neutral" : mark);
  });
}

