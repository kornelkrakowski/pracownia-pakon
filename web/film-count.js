"use strict";

function filmCountText(roll) {
  const film = roll?.filmCount;
  if (!film) return "";
  const expected = Number(film.expected) || 0;
  if (!film.started) return expected ? "Pierwsze zdjęcie jeszcze niewyznaczone · plan " + expected : "Pierwsze zdjęcie jeszcze niewyznaczone";
  const count = Number(film.count) || 0;
  return "Pozycje od pierwszego zdjęcia · " + count + (expected ? " / " + expected : "");
}

function renderFilmCount(scanRoll) {
  const selectedRoll = activeRoll(), f = frame();
  const isStart = !!f && f.id === selectedRoll?.filmCount?.startFrameId;
  $("roll-start").disabled = !f || isStart || (!!state.scanning && state.scanningRollId === state.activeRollId);
  $("roll-start").textContent = isStart ? "To jest pierwsze zdjęcie" : "Ustaw jako pierwsze zdjęcie";
  $("editor-film-count").textContent = filmCountText(selectedRoll) || "Wskaż pierwsze czytelne zdjęcie w rolce.";
  $("scanner-film-count").textContent = [filmCountText(scanRoll), "Licznik obejmuje także puste pozycje po pierwszym czytelnym zdjęciu. Dalszy odcinek można dołączyć do tej samej rolki."].filter(Boolean).join(". ");
  const append = !!scanRoll?.frameCount;
  $("scan-label").textContent = append ? "Skanuj dalszy odcinek" : "Skanuj rolkę";
  $("continue-hint").hidden = !append;
  $("continue-hint").textContent = append ? "Kolejny odcinek filmu trafi do rolki „" + scanRoll.name + "”." : "";
  const text = filmCountText(selectedRoll);
  $("sheet-film-count").hidden = !text || $("sheet-scope").value === "project";
  $("sheet-film-count").textContent = text;
}

function initFilmCount() {
  const select = $("expectedFrames"), common = [12, 24, 36];
  select.add(new Option("Automatycznie", "0"));
  for (const n of common) select.add(new Option(String(n), String(n)));
  const others = document.createElement("optgroup");
  others.label = "Inna długość";
  for (let n = 1; n <= 72; n++) if (!common.includes(n)) others.append(new Option(String(n), String(n)));
  select.append(others);
  select.value = "36";
  $("roll-start").onclick = () => {
    const roll = activeRoll(), f = frame();
    if (!roll || !f) return;
    confirmAction("Ustawić pierwsze zdjęcie?", "Liczenie w rolce „" + roll.name + "” rozpocznie się od klatki „" + frameLabel(f, index()) + "”. Wcześniejsze klatki zachowasz na stykówce.",
      "Ustaw początek", async () => {
        await flushEdits();
        await mutate("roll-start", { rollId:roll.id, frameId:f.id });
      });
  };
}

function mergeRollDialog(target) {
  const sources = rolls().filter(r => r.id !== target.id && r.id !== state.scanningRollId);
  if (!sources.length) return;
  const names = sources.map(r => '<option value="' + escaped(r.id) + '">' + escaped(r.name) + ' · ' + numberOfFrames(r.frameCount) + '</option>').join("");
  dialog("Połącz odcinki filmu", '<span class="field-label">Pierwsza rolka</span><p class="merge-target">' + escaped(target.name) + '</p>' +
    '<label class="field-label" for="merge-source">Rolka do dołączenia na końcu</label><select id="merge-source">' + names + '</select>' +
    '<p class="form-hint">Klatki z drugiej rolki przejdą na koniec pierwszej. Druga pozycja zniknie z projektu. Pliki źródłowe pozostaną na dysku.</p>',
    "Połącz rolki", async () => {
      const sourceId = $("merge-source").value;
      await flushEdits();
      await mutate("roll-merge", { targetId:target.id, sourceId });
      toast("Połączono odcinki filmu.");
    });
  const position = rolls().findIndex(r => r.id === target.id);
  const next = rolls().slice(position + 1).find(r => sources.some(s => s.id === r.id));
  if (next) $("merge-source").value = next.id;
}

