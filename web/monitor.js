"use strict";

let monitorRequest = null, monitorTimer = null, monitorLastCheck = null, monitorHint = "";
const phaseNames = {
  offline: "Brak połączenia", cold: "Czeka na uruchomienie", preparing: "Przygotowywanie", warming: "Rozgrzewanie", ready: "Gotowy",
  scanning: "Skanowanie", saving: "Zapisywanie", processing: "Przetwarzanie", buffered: "Klatki do odbioru", warning: "Wymaga uwagi",
  error: "Błąd", unknown: "Stan nieznany"
};

function refreshMonitor(manual = false) {
  if (monitorRequest) return monitorRequest;
  if (!connected) return Promise.resolve();
  const endpoint = state.oem?.supported ? "oem-status" : "scanner";
  monitorRequest = mutate(endpoint).then(() => {
    monitorLastCheck = new Date();
    monitorHint = "";
  }).catch(error => {
    monitorHint = error.message || "Nie udało się odświeżyć monitora.";
    if (manual) toast(monitorHint, true);
  }).finally(() => {
    monitorRequest = null;
    renderMonitor();
  });
  return monitorRequest;
}

function scheduleMonitor() {
  clearTimeout(monitorTimer);
  if (document.hidden) return;
  const connectedHost = state.scanner?.connected || state.oem?.open;
  const interval = monitorHint || !connectedHost ? 30000 : page === "scanner" ? (state.oem?.open ? 4500 : 8000) : 16000;
  monitorTimer = setTimeout(async () => {
    if (!document.hidden) await refreshMonitor();
    scheduleMonitor();
  }, interval);
}

function monitorText(value) {
  return String(value || "").replace(/\b\d{1,3}(?:[.,]\d+)?\s*%/g, "").replace(/\(\s*\)/g, "").trim();
}

function renderMonitor() {
  const hardware = state.scanner || {}, oem = state.oem || {};
  const physicallyConnected = !!(hardware.connected || oem.connected);
  const phase = connected ? (state.scannerLight || "unknown") : "unknown";
  const label = phaseNames[phase] || "Stan nieznany";
  $("monitor-phase").textContent = label;
  $("monitor-phase").dataset.phase = phase;
  $("rail-monitor-status").textContent = label;
  if ($("header-phase").textContent !== label) $("header-phase").textContent = label;
  for (const id of ["monitor-shortcut", "header-monitor"]) {
    const shortcut = $(id);
    shortcut.title = "Otwórz monitor skanera · " + label;
    shortcut.setAttribute("aria-label", shortcut.title);
    shortcut.querySelector(".device-led").dataset.phase = phase;
  }
  $("monitor-connection").textContent = physicallyConnected ?
    (hardware.devices?.map(d => d.model || d.name).filter(Boolean).join(", ") || "Połączono") : "Brak urządzenia";
  const scanCount = Number.isInteger(oem.scanRolls) && oem.scanRolls >= 0 ? "Liczba rolek · " + oem.scanRolls : "";
  const saveCount = Number.isInteger(oem.bufferFrames) && oem.bufferFrames >= 0 ? numberOfFrames(oem.bufferFrames) : "";
  $("monitor-scan").textContent = oem.open ? [scanCount, monitorText(oem.scanText)].filter(Boolean).join(" · ") || "—" : state.scanning ? (rolls().find(r => r.id === state.scanningRollId)?.name || "Operacja w toku") : "—";
  $("monitor-save").textContent = oem.open ? [saveCount, monitorText(oem.saveText)].filter(Boolean).join(" · ") || "—" : "—";
  const notice = state.scannerNotices?.join(" ") || oem.notice || state.scanNotice;
  $("monitor-notice").textContent = notice ? "Informacja: " + monitorText(notice) : "";
  $("monitor-notice").hidden = !notice;
  $("monitor-warning").textContent = [oem.warning === notice ? "" : oem.warning, monitorHint].filter(Boolean).join(" ");
  $("monitor-warning").hidden = !$("monitor-warning").textContent;
  const event = state.log?.[state.log.length - 1];
  $("monitor-event").textContent = oem.open && oem.message ? monitorText(oem.message) : monitorText(event?.message || hardware.message);
  const rawTime = oem.checkedAt;
  const parsed = rawTime ? new Date(typeof rawTime === "number" && rawTime < 1e12 ? rawTime * 1000 : rawTime) : monitorLastCheck;
  $("monitor-time").textContent = parsed && !Number.isNaN(parsed.getTime()) ? "Odczyt " + parsed.toLocaleTimeString("pl-PL") : "";
  $("oem-panel").hidden = !(oem.supported && (oem.available || oem.open || hardware.demoInstalled));
  $("oem-open").disabled = !!state.scanning || !(oem.available || oem.open);
  $("oem-open").lastChild.textContent = oem.open ? "Pokaż okno producenta" : "Otwórz panel TLXClientDemo";
  $("oem-import").disabled = !!state.scanning || !activeRoll() || !oem.canImport;
  const hasBuffer = oem.canImport || oem.bufferFrames > 0 || oem.scanRolls > 0;
  $("oem-buffer").hidden = !hasBuffer;
  $("oem-buffer-info").textContent = oem.canImport
    ? bufferedFrames(oem) + " do pobrania do rolki „" + (activeRoll()?.name || "") + "”."
    : "Odbiór będzie dostępny, gdy sterownik udostępni grupę klatek.";
}

function bufferedFrames(oem) {
  if (oem.bufferFrames > 0) return numberOfFrames(oem.bufferFrames);
  return oem.scanRolls > 0 ? "Klatki z grupy skanowania" : "Klatki z bufora";
}

function importBuffer() {
  const roll = activeRoll();
  if (!roll || !state.oem?.canImport || state.scanning) return;
  const description = "Dołączyć do rolki „" + roll.name + "” klatki z bufora producenta? " + bufferedFrames(state.oem) + ".";
  confirmAction("Import z bufora TLX", description, "Importuj klatki", async () => {
    await flushEdits();
    await mutate("oem-import", { rollId: roll.id }, { selectNew: true });
  });
}

function initMonitor() {
  const openMonitor = () => {
    switchPage("scanner");
    $("scanner-monitor").focus({preventScroll:true});
    $("scanner-monitor").scrollIntoView({block:"nearest"});
  };
  $("monitor-shortcut").onclick = openMonitor;
  $("header-monitor").onclick = openMonitor;
  $("oem-open").onclick = () => task(async () => {
    await mutate("oem-open");
    await refreshMonitor();
  });
  $("oem-import").onclick = importBuffer;
  $("oem-refresh").onclick = () => task(() => refreshMonitor(true));
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && page === "scanner") refreshMonitor();
    scheduleMonitor();
  });
  scheduleMonitor();
}

