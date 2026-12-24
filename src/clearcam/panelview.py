"""Fast mm-accurate panel planning canvas. No bitmap copies of copper or drills."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPainterPath, QPolygonF
from PySide6.QtWidgets import QWidget

from .model import Board
from .panelize import PanelParams, PanelPlan, plan_panel
from .simulate import SIMPLE_BOARD, SIMPLE_RAIL
from .panelplan import measure_profile

CELL = QColor(SIMPLE_BOARD)
RAIL = QColor(SIMPLE_RAIL)
INK = QColor("#ffffff")
BACKGROUND = QColor("#000000")
MARGIN_PX = 76.0          # room for the dimension labels around the panel
MIN_DOT_PX = 2.0          # holes never render smaller than this
ZOOM_STEP = 1.25


class PanelSchematicCanvas(QWidget):
    """Black canvas that draws one :class:`PanelPlan`; wheel zoom, drag pan."""

    def __init__(self, board: Board, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._board = board
        self._plan: PanelPlan | None = None
        self.error = ""
        self._profile = None
        self._shape = QPainterPath()
        try:
            self._profile = measure_profile(board)
            for contour in self._profile.contours:
                self._shape.addPolygon(QPolygonF([QPointF(p.x,p.y) for p in contour]))
                self._shape.closeSubpath()
        except ValueError as exc:
            self.error = str(exc)
        self.setToolTip("滚轮缩放 · 拖动平移 · 双击适配；白虚线为 V 割、黑色为锣空、金色为 Mark")
        self._scale = 1.0
        self._offset = QPointF(0.0, 0.0)
        self._drag_start: QPointF | None = None
        self._drag_offset = QPointF(0.0, 0.0)
        self._view_moved = False       # user zoomed/paned: don't auto-fit on edits
        self.setStyleSheet("PanelSchematicCanvas { background: #000000; }")
        self.setMinimumSize(360, 260)
        self.setCursor(Qt.CursorShape.ArrowCursor)

    # -- geometry -----------------------------------------------------------
    def set_params(self, params: PanelParams) -> None:
        """Re-plan from the dialog's parameters and repaint (fast)."""
        try:
            self._plan = plan_panel(self._board, params, self._profile)
            self.error = ""
        except ValueError as exc:
            self.error = str(exc)
            self._plan = None
        if not self._view_moved:
            self.fit()
        self.update()

    @property
    def plan(self) -> PanelPlan | None:
        return self._plan

    def fit(self) -> None:
        self._view_moved = False
        if self._plan is None:
            self.update()
            return
        l, b, r, t = self._plan.panel
        w, h = max(r - l, 1e-6), max(t - b, 1e-6)
        avail_w = max(self.width() - 2 * MARGIN_PX, 10.0)
        avail_h = max(self.height() - 2 * MARGIN_PX, 10.0)
        self._scale = min(avail_w / w, avail_h / h)
        self._offset = QPointF(
            (self.width() - w * self._scale) / 2.0 - l * self._scale,
            (self.height() - h * self._scale) / 2.0 + t * self._scale,
        )

        self.update()

    def to_screen(self, x: float, y: float) -> QPointF:
        """Board mm (y up) -> widget px (y down)."""
        return QPointF(self._offset.x() + x * self._scale,
                       self._offset.y() - y * self._scale)

    def to_board(self, p: QPointF) -> tuple[float, float]:
        return ((p.x() - self._offset.x()) / self._scale,
                (self._offset.y() - p.y()) / self._scale)

    # -- interaction --------------------------------------------------------
    def wheelEvent(self, event) -> None:  # noqa: N802
        if self._plan is None:
            return
        steps = event.angleDelta().y() / 120.0
        if steps == 0:
            return
        factor = ZOOM_STEP ** steps
        anchor = event.position()
        bx, by = self.to_board(anchor)
        self._scale = min(5000, max(self._scale * factor, 1e-3))
        self._offset = QPointF(anchor.x() - bx * self._scale, anchor.y() + by * self._scale)
        self._view_moved = True
        self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start = event.position()
            self._drag_offset = QPointF(self._offset)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_start is None:
            return
        d = event.position() - self._drag_start
        self._offset = QPointF(self._drag_offset.x() + d.x(), self._drag_offset.y() + d.y())
        self._view_moved = True
        self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start = None
            self.setCursor(Qt.CursorShape.ArrowCursor)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        self.fit(); self.update()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if not self._view_moved:
            self.fit()

    # -- painting -----------------------------------------------------------
    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        try:
            self._paint(painter)
        finally:
            painter.end()

    def _paint(self, painter: QPainter) -> None:
        painter.fillRect(self.rect(), BACKGROUND)
        font = QFont(painter.font()); font.setPointSize(9); painter.setFont(font)
        plan = self._plan
        painter.setPen(INK)
        if plan is None:
            painter.drawText(self.rect().adjusted(20,20,-20,-20),
                             Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                             self.error or "请检查板框和参数")
            return

        def rect(box):
            l,b,r,t = box
            return QRectF(self.to_screen(l,t), self.to_screen(r,b))

        def text_at(p, text, width=120, height=20):
            painter.drawText(QRectF(p.x()-width/2, p.y()-height/2, width, height),
                             Qt.AlignmentFlag.AlignCenter, text)

        s = self._scale
        ul, ub, ur, ut = plan.unit
        cx, cy = (ul+ur)/2, (ub+ut)/2
        aw, ah = (ur-ul)*s, (ut-ub)*s
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(CELL)
        # Draw the real board contours when available, including internal windows,
        # transformed about exactly the same centre as the CAM builder.
        use_contours = not self._shape.isEmpty() and (
            self._shape.elementCount()*len(plan.cells) < 1_500_000 or min(aw,ah)>80)
        visible = []
        for n, (dx, dy, alt) in enumerate(plan.cells, 1):
            target = rect((ul+dx,ub+dy,ur+dx,ut+dy))
            if not target.intersects(QRectF(self.rect())):
                continue
            sx = -1 if alt and plan.alternate != "flip_y" else 1
            sy = -1 if alt and plan.alternate != "flip_x" else 1
            if use_contours:
                painter.save()
                painter.translate(target.center())
                painter.scale(sx*s,-sy*s)
                painter.translate(-cx,-cy)
                painter.drawPath(self._shape)
                painter.restore()
            else:
                painter.drawRect(target)
            visible.append((n,target,sx,sy,alt))
        painter.setBrush(QColor("#52bfa6"))
        for tab in plan.tabs:
            painter.drawRect(rect(tab))
        painter.setBrush(RAIL)
        for rail in plan.rails:
            painter.drawRect(rect(rail))

        painter.setBrush(Qt.BrushStyle.NoBrush)
        cutter = QPen(BACKGROUND, max(1.0, s*plan.cut_width))
        cutter.setCapStyle(Qt.PenCapStyle.RoundCap)
        score = QPen(INK, 1.0, Qt.PenStyle.DashLine)
        for a,b,kind in plan.cuts:
            painter.setPen(score if kind == "vcut" else cutter)
            painter.drawLine(self.to_screen(a.x,a.y),self.to_screen(b.x,b.y))

        painter.setPen(QPen(QColor("#E5F5EB"),0))
        for n, target, sx, sy, alt in visible:
            if aw < 28 or ah < 22:
                continue
            # The triangular pin-1 marker distinguishes rotation from true mirroring.
            x = target.left()+5 if sx>0 else target.right()-5
            y = target.top()+5 if sy>0 else target.bottom()-5
            painter.setBrush(INK)
            painter.drawPolygon(QPolygonF([QPointF(x,y), QPointF(x+sx*6,y), QPointF(x,y+sy*6)]))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            suffix = (" 翻面" if sx*sy<0 else " 180°") if alt else ""
            if aw > 48 and ah > 36:
                text_at(target.center(), f"{n:02d}"+(suffix if aw>95 else ""), min(120,aw-8))

        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if plan.fiducial_mask_diameter > plan.fiducial_diameter > 0:
            radius = plan.fiducial_mask_diameter * s / 2
            if radius > MIN_DOT_PX / 2 + 0.6:
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor("#FFCF70"), 0.9))
                for pt in plan.fiducials:
                    painter.drawEllipse(self.to_screen(pt.x, pt.y), radius, radius)
        for points, diameter, colour in ((plan.bites, plan.bite_diameter, BACKGROUND),
                                          (plan.tooling, plan.tooling_diameter, BACKGROUND),
                                          (plan.fiducials, plan.fiducial_diameter, QColor("#FBD169"))):
            radius = max(diameter*s/2, MIN_DOT_PX/2)
            painter.setBrush(colour)
            painter.setPen(QPen(INK,0.7) if radius>=2 else QPen(Qt.PenStyle.NoPen))
            for pt in points:
                painter.drawEllipse(self.to_screen(pt.x,pt.y),radius,radius)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        l,b,r,t = plan.panel
        box = rect(plan.panel)
        painter.setPen(QPen(INK,0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(box)
        y = box.top()-12
        x = box.left()-12
        painter.drawLine(QPointF(box.left(),y),QPointF(box.right(),y))
        painter.drawLine(QPointF(x,box.top()),QPointF(x,box.bottom()))
        for pos in (box.left(),box.right()):
            painter.drawLine(QPointF(pos,y-4),QPointF(pos,y+4))
        for pos in (box.top(),box.bottom()):
            painter.drawLine(QPointF(x-4,pos),QPointF(x+4,pos))
        text_at(QPointF(box.center().x(),y-14), f"{r-l:.3f} mm", 150)
        painter.save()
        painter.translate(x-14,box.center().y()); painter.rotate(-90)
        text_at(QPointF(0,0), f"{t-b:.3f} mm",150)
        painter.restore()
        painter.setPen(QColor("#CBD8E4"))
        pw,ph = plan.pitch
        nx = any(abs(dx-plan.cells[0][0]) > 1e-6 for dx,dy,alt in plan.cells)
        ny = any(abs(dy-plan.cells[0][1]) > 1e-6 for dx,dy,alt in plan.cells)
        gaps = []
        if nx:
            gaps.append(f"X 净距 {max(0,pw-(ur-ul)):.2f}")
        if ny:
            gaps.append(f"Y 净距 {max(0,ph-(ut-ub)):.2f}")
        if plan.rails:
            rl,rb,rr,rt = plan.rails[0]
            rail_w = rt-rb if rb<plan.array[1] or rt>plan.array[3] else rr-rl
            gaps.append(f"边宽 {rail_w:.2f}")
        if gaps:
            text_at(QPointF(box.center().x(),box.bottom()+18),"    ".join(gaps)+"  mm", self.width()-8)
        painter.drawText(QRectF(10,self.height()-24,self.width()-20,20),Qt.AlignmentFlag.AlignCenter,
                         "白虚线 V 割    青色连接桥    黑孔钻孔    金点 Mark")
