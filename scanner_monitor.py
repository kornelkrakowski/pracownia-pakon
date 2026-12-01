"""Passive scanner observations and access to the OEM desktop on its Windows host."""

import os
import re
from datetime import datetime
from scanner_notices import notice_message


def scanner_notices(state):
    """Provide readable OEM advisories while retaining unrecognized diagnostic codes."""
    messages = []
    kinds = {
        "HARDWARE_CB_CLEANING_REQUIRED": "cleaning",
        "SCANW_DX_BAD": "dx", "SCANW_FILM_PRODUCT_AND_SPECIFIER_BAD": "dx",
        "SCANW_FRAMING_IN_MIDDLE": "framing", "SCANW_FRAMING_AT_END": "framing",
        "SCANW_FRAMING_AT_BEGINNING": "framing", "SCANW_FRAMING_BAD": "framing",
    }
    for text in (state.get("oem", {}).get("notice"), state.get("scanNotice")):
        if not text:
            continue
        report = re.fullmatch(r"Ostrzeżenie skanera: 0x[0-9A-Fa-f]+ ([A-Z0-9_, x]+)", text)
        codes = [item.strip() for item in report.group(1).split(",")] if report else []
        messages.extend(notice_message(kinds[code]) for code in codes if code in kinds)
        if not codes or any(code not in kinds and code != "HARDWARE_CB_FILM_SENSE_ENTRY" for code in codes):
            messages.append(text)
    return list(dict.fromkeys(messages))


def desktop_provider(backend):
    import scanner_link
    import scanner_backend
    if backend is scanner_link:
        return backend
    if backend is scanner_backend and os.name == "nt":
        import scanner_demo
        return scanner_demo
    return None


def snapshot(provider, usb_state):
    result = {"supported": provider is not None, "available": False, "open": False,
              "ready": False, "canImport": False, "scanRolls": None, "bufferFrames": None,
              "phase": "unknown", "warning": "", "notice": "", "noticeKind": "", "message": "", "checkedAt": None}
    if provider:
        try:
            result.update(provider.desktop_state())
        except (OSError, ValueError, RuntimeError) as exc:
            result.update(phase="error", message=str(exc))
    else:
        result.update(phase="idle" if usb_state.get("available") else "offline",
                      message=usb_state.get("message", ""))
    result["checkedAt"] = datetime.now().astimezone().isoformat(timespec="seconds")
    return result


def scanner_light_state(state, starting=False):
    """Prefer current activity. A roll's historical error is not a scanner observation."""
    device, panel = state.get("scanner", {}), state.get("oem", {})
    phase = state.get("scanPhase")
    observed = panel.get("phase") if panel.get("open") else None
    active = state.get("scanning")
    if starting and not active:
        return "preparing"
    if active and phase in ("warming", "ready", "scanning", "saving", "error"):
        return phase
    if observed in ("scanning", "saving"):
        return observed
    if active:
        if observed == "error":
            return "error"
        return "preparing"
    if observed == "error":
        return "error"
    if observed in ("initializing", "warming") or any(d.get("pid") == "F235" for d in device.get("devices", [])):
        return "warming" if observed == "warming" else "preparing"
    if panel.get("canImport") or observed == "buffered":
        return "buffered"
    if panel.get("open") and (observed in ("notice", "warning") or panel.get("modal")):
        return "warning"
    if not (device.get("connected") or panel.get("connected")):
        if device.get("serviceState") == "unknown":
            return "unknown"
        return "offline" if panel.get("checkedAt") or device.get("backend") or observed == "offline" else "unknown"
    if phase == "error" or device.get("error"):
        return "error"
    if device.get("processing"):
        return "processing"
    if any(d.get("started") is False for d in device.get("devices", [])):
        return "cold" if device.get("backend") == "OpenPakon" else "error"
    if panel.get("open") and panel.get("ready") and not panel.get("busy"):
        roll = next((r for r in state.get("rolls", []) if r.get("id") == state.get("activeRollId")), {})
        if roll.get("scanSettings", {}).get("driverMode") == "demo-existing":
            return "ready"
    if device.get("busy_clients") or device.get("busy") or panel.get("open") or panel.get("busy"):
        return "warning"
    if device.get("available"):
        return "ready"
    return "unknown"
