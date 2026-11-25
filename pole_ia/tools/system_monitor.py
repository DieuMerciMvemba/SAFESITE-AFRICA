"""
SafeSite Africa — Pôle IA
Mesures système : mémoire du processus, charge CPU, température (Raspberry Pi).
Fonctionne sans psutil (lecture /proc et /sys) pour rester léger sur le Pi.
"""

from __future__ import annotations

import os
import platform
import shutil
import sys
import time
from pathlib import Path
from typing import Optional

THERMAL = Path("/sys/class/thermal/thermal_zone0/temp")


def rss_mb() -> Optional[float]:
    """Mémoire résidente du processus courant, en Mo."""
    try:
        import psutil  # type: ignore
        return round(psutil.Process().memory_info().rss / 1e6, 1)
    except ImportError:
        pass
    status = Path("/proc/self/status")
    if status.is_file():
        for line in status.read_text().splitlines():
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1000, 1)
    return None


def cpu_temperature_c() -> Optional[float]:
    """Température du SoC (Raspberry Pi / Linux). None si indisponible (Windows)."""
    try:
        return round(int(THERMAL.read_text().strip()) / 1000, 1)
    except (OSError, ValueError):
        return None


def throttled() -> Optional[str]:
    """État de bridage du Raspberry Pi (vcgencmd get_throttled), ex. '0x0' = OK."""
    if not shutil.which("vcgencmd"):
        return None
    try:
        import subprocess
        out = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True, timeout=2)
        return out.stdout.strip().split("=")[-1] or None
    except Exception:
        return None


def cpu_percent(interval: float = 0.2) -> Optional[float]:
    try:
        import psutil  # type: ignore
        return psutil.cpu_percent(interval=interval)
    except ImportError:
        pass
    stat = Path("/proc/stat")
    if not stat.is_file():
        return None

    def read():
        vals = list(map(int, stat.read_text().splitlines()[0].split()[1:]))
        return vals[3] + vals[4], sum(vals)
    i1, t1 = read()
    time.sleep(interval)
    i2, t2 = read()
    return round(100 * (1 - (i2 - i1) / max(1, t2 - t1)), 1)


def disk_free_mb(path: str = ".") -> Optional[float]:
    try:
        return round(shutil.disk_usage(path).free / 1e6, 1)
    except OSError:
        return None


def platform_info() -> dict:
    model = None
    p = Path("/proc/device-tree/model")
    if p.is_file():
        model = p.read_text(errors="ignore").strip("\x00 \n")
    return {
        "machine": model or platform.machine(),
        "system": f"{platform.system()} {platform.release()}",
        "python": sys.version.split()[0],
        "cpu_count": os.cpu_count(),
    }


def snapshot(path: str = ".") -> dict:
    return {"rss_mb": rss_mb(), "cpu_percent": cpu_percent(0.1), "temperature_c": cpu_temperature_c(),
            "throttled": throttled(), "disk_free_mb": disk_free_mb(path)}
