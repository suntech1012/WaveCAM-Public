"""Zoomable, pannable PCB canvas with Y-up board coordinates.

Layers are composited from cached per-layer bitmaps (see render.py) as a
semi-transparent overlay. Layer visibility is controlled solely by Layer.visible
(the eye icons in the layer list).
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from math import atan2, cos, degrees, floor, hypot, isfinite, sin

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QEnterEvent, QFont, QImage, QMouseEvent, QPainter, QPainterPath, QPaintEvent,
                           QPen, QResizeEvent, QTransform, QWheelEvent)
from PySide6.QtWidgets import QWidget

from .measure import (MeasuredHole, board_holes, hole_pick_score, hole_pitch, item_distance,
                      pick_item, snap_point)
from .model import Board, Component, Layer
from .clearance import COPPER_KINDS, clearance, pick_feature
from .overview import raster_overview
from .panel import PanelInfo, detect_panel, display_pitch
from .render import LayerGeometry, LayerRenderer, sort_layers
from .vias import classify_vias
from .simulate import FINISH_PRESETS, MASK_PRESETS, compose_image, export_png, simulation_notes, material_bounds

BACKGROUND_DARK = "#000000"   # AD20 2D 默认工作区背景（Board Area Color = 黑）
BACKGROUND_LIGHT = "#ffffff"  # 白底模式
# Canvas annotation text (board size / panel pitch / mirror tag / empty hint):
# light blue-grey on the dark default, dark slate on the white background.
ANNOTATION_DARK = "#7e93a5"
ANNOTATION_LIGHT = "#33414d"
OVERLAY_ALPHA = 0.7
# Supersampled simulation buffer budget in pixels (2x2 = 4x the widget area).
SIM_SS_PIXEL_BUDGET = 4_000_000


SILK_KINDS = frozenset({"顶层丝印", "底层丝印"})
HOLE_HOVER_LIMIT = 512


@dataclass(frozen=True, slots=True)
class CanvasStatus:
    """Cursor position in board mm, with the existing WaveCAM zoom convention."""
    position: QPointF | None
    zoom: float
    hit_layers: tuple[str, ...]
    selected_object: str
    side: str | None
    mode: str

    def text(self) -> str:
        point = self.position
        where = "X —  Y —" if point is None else f"X {point.x():.3f}  Y {point.y():.3f} mm"
        parts = [where, f"{self.zoom:.1%}"]
        if self.hit_layers:
            parts.append("光标 " + (self.hit_layers[0] if len(self.hit_layers) == 1
                                      else f"{len(self.hit_layers)} 层"))
        if self.selected_object:
            parts.append(self.selected_object)
        return " · ".join(parts)


@dataclass(slots=True)
class _PaintSample:
    layer: Layer
    cache_key: int
    shift: QPointF
    overview: bool


class _HoleHoverIndex:
    """Both clicks and hover use the same picker; hover has a bounded search."""
    def __init__(self, board: Board) -> None:
        self.hits = sorted(((h.x,i,h) for i,h in enumerate(board_holes(board))),
                           key=lambda a:a[:2])
        self.xs = [x for x,_,_ in self.hits]
        self.max_radius = max((h.major/2 for _,_,h in self.hits),default=0.)

    def pick(self, point: QPointF, radius: float, *, limited=True) -> MeasuredHole | None:
        x,y = point.x(),point.y()
        reach = radius + self.max_radius
        start = bisect_left(self.xs,x-reach)
        end = bisect_right(self.xs,x+reach)
        if limited and end - start > HOLE_HOVER_LIMIT:
            return None
        best = None
        for i in range(start,end):
            _,order,hole = self.hits[i]
            score=hole_pick_score(hole,(x,y),radius,order)
            if score is not None and (best is None or score<best[0]):
                best=score,hole
        return None if best is None else best[1]


class GerberCanvas(QWidget):
    coordinatesChanged = Signal(float, float, float)
    statusChanged = Signal(object)  # CanvasStatus
    silkOpacityChanged = Signal(float)

    def __init__(self) -> None:
        super().__init__()
        self.board = Board()
        self.renderer = LayerRenderer()
        self._overview_scale = None
        self._overview_buffers = {}
        self.scale = 10.0
        self.offset = QPointF(0, 0)
        self._fit_active = True
        self.mirrored = False
        # View rotation in quarter turns clockwise: 0 / 1 / 2 / 3.
        # Layer bitmaps are still rendered in the un-rotated view frame (so the
        # cache is rotation-independent) and rotated when composited; every
        # board<->screen mapping goes through to_screen / to_board.
        self.rotation = 0
        self.mask_preset = "green"
        self.finish_preset = "enig"
        self.folder_shortcut = "Ctrl+O"
        self.dark_background = True  # True = 黑底 (AD20 default), False = 白底
        # View mode: "layered" = AD20 per-layer colours, "sim" = HQDFM-style
        # 实物仿真图, "simple" = JLC-style flat 简易图 (green board / blue rails).
        self.view_mode = "layered"
        self.sim_side = "top"  # which face the simulation / simple view shows: "top" | "bottom"
        self._sim_buffer = None
        self._sim_buffer_key = None
        self.measure_mode = False
        self.measure_kind = "point"
        self.measure_copper: Layer | None = None
        self._measure_notice = ""
        self.highlight_component = None  # Display-only search or DFM marker
        self._measure_sel: list = []
        self._measure_result: dict | None = None
        self._measure_cursor: QPointF | None = None
        self._measure_hover: MeasuredHole | None = None
        self._panel_info: PanelInfo | None = None
        self._material_overlay_bounds = None
        self._via_points: set[tuple[float, float]] | None = None   # drill hits that are vias (过孔), per board
        self._panning = False
        self._last_mouse = QPointF()
        self._hover_screen: QPointF | None = None
        self._painted_key: tuple | None = None
        self._painted_samples: list[_PaintSample] = []
        self._last_status: CanvasStatus | None = None
        self._status_timer = QTimer(self)
        self._status_timer.setSingleShot(True)
        self._status_timer.timeout.connect(self._publish_status)
        self._silk_opacity = 1.0
        self._hole_hover_index: _HoleHoverIndex | None = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(400, 300)
        self.setCursor(Qt.CursorShape.ArrowCursor)

    def set_board(self, board: Board) -> None:
        self.board = board
        self._hover_screen = None
        self._painted_key = None
        self._painted_samples.clear()
        self.highlight_component = None
        self._measure_sel.clear()
        self._measure_result = None
        self._measure_cursor = None
        self._measure_hover = None
        self._hole_hover_index = None
        self._panel_info = detect_panel(board)
        self._material_overlay_bounds = None
        self._overview_scale = None
        self._overview_buffers.clear()
        self._via_points = None
        self._sim_buffer = None
        self._sim_buffer_key = None
        self.rotation = 0
        self.renderer.clear()
        self.fit()
        self._overview_scale = self.scale
        self._overview_origin = QPointF(self.offset)

    @property
    def silk_opacity(self) -> float:
        """Relative to the normal layered-view overlay, not a data-layer change."""
        return self._silk_opacity

    def set_silk_opacity(self, value: float) -> None:
        value = float(value)
        if not isfinite(value) or not 0.0 <= value <= 1.0:
            raise ValueError("Silkscreen opacity must be between 0 and 1.")
        if value != self._silk_opacity:
            self._silk_opacity = value
            self.silkOpacityChanged.emit(value)
            if not self.simulation:
                self.update()
                self._publish_status()

    def _in_canvas(self, screen: QPointF) -> bool:
        return 0 <= screen.x() < self.width() and 0 <= screen.y() < self.height()

    def _painted_view_key(self) -> tuple:
        return (self.width(), self.height(), self.scale, self.offset.x(), self.offset.y(),
                self.mirrored, self.rotation, self._silk_opacity,
                tuple((id(l), l.kind, l.visible, l.object_count) for l in self.board.layers))

    def _hit_layers(self, screen: QPointF) -> tuple[str, ...]:
        # Match the painted view, not inferred copper extents, current tree
        # selection, or stale bitmaps from before a pan/visibility change.
        # Composite views intentionally don't claim a single source layer.
        if self.simulation or self._painted_key != self._painted_view_key():
            return ()
        vx,vy = self._screen_to_view(screen.x(),screen.y())
        names = []
        for sample in reversed(self._painted_samples):
            l = sample.layer
            if sample.overview:
                cached = self._overview_buffers.get(id(l))
                bitmap = cached[1] if cached is not None else None
            else:
                geom = l.render_cache
                bitmap = geom.bitmap if isinstance(geom, LayerGeometry) else None
            if bitmap is None or bitmap.cacheKey() != sample.cache_key:
                # A shared layer's bitmap may have been replaced by another
                # view. Do not report a partial set as one certain hit.
                return ()
            x,y = floor(vx-sample.shift.x()),floor(vy-sample.shift.y())
            if 0 <= x < bitmap.width() and 0 <= y < bitmap.height() and bitmap.pixel(x,y) >> 24:
                names.append(l.display_name or l.name)
        return tuple(names)

    def _selected_status(self) -> str:
        if self.measure_mode and self.measure_kind in {"clearance","annular"}:
            if self._measure_notice:
                return self._measure_notice
            if self._measure_result:
                return self._measure_result["text"]
            if self.measure_kind=="clearance":
                return "最短净距：请依次点击两个孔、铜图元或原始板边"
            return "最小孔环：请选择铜层并点击镀通孔"
        if self.measure_mode and self._measure_sel:
            n = len(self._measure_sel)
            if self.measure_kind in {"hole_size","hole_pitch"}:
                if n == 2 and self._measure_result:
                    return f"孔距 {self._measure_result['pitch']:.3f} mm"
                return self._measure_sel[-1].label
            if self.measure_kind == "edge":
                if n == 2 and self._measure_result:
                    return f"边距 {self._measure_result['dist']:.3f} mm"
                return "边距测量 1/2"
            return f"点距测量 {n}/2"
        if self.highlight_component is not None:
            c = self.highlight_component
            side = {"top": "正面", "bottom": "背面"}.get(c.side)
            return f"{c.refdes} · {side}" if side else c.refdes
        return ""

    def view_status(self) -> CanvasStatus:
        screen = self._hover_screen
        active = bool(self.board.layers) and screen is not None and self._in_canvas(screen)
        return CanvasStatus(self.to_board(screen) if active else None, self.scale/10.0,
                            self._hit_layers(screen) if active else (), self._selected_status(),
                            self.sim_side if self.simulation else None, self.view_mode)

    def _publish_status(self) -> None:
        status = self.view_status()
        if status != self._last_status:
            self._last_status = status
            self.statusChanged.emit(status)

    def _remember_paint(self, samples: list[_PaintSample]) -> None:
        self._painted_key = self._painted_view_key() if not self.simulation and self.board.layers else None
        self._painted_samples = samples
        # Publish outside paint: a receiver may resize or update a status area.
        if self._hover_screen is not None and not self._status_timer.isActive():
            self._status_timer.start(0)


    @property
    def simulation(self) -> bool:
        """Backwards-compatible flag: True in either material view (sim / simple)."""
        return self.view_mode != "layered"

    def set_view_mode(self, mode: str) -> None:
        if mode not in {"layered", "sim", "simple"}:
            raise ValueError(f"unknown view mode: {mode}")
        if mode != self.view_mode:
            self.view_mode = mode
            self.update()
            self._publish_status()

    def set_simulation(self, enabled: bool) -> None:
        """Legacy: toggles the HQDFM-style simulation view on/off."""
        self.set_view_mode("sim" if enabled else "layered")

    def set_simple(self, enabled: bool) -> None:
        self.set_view_mode("simple" if enabled else "layered")

    def set_sim_material(self, *, mask: str | None = None, finish: str | None = None) -> None:
        mask = self.mask_preset if mask is None else mask
        finish = self.finish_preset if finish is None else finish
        if mask not in MASK_PRESETS or finish not in FINISH_PRESETS:
            raise ValueError("未知仿真配色")
        if (mask, finish) != (self.mask_preset, self.finish_preset):
            self.mask_preset, self.finish_preset = mask, finish
            self.update()

    def set_sim_side(self, side: str) -> None:
        """Show the top or the bottom face in the simulation view."""
        if side in {"top", "bottom"} and side != self.sim_side:
            self.sim_side = side
            self.update()
            self._publish_status()

    def set_mirrored(self, mirrored: bool) -> None:
        """Left-right mirror of the board view (Altium-style V,B flip).

        The board point at the view centre stays centred, so the flip reads
        as turning the board over rather than jumping to a new position.
        """
        if mirrored != self.mirrored:
            anchor = self.to_board(self._screen_centre())
            self.mirrored = mirrored
            self.offset = self._offset_for_centre(anchor)
            self.update()
            self._publish_status()

    def set_rotation(self, quarter_turns: int) -> None:
        """Rotate the view by a multiple of 90° clockwise (Altium-style).

        A quarter turn swaps the board's on-screen width and height, so the
        view is re-fitted afterwards to keep the whole board visible.
        ``rotation`` is kept in 0..3.
        """
        turns = int(quarter_turns) % 4
        if turns == self.rotation:
            return
        self.rotation = turns
        self.fit()

    def _screen_centre(self) -> QPointF:
        return QPointF(self.width() / 2, self.height() / 2)

    def rotate_view(self) -> None:
        """Rotate the view 90° clockwise (one press of the 旋转 button)."""
        self.set_rotation(self.rotation + 1)

    def _view_size(self) -> QSize:
        """Size of the un-rotated view frame that covers the widget.

        Quarter / three-quarter turns swap the axes, so the frame is
        (height, width) there; the painter maps it onto the widget.
        """
        w, h = self.width(), self.height()
        return QSize(h, w) if self.rotation % 2 else QSize(w, h)

    def _centre(self) -> QPointF:
        vs = self._view_size()
        return QPointF(vs.width() / 2, vs.height() / 2)

    def _offset_for_centre(self, board: QPointF, screen: QPointF | None = None) -> QPointF:
        """Offset that puts ``board`` (board space) at ``screen`` (default: view centre)."""
        vx, vy = self._view_xy(board.x(), board.y())
        if screen is None:
            anchor = self._centre()
        else:
            anchor = QPointF(*self._screen_to_view(screen.x(), screen.y()))
        return QPointF(anchor.x() - vx * self.scale, anchor.y() + vy * self.scale)

    def _view_xy(self, x: float, y: float) -> tuple[float, float]:
        """Board point -> un-rotated view frame: mirror only.

        The quarter turn itself is applied by the painter when the view frame
        is mapped onto the widget (``_view_to_screen``), so the frame -- and
        with it every cached layer bitmap -- stays rotation-independent.
        """
        return (-x if self.mirrored else x), y

    def _board_xy(self, vx: float, vy: float) -> tuple[float, float]:
        """Inverse of ``_view_xy``: view frame -> board space."""
        return (-vx if self.mirrored else vx), vy

    def set_dark_background(self, dark: bool) -> None:
        """Toggle the workspace background between black and white."""
        if dark != self.dark_background:
            self.dark_background = dark
            self.update()

    @property
    def annotation_color(self) -> str:
        return ANNOTATION_DARK if self.dark_background else ANNOTATION_LIGHT

    def center_on(self, x: float, y: float, min_scale: float = 15.0) -> None:
        """Jump to a board point, centring it and zooming in if too far out."""
        self._fit_active = False
        self.scale = min(20000.0, max(self.scale, min_scale))
        self.offset = self._offset_for_centre(QPointF(x, y))
        self.update()
        self._publish_status()

    def set_highlight(self, component) -> None:
        self.highlight_component = component
        self.update()
        self._publish_status()

    DRILL_KIND = "钻孔"

    def visible_layers(self) -> list[Layer]:
        """Layers to composite, bottom first; only the eye icons control this.

        AD's drawing order puts the drill layer *under* mask / paste / silk
        (it is a documentation layer there). In a CAM viewer holes must stay
        readable with every layer on, so the drill layer is composited last
        (on top) and at full opacity -- see paintEvent."""
        layers = [layer for layer in reversed(sort_layers(self.board.layers)) if layer.visible]
        drill = [layer for layer in layers if layer.kind == self.DRILL_KIND]
        return [layer for layer in layers if layer.kind != self.DRILL_KIND] + drill

    def set_measure_mode(self, enabled: bool) -> None:
        if enabled != self.measure_mode:
            self._measure_notice = ""
            self.measure_mode = enabled
            self._measure_sel = []
            self._measure_result = None
            self._measure_hover = None
            self.setCursor(Qt.CursorShape.CrossCursor if enabled else Qt.CursorShape.ArrowCursor)
            self.update()
            self._publish_status()

    def set_measure_kind(self, kind: str) -> None:
        if kind in {"point", "edge", "hole_size", "hole_pitch", "clearance", "annular"} and kind != self.measure_kind:
            self.measure_kind = kind
            self._measure_notice = ""
            self._measure_sel = []
            self._measure_result = None
            self._measure_hover = None
            self.update()
            self._publish_status()

    def set_measure_copper(self,layer: Layer | None):
        if self.measure_copper is not layer:
            self.measure_copper=layer
            if self.measure_kind in {"clearance","annular"}:
                self._measure_sel=[]
                self._measure_result=None
                self._measure_notice=""
                self._publish_status()
                self.update()

    def _measurement_layers(self):
        selected=self.measure_copper
        if selected is not None and selected.visible and selected.kind in COPPER_KINDS:
            return [selected]
        visible=[l for l in self.board.layers if l.visible and l.kind in COPPER_KINDS]
        if len(visible)==1:
            return visible
        if self.simulation:
            kind="底层线路" if self.sim_side=="bottom" else "顶层线路"
            faces=[l for l in visible if l.kind==kind]
            return faces if len(faces)==1 else []
        return []

    def _feature_measure_click(self,board_pt,radius):
        self._measure_notice=""
        if self._hole_hover_index is None:
            self._hole_hover_index=_HoleHoverIndex(self.board)
        hole=self._hole_hover_index.pick(board_pt,radius,limited=False)
        layers=self._measurement_layers()
        if self.measure_kind=="annular":
            self._measure_result=None
            self._measure_sel=[hole] if hole else []
            if not hole:
                self._measure_notice="未选到钻孔。请点孔内，不要点焊盘。"
                return
            if not layers:
                self._measure_notice="请在左侧选中一张可见的铜层，再点击孔。"
                return
            from .annular import measure_annular_ring
            res=measure_annular_ring(self.board,hole,layers[0])
            if res.distance is None or res.a is None or res.b is None:
                self._measure_notice=res.message
                return
            text=(f"孔环不连续：{res.distance:.3f} mm" if res.status=="breakout"
                  else f"最小孔环 {res.distance:.3f} mm")
            self._measure_result={"a":(res.a.x,res.a.y),"b":(res.b.x,res.b.y),"text":text}
            return
        f=pick_feature(self.board,self.renderer,(board_pt.x(),board_pt.y()),radius,hole,layers)
        if f is None:
            self._measure_notice=("未选到可测特征。可在左侧选中一张铜层，或点击孔、原始板边。"
                                  if not layers else "未选到可测特征，请放大后重新点击。")
            return
        if len(self._measure_sel)==2:
            self._measure_sel=[]
        if self._measure_sel and self._measure_sel[0].key==f.key:
            self._measure_notice="请点击另一个特征。"
            return
        self._measure_sel.append(f)
        self._measure_result=None
        if len(self._measure_sel)==2:
            try:
                res=clearance(*self._measure_sel)
            except ValueError as e:
                self._measure_notice=str(e)
                return
            distance=res['distance']
            res['text']=("最短净距 0.000 mm（接触或重叠）" if res['contact']
                         else f"最短净距 {'≈ ' if not res['exact'] else ''}{distance:.3f} mm")
            self._measure_result=res
        else:
            self._measure_notice=f"已选 {f.label}，请点击第二个特征。"

    def _measure_geoms(self) -> list:
        return [self.renderer.geometry(layer) for layer in self.visible_layers()]

    def _measure_click(self, screen: QPointF) -> None:
        board = self.to_board(screen)
        point = (board.x(), board.y())
        radius = 8.0 / max(self.scale, 1e-6)
        if self.measure_kind in {"clearance","annular"}:
            self._feature_measure_click(board,min(radius,1.25))
            self.update()
            self._publish_status()
            return
        if self.measure_kind in {"hole_size","hole_pitch"}:
            if self._hole_hover_index is None:
                self._hole_hover_index = _HoleHoverIndex(self.board)
            hole = self._hole_hover_index.pick(board,radius,limited=False)
            if hole is None:
                return
            self._measure_hover = None
            if self.measure_kind=="hole_size" or len(self._measure_sel)==2:
                self._measure_sel = [hole]
            elif not self._measure_sel or self._measure_sel[0]!=hole:
                self._measure_sel.append(hole)
            self._measure_result = (hole_pitch(*self._measure_sel)
                                    if len(self._measure_sel) == 2 else None)
        elif self.measure_kind == "point":
            snapped = snap_point(self._measure_geoms(), point, radius)
            self._measure_sel.append(QPointF(snapped[0], snapped[1]))
            if len(self._measure_sel) > 2:
                self._measure_sel = [self._measure_sel[-1]]
            self._measure_result = None
            if len(self._measure_sel) == 2:
                a, b = self._measure_sel
                self._measure_result = {"a": (a.x(), a.y()), "b": (b.x(), b.y())}
        else:
            best = None
            for geom in self._measure_geoms():
                picked = pick_item(geom, point, radius)
                if picked is not None and (best is None or picked[1] < best[1]):
                    best = picked
            if best is None:
                return
            self._measure_sel.append(best[0])
            if len(self._measure_sel) > 2:
                self._measure_sel = [self._measure_sel[-1]]
            self._measure_result = None
            if len(self._measure_sel) == 2:
                dist, c1, c2 = item_distance(self._measure_sel[0], self._measure_sel[1])
                self._measure_result = {"a": c1, "b": c2, "dist": dist}
        self.update()
        self._publish_status()

    def fit(self) -> None:
        self._fit_active = True
        self._overview_scale = None
        bounds = self.board.bounds
        if bounds is None:
            self.scale = 10.0
            centre = self._centre()
            self.offset = QPointF(centre.x(), centre.y())
            self.update()
            self._publish_status()
            return
        margin = max(0.2, min(4.0, max(bounds.width, bounds.height) * 0.035))
        bounds = bounds.expand(margin)
        width = max(bounds.width, 0.1)
        height = max(bounds.height, 0.1)
        vs = self._view_size()
        self.scale = max(0.02, min((vs.width() - 80) / width, (vs.height() - 80) / height))
        center_x = (bounds.left + bounds.right) / 2
        center_y = (bounds.bottom + bounds.top) / 2
        self.offset = self._offset_for_centre(QPointF(center_x, center_y))
        self.update()
        self._publish_status()

    def resizeEvent(self, event: QResizeEvent) -> None:
        """Recompute a fitted board once Qt has given the canvas its real size.

        Opening a file before the main window is shown (including a second
        project window) initially fits a 640x480 placeholder. A later layout
        resize must not leave this obsolete transform in the actual viewport.
        For a manually panned/zoomed view, preserve the board point under the
        viewport centre instead of discarding the operator's chosen zoom.
        """
        super().resizeEvent(event)
        if not hasattr(self, "board") or not self.board.layers:
            return
        old, new = event.oldSize(), event.size()
        if min(new.width(), new.height()) <= 0:
            return
        if self._fit_active or old.width() <= 0 or old.height() <= 0:
            self.fit()
            self._overview_scale = self.scale
            self._overview_origin = QPointF(self.offset)
        else:
            dw, dh = new.width() - old.width(), new.height() - old.height()
            if self.rotation % 2:
                dw, dh = dh, dw
            self.offset += QPointF(dw / 2, dh / 2)
            self.update()
            self._publish_status()
        self._overview_buffers.clear()

    def _view_to_screen(self, vx: float, vy: float) -> tuple[float, float]:
        """Un-rotated view frame -> widget pixels (same mapping as _apply_view_transform)."""
        r = self.rotation
        if not r:
            return vx, vy
        vs = self._view_size()
        dx, dy = vx - vs.width() / 2, vy - vs.height() / 2
        if r == 1:
            dx, dy = -dy, dx
        elif r == 2:
            dx, dy = -dx, -dy
        else:
            dx, dy = dy, -dx
        return self.width() / 2 + dx, self.height() / 2 + dy

    def _screen_to_view(self, sx: float, sy: float) -> tuple[float, float]:
        """Inverse of ``_view_to_screen``."""
        r = self.rotation
        vs = self._view_size()
        dx, dy = sx - self.width() / 2, sy - self.height() / 2
        if not r:
            return sx, sy
        if r == 1:
            dx, dy = dy, -dx
        elif r == 2:
            dx, dy = -dx, -dy
        else:
            dx, dy = -dy, dx
        return vs.width() / 2 + dx, vs.height() / 2 + dy

    def to_view(self, x: float, y: float) -> QPointF:
        """Board point -> un-rotated view frame (what the layer bitmaps use)."""
        vx, vy = self._view_xy(x, y)
        return QPointF(vx * self.scale + self.offset.x(), -vy * self.scale + self.offset.y())

    def to_screen(self, x: float, y: float) -> QPointF:
        """Board point -> widget pixels (upright annotations, picking)."""
        p = self.to_view(x, y)
        return QPointF(*self._view_to_screen(p.x(), p.y()))

    def to_board(self, screen: QPointF) -> QPointF:
        vx, vy = self._screen_to_view(screen.x(), screen.y())
        vx = (vx - self.offset.x()) / self.scale
        vy = (self.offset.y() - vy) / self.scale
        bx, by = self._board_xy(vx, vy)
        return QPointF(bx, by)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        background = BACKGROUND_DARK if self.dark_background else BACKGROUND_LIGHT
        # Simulation is a transparent face composited over this workspace.
        # Keep its cached material colors and its PNG export independent.
        painter.fillRect(self.rect(), QColor(background))
        if not self.board.layers:
            self._paint_empty(painter)
            self._remember_paint([])
            return
        # Board content is drawn in the un-rotated view frame and mapped onto
        # the widget as a whole; annotations / measure marks are drawn after,
        # in screen space, so their text stays upright.
        painter.save()
        self._apply_view_transform(painter)
        vs = self._view_size()
        samples = []
        if self.simulation:
            self._paint_simulation(painter, vs)
        else:
            for layer in self.visible_layers():
                opacity = 1.0 if layer.kind == self.DRILL_KIND else OVERLAY_ALPHA
                if layer.kind in SILK_KINDS:
                    opacity *= self._silk_opacity
                    if opacity == 0.0:
                        continue
                if layer.kind == self.DRILL_KIND:
                    # vias (过孔) get AD's "Via Holes" colour instead of the teal
                    # "Pad Holes"; classify once per board, flag the fills, drop
                    # the cached bitmap only when flags actually changed.
                    geometry = self.renderer.geometry(layer)
                    if self._via_points is None:
                        self._via_points = classify_vias(self.board)
                    if geometry.mark_vias(self._via_points):
                        geometry.bitmap = None
                overview = (layer.kind != self.DRILL_KIND and layer.render_cache is None
                            and len(layer.draws) >= 12000 and self.scale == self._overview_scale
                            and self.offset == self._overview_origin and not self.measure_mode)
                if overview:
                    key = (vs.width(), vs.height(), self.scale, self.offset.x(), self.offset.y(),
                           self.mirrored, layer.object_count)
                    cached = self._overview_buffers.get(id(layer))
                    if cached is None or cached[0] != key:
                        cached = (key, raster_overview(layer, vs, self.scale, self.offset, self.mirrored))
                        self._overview_buffers[id(layer)] = cached
                    bitmap, rendered_offset = cached[1], self.offset
                else:
                    bitmap, rendered_offset = self.renderer.layer_image(
                        layer, vs, self.scale, self.offset, mirrored=self.mirrored)
                # Opacity changes only this composite, not cached bitmaps or CAD data.
                shift = self.offset - rendered_offset
                painter.setOpacity(opacity)
                painter.drawImage(shift, bitmap)
                painter.setOpacity(1.0)
                samples.append(_PaintSample(layer, bitmap.cacheKey(), shift, overview))
        painter.restore()
        self._remember_paint(samples)
        self._paint_overlay(painter)
        if self.measure_mode:
            self._paint_measure(painter)
        if self.highlight_component is not None:
            self._paint_highlight(painter)

    def _apply_view_transform(self, painter: QPainter) -> None:
        """Map the un-rotated view frame onto the widget (rotation only)."""
        if not self.rotation:
            return
        vs = self._view_size()
        painter.translate(self.width() / 2, self.height() / 2)
        painter.rotate(90.0 * self.rotation)
        painter.translate(-vs.width() / 2, -vs.height() / 2)

    def simulation_notes(self, side: str | None = None) -> list[str]:
        """Surface missing or approximate data rather than promising CAM precision."""
        return simulation_notes(self.board, self.sim_side if side is None else side)

    def export_simulation_png(self, filename: str, *, side: str | None = None,
                              long_edge: int = 2400, transparent: bool = False
                              ) -> tuple[int, int]:
        """Export the whole board without overlays, independently of view zoom.

        An explicit side uses its conventional orientation. With no side,
        preserve the current mirror choice and rotation.
        """
        return export_png(self.board, self.renderer, filename,
                          side=self.sim_side if side is None else side,
                          mirrored=self.mirrored if side is None else side == "bottom",
                          rotation=self.rotation if side is None else 0, long_edge=long_edge,
                          transparent=transparent, mask_preset=self.mask_preset,
                          finish_preset=self.finish_preset)

    def _paint_simulation(self, painter: QPainter, vs: QSize) -> None:
        w, h = vs.width(), vs.height()
        if min(w, h) < 1:
            return
        ss = 2 if w * h * 4 <= SIM_SS_PIXEL_BUDGET else 1
        states = tuple((id(l), l.kind, l.visible, l.object_count) for l in self.board.layers)
        key = (self.scale, self.offset.x(), self.offset.y(), self.mirrored, self.rotation,
               w, h, ss, states, self.sim_side, self.mask_preset, self.finish_preset, self.view_mode)
        if self._sim_buffer is None or self._sim_buffer_key != key:
            self._sim_buffer = compose_image(
                self.board, self.renderer, QSize(w*ss, h*ss), self.scale*ss,
                QPointF(self.offset.x()*ss, self.offset.y()*ss),
                mirrored=self.mirrored, side=self.sim_side, simple=self.view_mode == "simple",
                mask_preset=self.mask_preset, finish_preset=self.finish_preset)
            self._sim_buffer_key = key
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, ss > 1)
        painter.drawImage(QRectF(0, 0, w, h), self._sim_buffer)

    def _paint_highlight(self, painter: QPainter) -> None:
        comp = self.highlight_component
        sp = self.to_screen(comp.x, comp.y)
        # Search or DFM can highlight an approximate center. This is an emphasis
        # marker, not the footprint boundary. Keep it readable at all zooms.
        half = max(8., min(52., 1.5*self.scale))
        color = QColor("#00e5ff")
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        box = QRectF(sp.x()-half, sp.y()-half, 2*half, 2*half)
        arm = half + 7
        arms = ((sp.x()-arm, sp.y(), sp.x()-half, sp.y()),
                (sp.x()+half, sp.y(), sp.x()+arm, sp.y()),
                (sp.x(), sp.y()-arm, sp.x(), sp.y()-half),
                (sp.x(), sp.y()+half, sp.x(), sp.y()+arm))
        for ink,width in ((QColor("#071826"), 4), (color, 1.7)):
            painter.setPen(QPen(ink, width))
            painter.drawRoundedRect(box, 2, 2)
            for x,y,a,b in arms:
                painter.drawLine(QPointF(x,y),QPointF(a,b))
        label = f"{comp.refdes}  ({comp.x:.3f}, {comp.y:.3f}) mm"
        font = painter.font()
        font.setPointSize(10)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        label = metrics.elidedText(label, Qt.TextElideMode.ElideRight, max(20,self.width()-24))
        width = metrics.horizontalAdvance(label) + 14
        left = sp.x()+half+10
        if left+width > self.width()-4:
            left = sp.x()-half-width-10
        box = QRectF(max(4,min(left,self.width()-width-4)),
                     max(4,min(sp.y()-half,self.height()-26)),width,22)
        painter.setPen(QPen(QColor(0, 229, 255, 160), 1))
        painter.setBrush(QColor(7, 24, 38, 240))
        painter.drawRoundedRect(box, 5, 5)
        painter.setPen(color)
        painter.drawText(QPointF(box.x()+7,box.y()+15), label)
        painter.restore()

    def _measure_label(self, painter: QPainter, x: float, y: float, text: str) -> None:
        font = painter.font()
        font.setPointSize(10)
        painter.setFont(font)
        width = painter.fontMetrics().horizontalAdvance(text) + 14
        # keep the tag inside the canvas
        box = QRectF(max(4.0, min(x, self.width() - width - 4)),
                     max(4.0, min(y, self.height() - 26)), width, 22)
        painter.setPen(QPen(QColor(0, 229, 255, 100), 1))
        painter.setBrush(QColor(10, 16, 24, 225))
        painter.drawRoundedRect(box, 5, 5)
        painter.setPen(QColor("#00e5ff"))
        painter.drawText(QPointF(box.x() + 7, box.y() + 15), text)

    def _paint_hole_measure(self, painter: QPainter) -> None:
        selected = list(self._measure_sel)
        hover = self._measure_hover
        if self.measure_kind!="hole_pitch" or len(selected)!=1 or hover in selected:
            hover=None
        marks = selected + ([hover] if hover else [])
        if not marks:
            return
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for index,hole in enumerate(marks):
            sp=self.to_screen(*hole.center)
            edge=self.to_screen(hole.x+cos(hole.angle),hole.y+sin(hole.angle))
            axis=degrees(atan2(edge.y()-sp.y(),edge.x()-sp.x()))
            a,b=hole.major*self.scale/2,hole.minor*self.scale/2
            colour=QColor("#00e5ff") if index<len(selected) else QColor(0,229,255,120)
            painter.setPen(QPen(colour,1.4))
            painter.save()
            painter.translate(sp)
            painter.rotate(axis)
            rect=QRectF(-a,-b,2*a,2*b)
            if hole.shape=="slot":
                painter.drawRoundedRect(rect,b,b,Qt.SizeMode.AbsoluteSize)
            else:
                painter.drawEllipse(rect)
            painter.restore()
            painter.drawLine(QPointF(sp.x()-4,sp.y()),QPointF(sp.x()+4,sp.y()))
            painter.drawLine(QPointF(sp.x(),sp.y()-4),QPointF(sp.x(),sp.y()+4))
            if self.measure_kind=="hole_size" or len(marks)==1:
                self._measure_label(painter,sp.x()+max(a,4)+6,sp.y()-max(b,4)-24,hole.label)
        if len(marks)!=2:
            return
        result=hole_pitch(*marks)
        sa,sb=(self.to_screen(*h.center) for h in marks)
        painter.setPen(QPen(QColor("#00e5ff"),1.2))
        painter.drawLine(sa,sb)
        text=f"孔距 {result['pitch']:.3f} mm   ΔX {result['dx']:.3f}   ΔY {result['dy']:.3f}"
        if result['gap'] is not None:
            text+=f"   中心线净距 {result['gap']:.3f} mm"
        self._measure_label(painter,(sa.x()+sb.x())/2+10,(sa.y()+sb.y())/2-27,text)

    def _paint_feature_measure(self,painter):
        if self.measure_kind=="clearance" and self._measure_sel:
            painter.save()
            vs=self._view_size()
            painter.translate(self.width()/2,self.height()/2)
            painter.rotate(90.0*self.rotation)
            painter.translate(-vs.width()/2,-vs.height()/2)
            painter.translate(self.offset)
            painter.scale(self.scale,-self.scale)
            painter.scale(-1 if self.mirrored else 1,1)
            pen=QPen(QColor("#00e5ff"),1.5)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for f in self._measure_sel:
                painter.drawPath(f.path)
            painter.restore()
        if self._measure_result:
            a,b=(self.to_screen(*self._measure_result[k]) for k in ("a","b"))
            painter.setPen(QPen(QColor("#00e5ff"),1.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawLine(a,b)
            for pt in (a,b):
                painter.drawEllipse(pt,3,3)
            text=self._measure_result["text"]
            self._measure_label(painter,(a.x()+b.x())/2+8,(a.y()+b.y())/2-32,text)
        elif self._measure_notice:
            self._measure_label(painter,15,15,self._measure_notice)

    def _paint_measure(self, painter: QPainter) -> None:
        if self.measure_kind in {"clearance","annular"}:
            self._paint_feature_measure(painter)
            return
        if self.measure_kind in {"hole_size","hole_pitch"}:
            self._paint_hole_measure(painter)
            return
        if self.measure_kind == "edge" and self._measure_sel:
            painter.save()
            # board space -> un-rotated view frame (mirror + Y flip), then the
            # same clockwise quarter turn the painter applies to the frame
            vs = self._view_size()
            painter.translate(self.width() / 2, self.height() / 2)
            painter.rotate(90.0 * self.rotation)
            painter.translate(-vs.width() / 2, -vs.height() / 2)
            painter.translate(self.offset)
            painter.scale(self.scale, -self.scale)
            painter.scale(-1 if self.mirrored else 1, 1)
            pen = QPen(QColor("#00e5ff"))
            pen.setWidthF(1.5)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for item in self._measure_sel:
                painter.drawPath(item.path)
            painter.restore()
        pts: list[tuple] = []
        if self.measure_kind == "point":
            pts = [(p.x(), p.y()) for p in self._measure_sel]
            if len(pts) == 1 and self._measure_cursor is not None:
                pts.append((self._measure_cursor.x(), self._measure_cursor.y()))
        elif self._measure_result is not None:
            pts = [self._measure_result["a"], self._measure_result["b"]]
        if not pts:
            return
        screen = [self.to_screen(x, y) for x, y in pts]
        painter.setPen(QPen(QColor("#00e5ff"), 1.2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for sp in screen:
            painter.drawEllipse(sp, 3, 3)
        if len(screen) != 2:
            return
        painter.drawLine(screen[0], screen[1])
        if self.measure_kind == "point" and len(self._measure_sel) == 2:
            (ax, ay), (bx, by) = pts
            text = f"ΔX {abs(bx - ax):.3f}  ΔY {abs(by - ay):.3f}  L {hypot(bx - ax, by - ay):.3f} mm"
        elif self._measure_result is not None:
            text = f"边距 {self._measure_result['dist']:.3f} mm"
        else:
            return
        mid = QPointF((screen[0].x() + screen[1].x()) / 2, (screen[0].y() + screen[1].y()) / 2)
        font = painter.font()
        font.setPointSize(10)
        painter.setFont(font)
        width = painter.fontMetrics().horizontalAdvance(text) + 14
        box = QRectF(mid.x() + 10, mid.y() - 27, width, 22)
        painter.setPen(QPen(QColor(0, 229, 255, 100), 1))
        painter.setBrush(QColor(10, 16, 24, 225))
        painter.drawRoundedRect(box, 5, 5)
        painter.setPen(QColor("#00e5ff"))
        painter.drawText(QPointF(box.x() + 7, box.y() + 15), text)

    def _paint_empty(self, painter: QPainter) -> None:
        font = painter.font()
        painter.setPen(QColor(self.annotation_color))
        center = self.height() // 2
        align = Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap
        lines = (
            ("拖入压缩包或工程文件夹即可打开", 16, QFont.Weight.DemiBold, center - 64, 54),
            ("Gerber（ZIP / RAR） · ODB++（TGZ / TAR.GZ / ZIP，仅预览）",
             10, QFont.Weight.Normal, center - 7, 38),
            (f"也可点击「打开」或按 {self.folder_shortcut}", 10, QFont.Weight.Normal, center + 32, 30),
        )
        for message, size, weight, y, height in lines:
            font.setPointSize(size)
            font.setWeight(weight)
            painter.setFont(font)
            painter.drawText(QRectF(16, y, max(1, self.width() - 32), height), align, message)

    def _paint_overlay(self, painter: QPainter) -> None:
        if self.view_mode in {"sim","simple"}:
            if self._material_overlay_bounds is None:
                self._material_overlay_bounds = material_bounds(self.board)
            bounds = self._material_overlay_bounds
        else:
            bounds = self.board.bounds
        font = painter.font()
        font.setPointSize(9)
        painter.setFont(font)
        painter.setPen(QColor(self.annotation_color))
        if self._panel_info is not None:
            info = self._panel_info
            pitch_x = display_pitch(info.pitch_x)
            pitch_y = display_pitch(info.pitch_y)
            text_x = f"{pitch_x:.3f}" if pitch_x is not None else "—"
            text_y = f"{pitch_y:.3f}" if pitch_y is not None else "—"
            painter.drawText(20, self.height() - 40, f"拼板间距  X {text_x} mm   Y {text_y} mm")
        if bounds is not None:
            text = f"{bounds.width:.3f} × {bounds.height:.3f} mm"
            if self.view_mode in {"sim", "simple"}:
                label = "简易图" if self.view_mode == "simple" else "仿真"
                text += f"    {label} · {'背面' if self.sim_side == 'bottom' else '正面'}"
            if self.mirrored:
                text += "    镜像视图"
            if self.rotation:
                text += f"    旋转 {90 * self.rotation}°"
            painter.drawText(20, self.height() - 20, text)

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if not delta:
            return
        factor = 1.20 if delta > 0 else 1 / 1.20
        self._hover_screen = event.position()
        self.zoom_at(event.position(), factor)
        event.accept()

    def zoom_at(self, screen: QPointF, factor: float) -> None:
        board = self.to_board(screen)
        self._fit_active = False
        self.scale = min(20000.0, max(0.01, self.scale * factor))
        self.offset = self._offset_for_centre(board, screen)
        self.coordinatesChanged.emit(board.x(), board.y(), self.scale / 10.0)
        self.update()
        self._publish_status()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._hover_screen = event.position()
        if self.measure_mode and event.button() == Qt.MouseButton.LeftButton:
            self._measure_click(event.position())
            self._publish_status()
            event.accept()
            return
        if event.button() in {Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton}:
            self._panning = True
            self._last_mouse = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()

    def enterEvent(self, event: QEnterEvent) -> None:
        self._hover_screen = event.position()
        self._publish_status()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self._hover_screen = None
        self._measure_cursor = None
        self._measure_hover = None
        if self.measure_mode:
            self.update()
        self._publish_status()
        super().leaveEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        screen = event.position()
        self._hover_screen = screen
        if self._panning:
            x,y = self._screen_to_view(screen.x(),screen.y())
            a,b = self._screen_to_view(self._last_mouse.x(),self._last_mouse.y())
            self._fit_active = False
            self.offset += QPointF(x-a,y-b)
            self._last_mouse = screen
            self.update()
        board = self.to_board(screen)
        if self.measure_mode:
            self._measure_hover = None
            active = self._in_canvas(screen)
            if (active and self.measure_kind == "hole_pitch" and len(self._measure_sel) == 1
                    and self._hole_hover_index is not None):
                self._measure_hover = self._hole_hover_index.pick(board, 8.0 / max(self.scale, 1e-6))
            self._measure_cursor = board if active else None
            self.update()
        self.coordinatesChanged.emit(board.x(), board.y(), self.scale / 10.0)
        self._publish_status()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() in {Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton}:
            self._panning = False
            self.setCursor(Qt.CursorShape.CrossCursor if self.measure_mode else Qt.CursorShape.ArrowCursor)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Home:
            self.fit()
        elif event.key() == Qt.Key.Key_Escape and self.measure_mode:
            self._measure_notice=""
            self._measure_sel = []
            self._measure_result = None
            self._measure_hover = None
            self.update()
            self._publish_status()
        else:
            super().keyPressEvent(event)