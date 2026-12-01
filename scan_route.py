"""Resolve the operator's saved preference into a driver for this one acquisition."""


def effective_driver(preference, scanner, panel, *, output, batch):
    # Auto uses the workstation's own acquisition backend for every model. An
    # OEM operator window is used only when its mode was explicitly selected.
    return "tlx" if preference == "auto" else preference


def driver_problem(mode, scanner, panel):
    if not scanner.get("connected"):
        return scanner.get("message") or "Podłącz skaner i odśwież połączenie."
    if mode == "demo-existing":
        if panel.get("bufferFrames") or panel.get("scanRolls") or panel.get("canImport"):
            return "W panelu Pakon są klatki lub rolki. Odbierz bufor przed nowym skanem."
        if panel.get("ready") and not panel.get("modal") and not panel.get("busy"):
            return None
        return panel.get("message") or "Otwórz klienta Pakon z pustym buforem."
    if mode == "demo" and not scanner.get("demoAvailable"):
        if not scanner.get("demoInstalled") and not panel.get("available"):
            return "W instalacji Pakona brakuje TLXClientDemo.exe."
        return scanner.get("message") or "Klient Pakon jest teraz niedostępny. Odśwież monitor skanera."
    if mode == "tlx" and panel.get("open"):
        if panel.get("bufferFrames") or panel.get("scanRolls") or panel.get("canImport"):
            return "W panelu Pakon są klatki lub rolki. Odbierz bufor przed nowym skanem."
        if panel.get("connected") or panel.get("busy") or not scanner.get("available"):
            return "Skaner jest otwarty w TLXClientDemo. Zamknij panel producenta i odśwież połączenie."
    if mode == "tlx" and not scanner.get("available"):
        return scanner.get("message") or "Podłącz skaner i odśwież połączenie."
    return None
