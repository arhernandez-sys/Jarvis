"""Audio device lookup shared by microphone input and speech output."""

from __future__ import annotations

from typing import Any

import sounddevice as sd


class AudioDeviceError(Exception):
    """Requested audio device doesn't exist. Message is safe to show the user."""


def find_device(name: str, kind: str = "input") -> tuple[int | None, Any]:
    """Resolve a device by name substring, preferring WASAPI. Returns (index, extra_settings).

    An empty name means the Windows default device (index None).
    """
    if not name:
        return None, None
    channels_key = "max_input_channels" if kind == "input" else "max_output_channels"
    apis = sd.query_hostapis()
    matches: list[tuple[int, str]] = []
    for idx, dev in enumerate(sd.query_devices()):
        if dev[channels_key] > 0 and name.lower() in dev["name"].lower():
            matches.append((idx, apis[dev["hostapi"]]["name"]))
    if not matches:
        available = sorted({d["name"] for d in sd.query_devices() if d[channels_key] > 0})
        raise AudioDeviceError(
            f"No {kind} device matching {name!r}. Available: {', '.join(available)}"
        )
    for idx, api in matches:
        if api == "Windows WASAPI":
            # Shared-mode WASAPI only runs at the device's native rate unless we ask
            # Windows to resample for us.
            return idx, sd.WasapiSettings(auto_convert=True)
    return matches[0][0], None


def describe_devices() -> str:
    apis = sd.query_hostapis()
    lines = []
    for idx, d in enumerate(sd.query_devices()):
        io = f"in={d['max_input_channels']} out={d['max_output_channels']}"
        lines.append(f"{idx:3} {apis[d['hostapi']]['name']:<20} {d['name']}  ({io})")
    return "\n".join(lines)
