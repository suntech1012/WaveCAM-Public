"""Fast mm-accurate panel planning canvas. No bitmap copies of copper or drills."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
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
MARGIN_PX = 48.0          # room for the dimension labels around the panel
MIN_DOT_PX = 2.0          # holes never render smaller than this
ZOOM_STEP = 1.25


class PanelSchematicCanvas(QWidget):
    """Black canvas that draws one :class:`PanelPlan`; wheel zoom, drag pan."""

    bridge_edited = Signal(object, object)  # lane.key, local centre positions
    bridge_message = Signal(str)
    feature_edited = Signal(str, int, float, float)  # kind, index, board mm
    edge_edited = Signal(object, float, float)  # key, local position, across-gap pick

    def __init__(self, board: Board, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._board = board
        self._plan: PanelPlan | None = None
        self.error = ""
        self._profile = None
        self._preview_cache = {}
        self._shape = QPainterPath()
        self._edge_guide = QPainterPath()
        try:
            self._profile = measure_profile(board)
            for contour in self._profile.contours:
                self._shape.addPolygon(QPolygonF([QPointF(p.x,p.y) for p in contour]))
                self._shape.closeSubpath()
            if self._profile.contours:
                ring = self._profile.contours[0]
                for a,b in zip(ring,ring[1:]+ring[:1]):
                    if abs(a.x-b.x)>1.e-7 and abs(a.y-b.y)>1.e-7:
                        self._edge_guide.moveTo(a.x,a.y)
                        self._edge_guide.lineTo(b.x,b.y)
        except ValueError as exc:
            self.error = str(exc)
        self.setToolTip("滚轮缩放 · 拖动平移 · 双击适配；白虚线为 V 割、黑色为锣空、金色为 Mark")
        self._scale = 1.0
        self._view_orientation = "auto"
        self._rotated = False
        self._offset = QPointF(0.0, 0.0)
        self._drag_start: QPointF | None = None
        self._drag_offset = QPointF(0.0, 0.0)
        self._feature_mode = False
        self._feature_drag = self._feature_cursor = None
        self._bridge_edit_mode = False
        self._edge_mode = False
        self._edge_drag = self._edge_cursor = None
        self._bridge_drag = None
        self._bridge_drag_center = None
        self._view_moved = False       # user zoomed/paned: don't auto-fit on edits
        self.setStyleSheet("PanelSchematicCanvas { background: #000000; }")
        self.setMinimumSize(360, 260)
        self.setCursor(Qt.CursorShape.ArrowCursor)

    # -- geometry -----------------------------------------------------------
    def plan_for(self, params: PanelParams) -> PanelPlan:
        return plan_panel(self._board, params, self._profile, preview_cache=self._preview_cache)

    def set_params(self, params: PanelParams) -> None:
        """Re-plan from the dialog's parameters and repaint (fast)."""
        self._bridge_drag = None
        self._bridge_drag_center = None
        self._feature_drag = self._feature_cursor = None
        self._edge_params = params
        self._edge_drag = self._edge_cursor = None
        try:
            self._plan = self.plan_for(params)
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
        upright = min(avail_w / w, avail_h / h)
        rotated = min(avail_w / h, avail_h / w)
        self._rotated = (self._view_orientation == "rotate" or
                         self._view_orientation == "auto" and rotated > upright * 1.15)
        self._scale = rotated if self._rotated else upright
        # View-only transform. Manufacturing mm, source arrays, and exports never rotate.
        x, y = (l+r)/2, (b+t)/2
        u, v = self._view_xy(x,y)
        self._offset = QPointF(self.width()/2-u*self._scale,
                               self.height()/2-v*self._scale)
        self.update()

    def set_view_orientation(self, orientation: str) -> None:
        if orientation not in ("auto", "original", "rotate"):
            raise ValueError("Unknown view orientation")
        self._view_orientation = orientation
        self._drag_start = None
        self._bridge_drag = self._bridge_drag_center = None
        self._edge_drag = self._edge_cursor = None
        self._feature_drag = self._feature_cursor = None
        self.fit()

    def _view_xy(self, x: float, y: float) -> tuple[float, float]:
        return (y,x) if self._rotated else (x,-y)

    def to_screen(self, x: float, y: float) -> QPointF:
        """Board mm (y up) -> widget px, optionally 90° view-only rotation."""
        u,v=self._view_xy(x,y)
        return QPointF(self._offset.x()+u*self._scale,self._offset.y()+v*self._scale)

    def to_board(self, p: QPointF) -> tuple[float, float]:
        u,v=(p.x()-self._offset.x())/self._scale,(p.y()-self._offset.y())/self._scale
        return (v,u) if self._rotated else (u,-v)

    # -- interaction --------------------------------------------------------
    def set_bridge_edit_mode(self, enabled: bool):
        self._bridge_edit_mode = enabled
        self._bridge_drag = None
        self._bridge_drag_center = None
        self.setToolTip("拖动桥移动 · 双击间隙新增 · 右键删除 · 滚轮缩放" if enabled
                        else "滚轮缩放 · 拖动平移 · 双击适配")
        self.update()

    def set_edge_mode(self, enabled):
        self._edge_mode = enabled
        self._edge_cursor = self._edge_drag = self._drag_start = None
        self.setCursor(Qt.CursorShape.CrossCursor if enabled else Qt.CursorShape.ArrowCursor)
        self.setToolTip("滚轮放大 · 单击圆弧或斜边间隙选桥 · 拖动桥改位 · 右键平移 · Ctrl+Z 撤销"
                        if enabled else "滚轮缩放 · 拖动平移 · 双击适配")
        self.update()

    def set_feature_mode(self, enabled):
        self._feature_mode = enabled
        self._feature_drag = self._feature_cursor = None
        self._drag_start = None
        self.setCursor(Qt.CursorShape.CrossCursor if enabled else Qt.CursorShape.ArrowCursor)
        self.setToolTip("拖动 Mark 或定位孔，松开时验证位置 · 右键平移"
                        if enabled else "滚轮缩放 · 拖动平移 · 双击适配")
        self.update()

    def _feature_at(self, position):
        if not self.plan:
            return None
        candidates=[]
        for kind,points,diameter in (
                ("tooling",self.plan.tooling,self.plan.tooling_diameter),
                ("mark",self.plan.fiducials,self.plan.fiducial_mask_diameter)):
            for i,pt in enumerate(points):
                d=(self.to_screen(pt.x,pt.y)-position).manhattanLength()
                if d<=max(6.,diameter*self._scale/2):
                    candidates.append((d,kind,i,pt))
        candidates.sort(key=lambda item:item[0])
        if not candidates or (len(candidates)>1 and candidates[1][0]-candidates[0][0]<2):
            return None
        return candidates[0][1:]

    def _edge_key(self, position):
        # Only a hit on the actual polygon locks a drag to an existing key.
        plan,p = self.plan,self._edge_params
        if not plan:
            return None
        for tab in plan.visible_edge_bridges:
            poly = QPolygonF([self.to_screen(q.x,q.y) for q in tab.outline])
            if poly.containsPoint(position, Qt.FillRule.OddEvenFill):
                return tab.key
        x,y = self.to_board(position)
        candidates = []
        for axis,n,s,g,count,segments,low,high,i in (
                ("X",x,y,p.gap_x,p.cols,p.rows,p.rail_left,p.rail_right,0),
                ("Y",y,x,p.gap_y,p.rows,p.cols,p.rail_bottom,p.rail_top,1)):
            seam = round((n-plan.array[i]+g/2)/plan.pitch[i])
            m = plan.array[i]+seam*plan.pitch[i]-g/2
            along = s-plan.array[1-i]
            idx = int(along//plan.pitch[1-i])
            if (1-int(low)<=seam<count+int(high) and 0<=idx<segments
                    and along-idx*plan.pitch[1-i]<=plan.pitch[1-i]-(p.gap_y if not i else p.gap_x)
                    and abs(n-m)<=6):
                candidates.append((abs(n-m),(axis,seam,idx)))
        if not candidates or (len(candidates)>1 and abs(candidates[0][0]-candidates[1][0])<1.e-6):
            return None
        return min(candidates)[1]

    def _bridge_at(self, position):
        if not self.plan:
            return None
        bx,by = self.to_board(position)
        # Match a bridge in its own seam, not a nearby arbitrary board.
        candidates = []
        for lane in self.plan.bridge_lanes:
            cross, along = (bx,by) if lane.axis=="X" else (by,bx)
            if lane.start <= cross <= lane.start+lane.gap:
                local = along-lane.origin
                for idx,center in enumerate(lane.centers):
                    if abs(local-center) <= lane.width/2:
                        candidates.append((abs(local-center),lane,idx))
        return min(candidates,key=lambda c:c[0])[1:] if candidates else None

    def _bridge_lane_at(self, position):
        if not self.plan:
            return None
        bx,by = self.to_board(position)
        for lane in self.plan.bridge_lanes:
            cross, along = (bx,by) if lane.axis=="X" else (by,bx)
            local = along-lane.origin
            if lane.start <= cross <= lane.start+lane.gap and any(
                    a<=local<=b for a,b in lane.windows):
                return lane,local
        return None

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
        u,v=self._view_xy(bx,by)
        self._offset = QPointF(anchor.x()-u*self._scale,anchor.y()-v*self._scale)
        self._view_moved = True
        self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if self._feature_mode:
            if event.button()==Qt.MouseButton.LeftButton:
                self._feature_drag=self._feature_at(event.position())
                if self._feature_drag:
                    self._feature_cursor=event.position()
                    self.update()
                else:
                    self.bridge_message.emit("请放大后拖动金色 Mark 或黑色定位孔。")
                return
            if event.button()==Qt.MouseButton.RightButton:
                self._drag_start=event.position()
                self._drag_offset=QPointF(self._offset)
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                return
        if self._edge_mode and event.button()==Qt.MouseButton.LeftButton:
            self._edge_drag = self._edge_key(event.position())
            if self._edge_drag is None:
                self.bridge_message.emit("请放大后单击两侧真实板边之间的间隙。")
            else:
                self._edge_cursor = event.position()
                self.update()
            return
        if self._edge_mode and event.button()==Qt.MouseButton.RightButton:
            self._drag_start = event.position()
            self._drag_offset = QPointF(self._offset)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        if self._bridge_edit_mode:
            hit = self._bridge_at(event.position())
            if event.button() == Qt.MouseButton.RightButton and hit:
                lane,idx = hit
                if len(lane.centers) == 1:
                    self.bridge_message.emit("相邻板之间至少保留一组连接桥。")
                else:
                    self.bridge_edited.emit(lane.key, lane.centers[:idx]+lane.centers[idx+1:])
                return
            if event.button() == Qt.MouseButton.LeftButton and hit:
                self._bridge_drag = hit
                self._bridge_drag_center = hit[0].centers[hit[1]]
                self.setCursor(Qt.CursorShape.SizeVerCursor if (hit[0].axis=="X") != self._rotated else Qt.CursorShape.SizeHorCursor)
                return
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start = event.position()
            self._drag_offset = QPointF(self._offset)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._feature_drag:
            self._feature_cursor=event.position()
            self.update()
            return
        if self._edge_drag:
            self._edge_cursor = event.position()
            self.update()
            return
        if self._bridge_drag:
            lane,_ = self._bridge_drag
            x,y = self.to_board(event.position())
            self._bridge_drag_center = (y if lane.axis=="X" else x)-lane.origin
            self.update()
            return
        if self._drag_start is None:
            return
        d = event.position() - self._drag_start
        self._offset = QPointF(self._drag_offset.x() + d.x(), self._drag_offset.y() + d.y())
        self._view_moved = True
        self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._feature_mode:
            self._drag_start=None
            self.setCursor(Qt.CursorShape.CrossCursor)
            feature=self._feature_drag
            self._feature_drag=self._feature_cursor=None
            self.update()
            if feature and event.button()==Qt.MouseButton.LeftButton:
                kind,i,old=feature
                x,y=self.to_board(event.position())
                if (self.to_screen(old.x,old.y)-event.position()).manhattanLength()>2:
                    self.feature_edited.emit(kind,i,round(x,3),round(y,3))
            return
        if self._edge_mode:
            self._drag_start = None
            self.setCursor(Qt.CursorShape.CrossCursor)
            key = self._edge_drag
            self._edge_drag = self._edge_cursor = None
            self.update()
            if key and self.plan and event.button()==Qt.MouseButton.LeftButton:
                x,y = self.to_board(event.position())
                i = 1 if key[0]=="X" else 0
                local = (x,y)[i]-self.plan.array[i]-key[2]*self.plan.pitch[i]
                self.edge_edited.emit(key,round(local,3),(y,x)[i])
            return
        if event.button()==Qt.MouseButton.LeftButton and self._bridge_drag:
            lane,idx = self._bridge_drag
            self._bridge_drag = None
            self._bridge_drag_center = None
            self.update()
            self.setCursor(Qt.CursorShape.ArrowCursor)
            x,y = self.to_board(event.position())
            desired = round((y if lane.axis=="X" else x)-lane.origin,3)
            if abs(desired-lane.centers[idx])*self._scale > 2:
                values = list(lane.centers)
                values[idx] = desired
                self.bridge_edited.emit(lane.key, tuple(sorted(values)))
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start = None
            self.setCursor(Qt.CursorShape.ArrowCursor)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if self._edge_mode or self._feature_mode:
            return
        if self._bridge_edit_mode and event.button()==Qt.MouseButton.LeftButton:
            self._drag_start = None
            self._bridge_drag = None
            self._bridge_drag_center = None
            if hit := self._bridge_lane_at(event.position()):
                lane,local = hit
                if not self._bridge_at(event.position()):
                    self.bridge_edited.emit(lane.key, tuple(sorted((*lane.centers,round(local,3)))))
            else:
                self.bridge_message.emit("请在两块板之间的可放置直边区间内双击。")
            return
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
            return QRectF(self.to_screen(l,t), self.to_screen(r,b)).normalized()

        def text_at(p, text, width=120, height=20):
            painter.drawText(QRectF(p.x()-width/2, p.y()-height/2, width, height),
                             Qt.AlignmentFlag.AlignCenter, text)

        s = self._scale
        ul, ub, ur, ut = plan.unit
        cx, cy = (ul+ur)/2, (ub+ut)/2
        aw, ah = ((ut-ub)*s, (ur-ul)*s) if self._rotated else ((ur-ul)*s, (ut-ub)*s)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(CELL)
        # Draw the real board contours when available, including internal windows,
        # transformed about exactly the same centre as the CAM builder.
        use_contours = not self._shape.isEmpty() and (
            self._edge_mode or self._shape.elementCount()*len(plan.cells) < 1_500_000 or min(aw,ah)>80)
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
                if self._rotated:
                    painter.rotate(90)
                painter.scale(sx*s,-sy*s)
                painter.translate(-cx,-cy)
                painter.drawPath(self._shape)
                painter.restore()
            else:
                painter.drawRect(target)
            visible.append((n,target,sx,sy,alt))
        if plan.route_proof:
            # Actual residual laminate including internal pockets and fillets.
            shape = QPainterPath()
            for ring in plan.route_proof.contours:
                shape.addPolygon(QPolygonF([self.to_screen(q.x,q.y) for q in ring]))
                shape.closeSubpath()
            painter.drawPath(shape)
        painter.setBrush(QColor("#52bfa6"))
        for tab in plan.tabs:
            if isinstance(tab,tuple):
                painter.drawRect(rect(tab))
            else:
                painter.drawPolygon(QPolygonF([self.to_screen(q.x,q.y) for q in tab.outline]))
        if self._feature_mode:
            painter.setPen(QPen(QColor("#80DFFF"),1.2,Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for points,diam in ((plan.tooling,plan.tooling_diameter),
                                (plan.fiducials,plan.fiducial_mask_diameter)):
                for pt in points:
                    painter.drawEllipse(self.to_screen(pt.x,pt.y),max(6,diam*s/2+3),max(6,diam*s/2+3))
            if self._feature_drag and self._feature_cursor is not None:
                kind,i,old=self._feature_drag
                diam=plan.tooling_diameter if kind=="tooling" else plan.fiducial_mask_diameter
                painter.drawEllipse(self._feature_cursor,max(3,diam*s/2),max(3,diam*s/2))
        if plan.preview_bridge_holes:
            painter.setBrush(QColor("#AF7026"))
            painter.setPen(QPen(QColor("#FFD170"),1,Qt.PenStyle.DashLine))
            for lane in plan.bridge_lanes:
                for center in lane.centers:
                    painter.drawRect(rect(lane.box(center)))
            painter.setPen(Qt.PenStyle.NoPen)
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

        if plan.route_proof:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(QPen(QColor("#FFAB4D"), .9))
            for a,b,_ in plan.cuts:
                painter.drawLine(self.to_screen(a.x,a.y), self.to_screen(b.x,b.y))
        painter.setPen(QPen(QColor("#E5F5EB"),0))
        for n, target, sx, sy, alt in visible:
            if aw < 28 or ah < 22:
                continue
            # The triangular pin-1 marker distinguishes rotation from true mirroring.
            # Draw orientation marker in the source board's transformed top-left.
            dx,dy = (sy,sx) if self._rotated else (sx,sy)
            if self._rotated:
                # source top-left becomes top-right in the clockwise view
                dx=-dx
            x = target.left()+5 if dx>0 else target.right()-5
            y = target.top()+5 if dy>0 else target.bottom()-5
            painter.setBrush(INK)
            painter.drawPolygon(QPolygonF([QPointF(x,y), QPointF(x+dx*6,y), QPointF(x,y+dy*6)]))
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
        if plan.preview_bridge_holes:
            painter.setBrush(QColor("#1C1914"))
            painter.setPen(QPen(QColor("#FFD170"),0.8))
            radius = max(plan.bite_diameter*s/2,MIN_DOT_PX/2)
            for pt in plan.preview_bridge_holes:
                painter.drawEllipse(self.to_screen(pt.x,pt.y),radius,radius)
        if plan.pending_edge_bridges:
            painter.setPen(QPen(QColor("#FFD170"),1.2,Qt.PenStyle.DashLine))
            painter.setBrush(QColor("#AF7026"))
            for t in plan.pending_edge_bridges:
                painter.drawPolygon(QPolygonF([self.to_screen(q.x,q.y) for q in t.outline]))
        if self._edge_mode:
            guide = QPen(QColor("#A8F1FA"),1.4,Qt.PenStyle.DotLine)
            guide.setCosmetic(True)
            painter.setPen(guide)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for _,target,sx,sy,_ in visible:
                painter.save()
                painter.translate(target.center())
                if self._rotated:
                    painter.rotate(90)
                painter.scale(sx*s,-sy*s)
                painter.translate(-cx,-cy)
                painter.drawPath(self._edge_guide)
                painter.restore()
            painter.setPen(QPen(QColor("#FFF2AB"),1.3))
            painter.setBrush(QColor("#11667C"))
            for t in plan.visible_edge_bridges:
                a,b = [self.to_screen(q.x,q.y) for q in t.contacts]
                painter.drawLine(a,b)
                for pt in (a,b):
                    painter.drawEllipse(pt,4,4)
            if self._edge_drag and self._edge_cursor is not None:
                painter.setPen(QPen(QColor("#F5BC65"),1,Qt.PenStyle.DashLine))
                x,y = self._edge_cursor.x(),self._edge_cursor.y()
                if (self._edge_drag[0]=="X") != self._rotated:
                    painter.drawLine(QPointF(0,y),QPointF(self.width(),y))
                else:
                    painter.drawLine(QPointF(x,0),QPointF(x,self.height()))
        if self._bridge_edit_mode:
            # Draw permissible centre ranges in the middle of each gap.
            painter.setPen(QPen(QColor("#75C7FA"),1.2,Qt.PenStyle.DotLine))
            for lane in plan.bridge_lanes:
                center = lane.start+lane.gap/2
                for a,b in lane.windows:
                    a,b = lane.origin+a,lane.origin+b
                    p0,p1 = ((center,a),(center,b)) if lane.axis=="X" else ((a,center),(b,center))
                    painter.drawLine(self.to_screen(*p0),self.to_screen(*p1))
        if self._bridge_drag and self._bridge_drag_center is not None:
            lane,idx = self._bridge_drag
            local = self._bridge_drag_center
            inside = any(a<=local<=b for a,b in lane.windows)
            painter.setPen(QPen(QColor("#73D5F0" if inside else "#FF7272"),2,Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect(lane.box(local)))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        l,b,r,t = plan.panel
        box = rect(plan.panel)
        painter.setPen(QPen(INK,0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if plan.profile.rectangular or plan.array_reference_only:
            painter.drawRect(box)
        y = box.top()-12
        x = box.left()-12
        painter.drawLine(QPointF(box.left(),y),QPointF(box.right(),y))
        painter.drawLine(QPointF(x,box.top()),QPointF(x,box.bottom()))
        for pos in (box.left(),box.right()):
            painter.drawLine(QPointF(pos,y-4),QPointF(pos,y+4))
        for pos in (box.top(),box.bottom()):
            painter.drawLine(QPointF(x-4,pos),QPointF(x+4,pos))
        text_at(QPointF(box.center().x(),y-14), f"{'Y' if self._rotated else 'X'} {(t-b if self._rotated else r-l):.3f} mm", 150)
        painter.save()
        painter.translate(x-14,box.center().y()); painter.rotate(-90)
        text_at(QPointF(0,0), f"{'X' if self._rotated else 'Y'} {(r-l if self._rotated else t-b):.3f} mm",150)
        painter.restore()
        painter.setPen(QColor("#CBD8E4"))
        if self._rotated:
            painter.drawText(QRectF(12,6,self.width()-24,20),Qt.AlignmentFlag.AlignLeft,"视图旋转 90° · 原始坐标不变")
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
                         ("青虚线为原框曲斜段 · 单击间隙选桥 · 拖动改位 · 右键平移 · 滚轮放大 · Ctrl+Z 撤销" if self._edge_mode
                          else "橙色虚线：异形板连接桥候选 · 非加工刀路" if plan.preview_bridge_holes
                          else "橙线 刀心    青色 连接桥    黑孔 钻孔    金点 Mark" if plan.route_proof
                          else "白虚线 V 割    青色连接桥    黑孔钻孔    金点 Mark"))
