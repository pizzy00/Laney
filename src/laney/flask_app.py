"""Flask web GUI — local-only PCIe lane viewer.

Binds 127.0.0.1:8765 by default. Two routes:
    /                 full page (Jinja-rendered)
    /fragment/state   HTMX swap target, refreshed every 5s

The probe runs on each request rather than on a background thread so the
view always reflects current link state (some devices renegotiate their
link width in real time under load).
"""
from __future__ import annotations

import argparse
import logging
import sys
import time
from dataclasses import asdict
from typing import Optional

from flask import Flask, render_template

from . import hw_probe, lane_model, platforms
from .pci_config import LINK_SPEED_NAME
from .winring0 import WinRing0Unavailable, driver_version

log = logging.getLogger(__name__)


def create_app() -> Flask:
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config["JSON_SORT_KEYS"] = False

    @app.route("/")
    def index():
        return render_template("index.html", state=_safe_state())

    @app.route("/fragment/state")
    def fragment_state():
        return render_template("_state.html", state=_safe_state())

    return app


def _safe_state() -> dict:
    """Run the probe and package it for the template, catching driver errors."""
    started = time.monotonic()
    try:
        devices = hw_probe.probe()
    except WinRing0Unavailable as e:
        return _error_state(f"WinRing0 driver unavailable: {e}")
    except Exception as e:  # noqa: BLE001
        log.exception("probe failed")
        return _error_state(f"Probe failed: {e}")

    platform = platforms.detect_chipset(
        [{"vendor_id": d.vendor_id, "device_id": d.device_id} for d in devices]
    )
    if platform is None:
        return _error_state(
            "No known AMD chipset found among PCI devices. "
            "If this is a non-AMD or unsupported board, add its chipset device "
            "ID to platforms.CHIPSET_BY_DEVICE_ID."
        )

    alloc = lane_model.attribute_devices(devices, platform)

    def slot_view(slot: lane_model.LaneSlot) -> dict:
        d = slot.device
        return {
            "bdf": d.bdf,
            "description": d.description,
            "vendor_id": f"{d.vendor_id:04X}",
            "device_id": f"{d.device_id:04X}",
            "width": slot.width,
            "cap_width": slot.cap_width,
            "speed_name": LINK_SPEED_NAME.get(slot.speed, "?"),
            "cap_speed_name": LINK_SPEED_NAME.get(slot.cap_speed, "?"),
            "downgraded_width": slot.cap_width and slot.width < slot.cap_width,
            "downgraded_speed": slot.cap_speed and slot.speed < slot.cap_speed,
            "aspm_enabled": d.aspm_enabled,
        }

    return {
        "ok": True,
        "platform": {
            "name": platform.name,
            "socket": platform.socket,
            "cpu_lanes": platform.cpu_lanes,
            "cpu_gen": platform.cpu_gen,
            "chipset_uplink": f"PCIe {platform.chipset_uplink_gen} x{platform.chipset_uplink_width}",
            "chipset_downstream_lanes": platform.chipset_downstream_lanes,
            "chipset_downstream_notes": platform.chipset_downstream_notes,
        },
        "driver_version": _driver_version_safe(),
        "cpu": {
            "lanes_used": alloc.cpu_lanes_used,
            "lanes_free": alloc.cpu_lanes_free,
            "slots": [slot_view(s) for s in alloc.cpu_slots],
        },
        "chipset": {
            "lanes_used": alloc.chipset_lanes_used,
            "saturation": alloc.chipset_uplink_saturation(),
            "slots": [slot_view(s) for s in alloc.chipset_slots],
        },
        "warnings": alloc.warnings,
        "probe_seconds": round(time.monotonic() - started, 3),
    }


def _error_state(msg: str) -> dict:
    return {
        "ok": False,
        "error": msg,
        "driver_version": _driver_version_safe(),
    }


def _driver_version_safe() -> Optional[str]:
    try:
        return driver_version()
    except Exception:  # noqa: BLE001
        return None


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description="Laney — PCIe lane viewer")
    p.add_argument("--host", default="0.0.0.0",
                   help="Bind host. Default 0.0.0.0 makes the UI reachable from your LAN (like the Linux pcie-watch sibling). Pass 127.0.0.1 if you want loopback only.")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--debug", action="store_true")
    args = p.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    app = create_app()
    app.run(host=args.host, port=args.port, debug=args.debug, use_reloader=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
