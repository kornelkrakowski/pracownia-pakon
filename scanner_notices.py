"""Classify complete TLXClientDemo reports from the FX35 SDK, retaining the OEM text."""
import re


def notice_kind(title, detail):
    """Only acknowledge a closed list of statuses; unknown lines or mixed faults need an operator."""
    title = title.strip().casefold()
    if title == "wto_hardwareerror":
        text = " ".join(detail.replace("·", " ").split())
        cleaning = (r"The following hardware faults were reported by FX35:\s*-\s*"
                    r"Lens/Light Bar Cleaning Required\s*\(0x0*8000000\)"
                    r"(?:\s*The following error was logged in the error log:\s*-\s*"
                    r"CN_Global FN_uiDriverPollPPB EC_HardwareFault \(135\) 0x(?:0*8000000|48000000))?")
        return "cleaning" if re.fullmatch(cleaning, text, re.I) else None
    if title != "scan warnings":
        return None
    allowed = {"dx read": {"good", "bad"}, "product and specifier": {"good", "bad"},
               "mof": {"", "good"}, "motor speed": {"good"}, "maxfilmlength": {"good"},
               "framing - good": {"yes", "no"}, "framing - bad": {"no"},
               **{"framing - add " + s: {"yes", "no"} for s in ("in middle", "at end", "at beginning")}}
    fields = {}
    for line in re.split(r"[\r\n·]+", detail.strip()):
        if not line.strip():
            continue
        key, sep, value = line.partition(":")
        key, value = " ".join(key.lower().split()), value.strip().lower()
        if not sep or key not in allowed or key in fields or value not in allowed[key]:
            return None
        fields[key] = value
    if "bad" in (fields.get("dx read"), fields.get("product and specifier")):
        return "dx"
    if fields and any(key.startswith("framing - ") for key in fields):
        return "framing"
    return None


def notice_message(kind):
    return {"cleaning": "Skaner zaleca czyszczenie obiektywu i listwy świetlnej.",
            "dx": "Nie odczytano pełnego kodu DX. Klatki można zapisać z numeracją kolejnościową.",
            "framing": "Skaner przekazał raport kadrowania. Sprawdź podział klatek na stykówce."}[kind]
