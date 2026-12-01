"""Per-frame evidence for the acquisition and export stages of infrared cleaning."""


def validate_ice(requested, film_type, output, *, oem_library_present=None):
    if not isinstance(requested, bool):
        raise ValueError("Pole korekcji IR wymaga wartości logicznej.")
    if requested and film_type == "bw":
        raise ValueError("Podczerwień nie nadaje się do srebrowego filmu czarno-białego. Dla materiałów chromogenicznych wybierz czarno-biały C-41.")
    if requested and output == "lab" and oem_library_present is False:
        raise ValueError("Brak lokalnej biblioteki DMLDICELib.dll wymaganej do zapisu z Digital ICE producenta.")


def frame_ice(backend, requested, output, *, ir_file=False, service_ir=False):
    """Describe only decisions actually sent and evidence returned by this backend."""
    if backend not in {"tlx", "demo", "openpakon"}:
        raise ValueError("Nieznany sposób skanowania.")
    render = requested and (output == "lab" or backend == "openpakon")
    return {
        "backend": backend,
        "requested": requested,
        # OpenPakon selects the transport profile itself. It accepts an ICE
        # switch at export, but its scan API has no corresponding switch.
        "capture_requested": None if backend == "openpakon" else requested,
        "render_requested": render,
        "ir_evidence": "separate_plane" if ir_file else "service_reported" if service_ir else "none_reported",
        "correction": "requested_unverified" if render else "not_requested",
    }
