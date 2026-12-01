"use strict";

const projectCommands = new Set(["addRoll", "renameRoll", "renameProject", "rollEarlier", "rollLater", "removeRoll", "nextRoll", "mergeRoll"]);
const rollStatusNames = { queued: "Do skanowania", scanning: "Skanowanie", ready: "Gotowa", error: "Błąd", cancelled: "Anulowana" };
const filmNames = { c41: "C-41", ecn2: "ECN-2", bw: "Srebrowy B&W", bw_c41: "B&W C-41", positive: "Pozytyw" };
const viewNames = { project: "Projekt", editor: "Ciemnia", scanner: "Skaner", sheet: "Stykówka" };
const recipeFields = { driverMode: "driverMode", film: "scannerFilm", resolution: "scanResolution", film_format: "filmFormat", output: "scanOutput", ice: "scanIce", gapFraming: "gapFraming", expectedFrames: "expectedFrames" };
const recipeDefaults = { driverMode: "auto", film: "c41", resolution: 16, film_format: "35mm", output: "lab", ice: false, gapFraming: false, expectedFrames: 36 };
const unsavedRecipes = new Map();
let rollListSignature = "", recentSignature = "", queueSignature = "";

function rolls() {
  return state.rolls || [];
}

function activeRoll() {
  return rolls().find(roll => roll.id === state.activeRollId);
}

function applyOptions(control, options, value) {
  const key = JSON.stringify(options);
  if (control.dataset.options !== key) {
    control.replaceChildren(...options.map(([name, id]) => new Option(name, id)));
    control.dataset.options = key;
  }
  if (value !== undefined && control.value !== String(value)) control.value = value ?? "";
}

function selectRoll(id, destination) {
  if (!id) return;
  return task(async () => {
    await flushEdits();
    if (id !== state.activeRollId) await mutate("roll-select", { id });
    if (destination) switchPage(destination);
  });
}

function rollCoverURL(roll, size) {
  return previewURL({ id: roll.coverFrameId, revision: roll.coverRevision }, size);
}

function statusPill(status) {
  const name = rollStatusNames[status] || "—";
  return '<span class="roll-status ' + (Object.prototype.hasOwnProperty.call(rollStatusNames, status) ? status : "") + '"><i></i>' + name + '</span>';
}

function renderProjects() {
  const list = rolls(), roll = activeRoll(), total = state.totalFrames ?? state.frames.length;
  const projectName = state.projectName || "Nowy projekt";
  $("globalProjectName").textContent = $("projectTitle").textContent = projectName;
  $("currentViewName").textContent = viewNames[page];
  $("projectSaveState").textContent = state.dirty ? "Niezapisane zmiany" : state.projectPath ? "Zapisano projekt" : "Projekt roboczy";
  $("projectSaveState").title = state.projectPath || "";
  $("metricRolls").textContent = list.length;
  $("metricFrames").textContent = total;
  $("metricQueue").textContent = list.filter(r => r.status === "queued").length;
  const options = list.map((r, i) => [String(i + 1).padStart(2, "0") + "  ·  " + r.name, r.id]);
  applyOptions($("contextRoll"), options, state.activeRollId);
  applyOptions($("workspaceRoll"), options, state.activeRollId);
  applyOptions($("scanTarget"), options, state.scanningRollId || state.activeRollId);
  const signature = JSON.stringify(list.map(r => [r.id, r.name, r.status, r.frameCount, r.pickedCount, r.coverFrameId, r.coverRevision]));
  if (signature !== rollListSignature) {
    rollListSignature = signature;
    $("projectRollList").innerHTML = list.map((r, i) => {
      const cover = r.coverFrameId ? '<img alt="" loading="lazy" src="' + rollCoverURL(r, 96) + '">' : '';
      return '<button class="roll-row roll-columns" data-roll-id="' + escaped(r.id) + '">' +
        '<span class="roll-label"><span class="roll-index">' + String(i + 1).padStart(2, "0") + '</span>' +
        '<span class="roll-mini">' + (cover || '<i data-icon="film"></i>') + '</span><strong>' + escaped(r.name) + '</strong></span>' +
        statusPill(r.status) + '<span class="roll-frames">' + r.frameCount + (r.pickedCount ? '<small class="pick-count" title="Klatki wybrane">⚑ ' + Number(r.pickedCount) + '</small>' : "") + '</span></button>';
    }).join("");
    drawIcons($("projectRollList"));
  }
  $$("#projectRollList [data-roll-id]").forEach(item => {
    const current = item.dataset.rollId === state.activeRollId;
    item.classList.toggle("active", current);
    item.setAttribute("aria-pressed", String(current));
  });
  const position = list.indexOf(roll);
  const disabled = {
    renameRoll: !roll || roll.id === state.scanningRollId,
    removeRoll: !roll || roll.id === state.scanningRollId,
    mergeRoll: !roll || list.length < 2 || !!state.scanning,
    rollEarlier: position <= 0, rollLater: position < 0 || position >= list.length - 1,
    export: total < 1,
    import: !roll || roll.id === state.scanningRollId,
    new: !!state.scanning, open: !!state.scanning
  };
  for (const [key, value] of Object.entries(disabled)) {
    $$('[data-command="' + key + '"]').forEach(b => b.disabled = value);
  }
  $("coverName").textContent = roll?.name || "Wybierz rolkę";
  $("coverDetail").textContent = roll ? [numberOfFrames(roll.frameCount), filmNames[roll.scanSettings?.film]].filter(Boolean).join("  ·  ") : "";
  $("rollError").hidden = !roll?.lastError;
  $("rollError").textContent = roll?.lastError || "";
  $("projectRollList").setAttribute("aria-label", "Rolki w projekcie " + projectName);
  const src = roll?.coverFrameId ? rollCoverURL(roll, 520) : "";
  if ($("coverImage").dataset.src !== src) {
    $("coverImage").dataset.src = src;
    $("coverImage").replaceChildren();
    if (src) {
      const image = new Image();
      image.alt = "Pierwsza klatka rolki " + roll.name;
      image.src = src;
      $("coverImage").append(image);
    }
  }
  $("coverEmpty").hidden = !!src;
  const recent = (state.recentProjects || []).filter(r => r.path !== state.projectPath);
  if (JSON.stringify(recent) !== recentSignature) {
    recentSignature = JSON.stringify(recent);
    $("recentProjects").innerHTML = recent.map(r =>
      '<button class="recent-entry" data-recent-path="' + escaped(r.path) + '"><i data-icon="folder"></i><span><strong>' +
      escaped(r.name) + '</strong><small>' + escaped(r.path) + '</small></span><i data-icon="right"></i></button>').join("");
    drawIcons($("recentProjects"));
  }
  $("recentProjects").hidden = !recent.length;
  const ir = frame()?.ice || frame()?.dx?.ice;
  $("frameIcePanel").hidden = !ir;
  if (ir) {
    const evidence = {
      separate_plane: "Zapisano osobną płaszczyznę podczerwieni.",
      service_reported: "Usługa skanera zgłosiła dane podczerwieni.",
      none_reported: "Brak potwierdzenia danych podczerwieni."
    };
    const correction = ir.correction === "requested_unverified"
      ? "Zlecono korekcję. Sterownik nie potwierdza jej wyniku dla tej klatki."
      : "Korekcja podczas wywoływania nie została zlecona.";
    $("frameIceDetail").textContent = [evidence[ir.ir_evidence], correction].filter(Boolean).join(" ");
  }
}

function openRecent(path) {
  const open = async () => {
    await flushEdits();
    await mutate("open", { path });
    switchPage("project");
  };
  if (state.dirty) return confirmAction("Otworzyć inny projekt?", "Bieżący projekt ma niezapisane zmiany.", "Otwórz", open);
  return task(open);
}

function projectCommand(cmd) {
  const list = rolls(), selectedRoll = activeRoll();
  if (cmd === "addRoll") {
    dialog("Dodaj rolkę", '<label class="field-label" for="rollInput">Nazwa rolki</label>' +
      '<textarea id="rollInput" rows="3" placeholder="np. Spacer nad Wisłą"></textarea><p class="form-hint">Możesz dodać kilka rolek, wpisując każdą nazwę w osobnym wierszu.</p>',
      "Dodaj", async () => {
        const names = $("rollInput").value.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
        await flushEdits();
        await mutate("roll-add", names.length ? { names } : {});
      });
    $("rollInput").focus();
    return;
  }
  if (cmd === "renameProject" || cmd === "renameRoll") {
    const project = cmd === "renameProject", id = project ? "projectInput" : "rollInput";
    dialog(project ? "Zmień nazwę projektu" : "Zmień nazwę rolki",
      '<label class="field-label" for="' + id + '">Nazwa</label><input id="' + id + '" type="text" maxlength="150" required>',
      "Zapisz nazwę", async () => {
        const name = $(id).value.trim();
        if (!name) throw Error("Wpisz nazwę.");
        await flushEdits();
        await mutate(project ? "project-rename" : "roll-rename", project ? { name } : { id: selectedRoll.id, name });
      });
    $(id).value = project ? state.projectName : selectedRoll.name;
    $(id).select();
    return;
  }
  if (!selectedRoll) return;
  if (cmd === "mergeRoll") return mergeRollDialog(selectedRoll);
  if (cmd === "removeRoll") {
    return confirmAction("Usunąć rolkę z projektu?", "„" + selectedRoll.name + "” zostanie usunięta z projektu razem z ustawieniami jej klatek. Pliki źródłowe pozostaną na dysku.",
      "Usuń rolkę", async () => { await flushEdits(); await mutate("roll-remove", { id: selectedRoll.id }); });
  }
  if (cmd === "nextRoll") {
    const next = list.find(r => r.status === "queued" && r.id !== state.activeRollId) || list.find(r => r.status === "queued");
    if (next) return selectRoll(next.id, "scanner");
    return;
  }
  const ids = list.map(r => r.id), from = ids.indexOf(selectedRoll.id);
  const to = from + (cmd === "rollEarlier" ? -1 : 1);
  if (to < 0 || to >= ids.length) return;
  [ids[from], ids[to]] = [ids[to], ids[from]];
  return task(() => mutate("roll-order", { ids }));
}

function scannerRules(info) {
  const scanning = !!state.scanning;
  const oem = state.oem || {};
  $("driverModeField").hidden = !(info.demoInstalled || oem.available);
  const attached = $("driverMode").value === "demo-existing";
  const demo = attached || $("driverMode").value === "demo";
  $("keepWarm").checked = state.keepWarm === true;
  $("keepWarm").disabled = scanning || (!state.keepWarm && (demo || !info.keepWarmSupported));
  $("demoNote").hidden = !demo;
  $("demoNote").textContent = attached ? "Nowy skan w otwartym panelu wymaga połączenia i pustych grup. Gotowe zdjęcia możesz zaimportować z grupy zapisu." : "Klient producenta otworzy własne okno i zapisze jedną rolkę w kolorze laboratoryjnym.";
  for (const option of $("filmFormat").options) {
    option.disabled = option.value !== "35mm" && info.connected && !info.aps;
  }
  const non35 = $("filmFormat").value !== "35mm";
  $("scannerFilm").querySelector('[value="positive"]').disabled = non35;
  const native = info.ice?.backend !== "openpakon" && !String(info.backend).toLowerCase().includes("openpakon");
  const gap = $("gapFraming"), gapSupported = native && !non35;
  gap.disabled = scanning || !gapSupported;
  if (!gapSupported) gap.checked = false;
  $("gap-help").textContent = !native ? "Ta opcja jest dostępna na stanowisku z oprogramowaniem Pakon dla Windows." :
    non35 ? "Przewidywanie ramek jest dostępne dla taśmy 35 mm." :
    "Domyślnie skaner stosuje kadrowanie fabryczne. Włącz opcję, aby zlecić sterownikowi przewidywanie granic klatek w pustych odcinkach.";
  const silver = $("scannerFilm").value === "bw";
  const libraryMissing = native && info.ice?.oem_library_present === false;
  const raw = $("scanOutput").value === "raw16";
  if (demo) {
    $("batch").checked = false;
    $("scanOutput").value = "lab";
  }
  const needsLibrary = libraryMissing && (!raw || demo);
  if (silver || needsLibrary) $("scanIce").checked = false;
  $("iceHelp").textContent = silver ? "Film srebrowy blokuje kanał podczerwieni. Korekcja IR jest wyłączona." :
    needsLibrary ? "Na tym hoście brakuje biblioteki OEM Digital ICE do korekcji podczas wywoływania." :
    native && raw && !demo ? "W RAW16 sterownik TLX może zapisać osobny kanał IR do korekcji po skanie." :
    !native ? "OpenPakon obsługuje żądanie korekcji. Dostępność podczerwieni zależy od skanera i jego konfiguracji." :
    "Korekcja wymaga danych z czujnika IR. Stan żądania i dostępne dane zobaczysz w informacjach klatki.";
  for (const id of ["driverMode", "scannerFilm", "filmFormat", "scanResolution", "scanOutput", "scanIce", "expectedFrames", "batch", "batchDir", "batchExport"]) {
    $(id).disabled = scanning;
  }
  $("scanTarget").disabled = scanning;
  $("scanOutput").disabled = scanning || demo;
  $("batch").disabled = scanning || demo;
  $("scanIce").disabled = scanning || silver || needsLibrary;
  $("batchFields").hidden = !$("batch").checked;
  const mode = demo ? $("driverMode").value : "tlx";
  const issue = state.driverProblems?.[mode];
  const available = state.driverProblems ? !issue : attached ? oem.ready : demo ? info.demoAvailable : info.available;
  $("scan-eligibility").textContent = !scanning && issue ? issue : "";
  $("scan-eligibility").hidden = !$("scan-eligibility").textContent;
  const requestPending = scanStarting || undoingScan;
  const startBlocked = requestPending || scanning || !activeRoll() || !available || !info.connected ||
    $("filmFormat").selectedOptions[0]?.disabled || $("scannerFilm").selectedOptions[0]?.disabled;
  $("scanButton").disabled = $("scanNewRoll").disabled = !!startBlocked;
  $("undoLastScan").disabled = scanning || requestPending || !state.lastScan?.id || !(state.lastScan.frameCount > 0);
  $("cancelScan").hidden = !(scanning || state.warmSession);
  $("cancelScan").textContent = scanning ? "Anuluj skanowanie" : "Zakończ sesję skanera";
}

function renderScanner() {
  const info = state.scanner || {}, devices = info.devices || [], list = rolls();
  const roll = list.find(r => r.id === (state.scanningRollId || state.activeRollId));
  const recipe = { ...recipeDefaults, ...roll?.scanSettings, ...unsavedRecipes.get(roll?.id) };
  const models = devices.map(d => d.model || d.name || d.id || "Skaner Pakon");
  $("railDevice").textContent = models[0] || "Brak urządzenia";
  $("scannerName").textContent = models.length ? models.join(", ") : "Brak połączenia ze skanerem";
  $("scannerInfo").textContent = info.message || "Wyszukaj urządzenia podłączone do komputera.";
  $("deviceSelect").hidden = devices.length < 2;
  applyOptions($("deviceSelect"), models.map((model, i) => [model, String(i)]));
  const resolutions = info.resolutions?.length ? info.resolutions : [16, 8, 4];
  applyOptions($("scanResolution"), resolutions.map(v => [v + "Base", String(v)]), recipe.resolution);
  for (const [key, id] of Object.entries(recipeFields)) {
    if ($(id).type === "checkbox") $(id).checked = recipe[key] === true;
    else $(id).value = String(recipe[key]);
  }
  if (!info.demoInstalled && !state.oem?.available && ["demo", "demo-existing"].includes($("driverMode").value)) $("driverMode").value = "auto";
  scannerRules(info);
  const queued = list.filter(r => r.status === "queued");
  $("queueCount").textContent = queued.length;
  document.querySelector('[data-command="nextRoll"]').disabled = !!state.scanning || !queued.some(r => r.id !== state.activeRollId);
  const signature = JSON.stringify([state.scanningRollId, state.activeRollId, list.map(r => [r.id, r.name, r.status])]);
  if (signature !== queueSignature) {
    queueSignature = signature;
    $("scanQueue").innerHTML = list.map((r, i) => '<button class="queue-row" data-roll-id="' + escaped(r.id) + '">' +
      '<span class="roll-index">' + String(i + 1).padStart(2, "0") + '</span><strong>' + escaped(r.name) +
      '</strong>' + statusPill(r.status) + '</button>').join("");
  }
  $("scannerLog").replaceChildren(...logNodes());
  renderFilmCount(roll);
  renderMonitor();
}

function saveRecipe() {
  const id = state.activeRollId;
  if (!id || state.scanning) return;
  scannerRules(state.scanner || {});
  if ($("filmFormat").selectedOptions[0]?.disabled) $("filmFormat").value = "35mm";
  if ($("scannerFilm").selectedOptions[0]?.disabled) $("scannerFilm").value = "c41";
  const recipe = {};
  for (const [key, control] of Object.entries(recipeFields)) {
    recipe[key] = $(control).type === "checkbox" ? $(control).checked : (key === "resolution" || key === "expectedFrames") ? Number($(control).value) : $(control).value;
  }
  unsavedRecipes.set(id, recipe);
  task(async () => {
    try { await mutate("roll-settings", { id, scanSettings: recipe }); }
    finally {
      if (unsavedRecipes.get(id) === recipe) unsavedRecipes.delete(id);
      renderScanner();
    }
  });
}

function initProjects() {
  initFilmCount();
  for (const selector of [$("contextRoll"), $("workspaceRoll")]) selector.addEventListener("change", () => {
    if (page === "sheet") $("sheet-scope").value = "roll";
    selectRoll(selector.value);
  });
  $("scanTarget").addEventListener("change", () => selectRoll($("scanTarget").value));
  for (const id of Object.values(recipeFields)) $(id).addEventListener("change", saveRecipe);
  $("batch").addEventListener("change", () => scannerRules(state.scanner || {}));
  $("keepWarm").addEventListener("change", () => {
    const enabled = $("keepWarm").checked;
    $("keepWarm").disabled = true;
    task(() => mutate("keep-warm", {enabled})).finally(() => scannerRules(state.scanner || {}));
  });
}
