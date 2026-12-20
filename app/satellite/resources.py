"""Recursos del servidor (CPU, RAM, disco) y número de descargas simultáneas.

Sin dependencias nuevas: usa psutil si está instalado; si no, la API de Windows o /proc/meminfo.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

GB = 1024 ** 3
RAM_PER_WORKER_GB = 0.5   # margen de memoria por descarga simultánea (búfer + sesión HTTP + SO)


def _ram_gb() -> tuple[float | None, float | None]:
    """(total, disponible) en GB, o (None, None) si no se puede medir."""
    try:
        import psutil  # type: ignore

        vm = psutil.virtual_memory()
        return vm.total / GB, vm.available / GB
    except ImportError:
        pass
    if os.name == "nt":
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]

        st = MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return st.ullTotalPhys / GB, st.ullAvailPhys / GB
        return None, None
    try:
        info = {}
        with open("/proc/meminfo", encoding="ascii") as f:
            for line in f:
                k, v = line.split(":", 1)
                info[k] = int(v.strip().split()[0]) * 1024
        return info["MemTotal"] / GB, info.get("MemAvailable", info["MemFree"]) / GB
    except (OSError, KeyError, ValueError):
        return None, None


def disk_free_gb(path: Path | str) -> float:
    p = Path(path)
    while not p.exists() and p.parent != p:
        p = p.parent
    return shutil.disk_usage(p).free / GB


def snapshot(path: Path | str) -> dict:
    total, avail = _ram_gb()
    return {"cpu": os.cpu_count() or 1,
            "ram_total_gb": None if total is None else round(total, 1),
            "ram_free_gb": None if avail is None else round(avail, 1),
            "disk_free_gb": round(disk_free_gb(path), 1)}


def recommended_workers(setting: str | int, max_workers: int, path: Path | str) -> tuple[int, dict]:
    """Descargas simultáneas. setting='auto': min(CPU, RAM libre / 0,5 GB, tope); un entero fija el valor.
    Devuelve (n, explicación) para mostrarlo en la página."""
    snap = snapshot(path)
    tope = max(1, int(max_workers))
    raw = str(setting).strip().lower()
    if raw != "auto":
        try:
            n = max(1, int(raw))
            return n, {**snap, "mode": "fijo", "workers": n}
        except ValueError:
            pass
    by_ram = tope if snap["ram_free_gb"] is None else max(1, int(snap["ram_free_gb"] // RAM_PER_WORKER_GB))
    n = max(1, min(snap["cpu"], by_ram, tope))
    return n, {**snap, "mode": "auto", "workers": n, "max_workers": tope}
