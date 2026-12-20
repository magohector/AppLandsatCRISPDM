"""Autodetección del mapeo de coordenadas (X/Y, SRS y nombres invertidos)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .crs import to_3857

NAME_CANDIDATE = re.compile(r"^(x|y|este|norte|easting|northing|lon\w*|lng|lat\w*)$")
INVERTED_X = re.compile(r"^(lat\w*|y|norte|northing)$")
INVERTED_Y = re.compile(r"^(lon\w*|lng|x|este|easting)$")
X_HINT = re.compile(r"^(x|este|easting|lon\w*|lng)$")
WEB_MERC_LIMIT = (20037508.0, 20048966.0)


@dataclass
class MappingProposal:
    x_col: str
    y_col: str
    epsg: int
    names_inverted: bool
    pct_inside: float | None
    target_col: str | None
    feature_cols: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    groups: dict = field(default_factory=dict)
    group_warnings: list = field(default_factory=list)
    ranges: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "x_col": self.x_col,
            "y_col": self.y_col,
            "epsg": self.epsg,
            "names_inverted": self.names_inverted,
            "pct_inside": self.pct_inside,
            "target_col": self.target_col,
            "feature_cols": list(self.feature_cols),
            "warnings": list(self.warnings),
            "groups": dict(self.groups),
            "group_warnings": list(self.group_warnings),
            "ranges": dict(self.ranges),
        }


def _numeric_cols(df: pd.DataFrame) -> list[str]:
    cols = []
    for c in df.columns:
        name = str(c)
        if name.startswith("Unnamed"):
            continue
        if pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c]):
            cols.append(name)
    return cols


def _count_inside(xv: np.ndarray, yv: np.ndarray, bbox) -> int:
    if bbox is not None:
        minx, miny, maxx, maxy = bbox
    else:
        minx, maxx = -WEB_MERC_LIMIT[0], WEB_MERC_LIMIT[0]
        miny, maxy = -WEB_MERC_LIMIT[1], WEB_MERC_LIMIT[1]
    ok = (xv >= minx) & (xv <= maxx) & (yv >= miny) & (yv <= maxy)
    return int(np.count_nonzero(ok))


def detect_xy_mapping(df: pd.DataFrame, shape_bbox_3857: tuple | None = None,
                      is_grid: bool = False) -> MappingProposal:
    numeric = _numeric_cols(df)
    if len(numeric) < 2:
        raise ValueError("Se necesitan al menos dos columnas numéricas para las coordenadas.")

    cands = [c for c in numeric if NAME_CANDIDATE.match(c.lower())]
    if len(cands) < 2:
        cands = numeric[:2]
    c1, c2 = cands[0], cands[1]
    v1 = df[c1].to_numpy(dtype=np.float64)
    v2 = df[c2].to_numpy(dtype=np.float64)
    m1 = float(np.nanmax(np.abs(v1)))
    m2 = float(np.nanmax(np.abs(v2)))

    if max(m1, m2) <= 180.0:
        epsg = 4326
        if m1 > 90.0 and m2 <= 90.0:
            x_col, y_col = c1, c2
        elif m2 > 90.0 and m1 <= 90.0:
            x_col, y_col = c2, c1
        elif X_HINT.match(c2.lower()) and not X_HINT.match(c1.lower()):
            x_col, y_col = c2, c1
        else:
            x_col, y_col = c1, c2
        vx = df[x_col].to_numpy(dtype=np.float64)
        vy = df[y_col].to_numpy(dtype=np.float64)
        ex, ey = to_3857(vx, vy, 4326)
        pct = None
        if shape_bbox_3857 is not None:
            pct = _count_inside(ex, ey, shape_bbox_3857) / max(len(ex), 1)
    else:
        epsg = 3857
        nA = _count_inside(v1, v2, shape_bbox_3857)  # c1 -> x, c2 -> y
        nB = _count_inside(v2, v1, shape_bbox_3857)  # c2 -> x, c1 -> y
        # En empate se conserva el orden de columnas (convención de los datos: latitude/lat = X).
        if nB > nA:
            x_col, y_col = c2, c1
        else:
            x_col, y_col = c1, c2
        vx = df[x_col].to_numpy(dtype=np.float64)
        vy = df[y_col].to_numpy(dtype=np.float64)
        pct = None
        if shape_bbox_3857 is not None:
            pct = _count_inside(vx, vy, shape_bbox_3857) / max(len(vx), 1)

    names_inverted = bool(INVERTED_X.match(x_col.lower()) or INVERTED_Y.match(y_col.lower()))
    warnings: list[str] = []
    if names_inverted:
        warnings.append(
            f"Nombres invertidos detectados: '{x_col}' contiene valores de este (X) "
            f"y '{y_col}' de norte (Y)."
        )

    target_col = None
    if not is_grid:
        rest = [c for c in numeric if c not in (x_col, y_col)]
        if "value" in rest:
            target_col = "value"
        elif rest:
            target_col = rest[-1]

    feature_cols = ["x", "y"]
    if not is_grid:
        feature_cols += [c for c in numeric if c not in (x_col, y_col, target_col)]
    else:
        feature_cols += [c for c in numeric if c not in (x_col, y_col)]

    return MappingProposal(
        x_col=x_col,
        y_col=y_col,
        epsg=epsg,
        names_inverted=names_inverted,
        pct_inside=pct,
        target_col=target_col,
        feature_cols=feature_cols,
        warnings=warnings,
    )
