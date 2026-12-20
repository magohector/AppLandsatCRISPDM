"""Turno único para los trabajos que más memoria usan (búsqueda de hiperparámetros y carga de escenas).

Es un bloqueo de archivo del sistema operativo: funciona entre procesos y se libera solo si el proceso muere."""
from __future__ import annotations

import os
import time
from contextlib import contextmanager
from pathlib import Path

WAITING = "En espera: hay otro trabajo pesado en curso"


def _try_lock(fh) -> bool:
    try:
        if os.name == "nt":
            import msvcrt

            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(fh) -> None:
    if os.name == "nt":
        import msvcrt

        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(fh, fcntl.LOCK_UN)


@contextmanager
def heavy_turn(projects_dir, should_cancel=lambda: False, on_wait=lambda: None, poll_s: float = 2.0):
    """Da True cuando toca el turno, o False si se cancela mientras espera."""
    path = Path(projects_dir) / ".turno_pesado.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(path, "a+b")
    got = _try_lock(fh)
    try:
        if not got:
            on_wait()
        while not got and not should_cancel():
            time.sleep(poll_s)
            got = _try_lock(fh)
        yield got
    finally:
        if got:
            _unlock(fh)
        fh.close()
