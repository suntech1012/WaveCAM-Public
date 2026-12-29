"""Panel (拼板) grid detection from closed outline contours.

Deterministic geometry analysis, no AI: chain the outline/rout layer's
segments into closed loops, take the most common largest closed loop as the
sub-board unit, cluster unit positions into rows/columns and derive the
X/Y pitch -- the distance between the same position on adjacent boards
(all in millimetres).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from statistics import median
from pathlib import Path

from .model import Board, Bounds, Layer


@dataclass(frozen=True, slots=True)
class PanelInfo:
    cols: int
    rows: int
    unit_width: float
    unit_height: float
    pitch_x: float | None  # same-position distance between adjacent columns
    pitch_y: float | None  # same-position distance between adjacent rows


NOMINAL_GRID_MM = 0.1
NOMINAL_TOLERANCE_MM = 0.01


def display_pitch(value: float | None) -> float | None:
    """Snap to the 0.1mm nominal grid when within 10µm, else keep the true value.

    Inch-designed panels land a few µm off metric nominals (e.g. 1.4328in =
    36.39312mm vs 36.4 nominal); snapping absorbs that design-level difference
    for display while genuine deviations (>10µm) stay visible. PanelInfo itself
    always holds the measured truth.
    """
    if value is None:
        return None
    nominal = round(value / NOMINAL_GRID_MM) * NOMINAL_GRID_MM
    return nominal if abs(value - nominal) <= NOMINAL_TOLERANCE_MM else value


def _closed_loops(layer: Layer) -> list[Bounds]:
    """Chain draw segments endpoint-to-endpoint; return bboxes of closed loops."""
    segments = [(draw.start, draw.end) for draw in layer.draws]
    if not segments:
        return []
    adjacency: dict[tuple[float, float], list[int]] = {}
    for index, (start, end) in enumerate(segments):
        for point in (start, end):
            adjacency.setdefault((round(point.x, 3), round(point.y, 3)), []).append(index)
    used = [False] * len(segments)
    loops: list[Bounds] = []
    for first in range(len(segments)):
        if used[first]:
            continue
        used[first] = True
        start_key = (round(segments[first][0].x, 3), round(segments[first][0].y, 3))
        cursor = (round(segments[first][1].x, 3), round(segments[first][1].y, 3))
        points = [segments[first][0], segments[first][1]]
        count = 1
        while cursor != start_key:
            nxt = None
            for candidate in adjacency.get(cursor, []):
                if not used[candidate]:
                    nxt = candidate
                    break
            if nxt is None:
                break
            used[nxt] = True
            count += 1
            start, end = segments[nxt]
            start_point = (round(start.x, 3), round(start.y, 3))
            far = end if start_point == cursor else start
            points.append(far)
            cursor = (round(far.x, 3), round(far.y, 3))
        if cursor == start_key and count >= 3:
            loops.append(Bounds.from_points(points))
    return loops


def _cluster(values: list[float], tolerance: float = 0.1) -> list[float]:
    """Group sorted coordinates into clusters; return each cluster's median."""
    groups: list[list[float]] = []
    for value in sorted(values):
        if groups and value - groups[-1][-1] <= tolerance:
            groups[-1].append(value)
        else:
            groups.append([value])
    return [median(group) for group in groups]


def detect_panel(board: Board) -> PanelInfo | None:
    """Detect a repeated sub-board grid; None for single boards / no outline."""
    # A WaveCAM export has an explicit manufacturing perimeter and a separate
    # unit outline reference. Do not mistake the compensated frame's repeated
    # notches, routing loops, or rail outline for unit pitch.
    generated=any(Path(l.name).stem.lower()=="panel_outline" for l in board.layers)
    candidates=board.layers
    if generated:
        explicit=[l for l in board.layers if l.file_function==("other","unitoutlinereference")]
        if explicit:
            candidates=explicit
        else:
            candidates=[l for l in board.layers if l.kind=="板框" and Path(l.name).stem.lower()!="panel_outline"]
    for layer in candidates:
        if layer.kind not in {"板框", "其他"}:
            continue
        loops = _closed_loops(layer)
        sizes = Counter((round(b.width, 2), round(b.height, 2)) for b in loops)
        repeated = [(size, count) for size, count in sizes.items() if count >= 2]
        if not repeated:
            continue
        (unit_w, unit_h), _ = max(repeated, key=lambda item: item[0][0] * item[0][1])
        units = [b for b in loops
                 if abs(b.width - unit_w) < 0.05 and abs(b.height - unit_h) < 0.05]
        if len(units) < 2:
            continue
        columns = _cluster([b.left for b in units])
        rows = _cluster([b.bottom for b in units])
        if len(columns) < 2 and len(rows) < 2:
            continue
        pitch_x = median([b - a for a, b in zip(columns, columns[1:])]) if len(columns) >= 2 else None
        pitch_y = median([b - a for a, b in zip(rows, rows[1:])]) if len(rows) >= 2 else None
        if (pitch_x is not None and pitch_x < unit_w - 0.05) or (pitch_y is not None and pitch_y < unit_h - 0.05):
            continue
        return PanelInfo(len(columns), len(rows), unit_w, unit_h, pitch_x, pitch_y)
    return None