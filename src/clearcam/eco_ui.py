"""Revision comparison window; loading and geometry matching are off the GUI thread."""
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QThread, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMenu, QSplitter,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from .branding import APP_NAME
from .eco import compare_boards, load_revision
from .model import Bounds
from .overview import raster_overview
from .ui_chrome import CyberButton
from .ui_icons import refresh_action_icons, set_action_icon
from .ui_theme import PORCELAIN, appearance_for

GREEN = "#4befa6"
RED = "#ff727e"
COMMON = "#667b92"
FILTER = ("Gerber / 钻孔 / 压缩包 (*.zip *.rar *.gbr *.ger *.gtl *.gbl *.g1 *.g2 *.g3 "
          "*.g4 *.g5 *.g6 *.g7 *.gts *.gbs *.gto *.gbo *.gtp *.gbp *.gko *.gm1 *.gml "
          "*.drl *.xln *.txt *.art *.pho);;所有文件 (*)")
ROLE = Qt.ItemDataRole.UserRole
MAX_DISPLAY_AREAS = 500


def mask_delta(a, b, color, mode=None):
    """Color opaque coverage in a, optionally excluding the coverage in b."""
    result = a.copy()
    with QPainter(result) as p:
        if b is not None:
            p.setCompositionMode(mode or QPainter.CompositionMode.CompositionMode_DestinationOut)
            p.drawImage(0,0,b)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        p.fillRect(result.rect(), QColor(color))
    return result


class CompareWorker(QThread):
    outcome = Signal(object, object, object, str)

    def __init__(self, paths, boards, manual, parent):
        super().__init__(parent)
        self.paths, self.boards, self.manual = paths, boards, manual

    def run(self):
        try:
            boards = self.boards or tuple(self.current_board if p == ("",) else load_revision(p) for p in self.paths)
            result = compare_boards(*boards, manual=self.manual)
        except Exception as exc:
            self.outcome.emit(None,None,self.manual,str(exc))
        else:
            self.outcome.emit(boards,result,self.manual,"")


class DiffCanvas(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumSize(420,340)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.comparison = self.layer = self.focus_area = self.view = self.cached = self.drag = None
        self.mode = 0
        self.setToolTip("滚轮缩放，按住鼠标拖动，双击恢复整板")

    def show_layer(self, comparison, layer):
        self.comparison,self.layer = comparison,layer
        self.fit()

    def fit(self):
        self.focus_area = None
        self.view = self.comparison.bounds.expand(0.5) if self.comparison else None
        self.invalidate()

    def invalidate(self):
        self.cached = None
        self.update()

    def locate(self, area):
        if area is None:
            self.fit()
            return
        self.focus_area = area.bounds
        margin = max(1., max(area.bounds.width,area.bounds.height)*0.32)
        self.view = area.bounds.expand(margin)
        self.invalidate()

    def _transform(self):
        b = self.view
        scale = min(max(1,self.width()-52)/max(b.width,.001),
                    max(1,self.height()-52)/max(b.height,.001))
        offset = QPointF(self.width()/2-(b.left+b.right)/2*scale,
                         self.height()/2+(b.bottom+b.top)/2*scale)
        return scale, offset

    def _paint_mask(self, layers, scale, offset):
        size = self.size()
        mask = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
        mask.fill(Qt.GlobalColor.transparent)
        with QPainter(mask) as p:
            for layer in layers:
                p.drawImage(0,0,raster_overview(layer,size,scale,offset,False,compare_mode=True))
        return mask

    def _render(self):
        scale, offset = self._transform()
        d = self.comparison.alignment
        old = self._paint_mask(self.layer.old,scale,offset)
        new = self._paint_mask(self.layer.new,scale,offset+QPointF(d.dx*scale,-d.dy*scale))
        image = QImage(self.size(),QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(QColor("#101a28"))
        with QPainter(image) as p:
            paired = len(self.layer.old) == len(self.layer.new) == 1
            if self.mode == 1:
                p.drawImage(0,0,mask_delta(old,None,"#c7d2de"))
            elif self.mode == 2:
                p.drawImage(0,0,mask_delta(new,None,"#c7d2de"))
            elif paired:
                p.drawImage(0,0,mask_delta(old,new,COMMON,QPainter.CompositionMode.CompositionMode_DestinationIn))
                p.drawImage(0,0,mask_delta(old,new,RED))
                p.drawImage(0,0,mask_delta(new,old,GREEN))
            else:
                p.drawImage(0,0,mask_delta(old,None,COMMON))
                p.drawImage(0,0,mask_delta(new,None,"#a8b9d1"))
            if self.focus_area:
                a = self.focus_area
                pen = QPen(QColor("#ffcb74"),1.2,Qt.PenStyle.DashLine)
                p.setPen(pen)
                rect = QRectF(a.left*scale+offset.x(),offset.y()-a.top*scale,
                              a.width*scale,a.height*scale).adjusted(-6,-6,6,6)
                p.drawRect(rect)
        return image

    def paintEvent(self,event):
        with QPainter(self) as p:
            if not self.view or not self.layer:
                p.fillRect(self.rect(),QColor("#101a28"))
                p.setPen(QColor("#b7c4d7"))
                p.drawText(self.rect(),Qt.AlignmentFlag.AlignCenter,"选择两个版本，然后开始对比")
                return
            if self.cached is None:
                self.cached = self._render()
            p.drawImage(0,0,self.cached)

    def resizeEvent(self,event):
        self.invalidate()
        super().resizeEvent(event)

    def wheelEvent(self,event):
        if not self.view:
            return
        scale, offset = self._transform()
        pos = event.position()
        x,y = (pos.x()-offset.x())/scale,(offset.y()-pos.y())/scale
        r = 1.25 ** (-event.angleDelta().y()/120)
        b = self.view
        if .05 < max(b.width,b.height)*r < 100_000:
            self.view = Bounds(x+(b.left-x)*r,y+(b.bottom-y)*r,
                               x+(b.right-x)*r,y+(b.top-y)*r)
            self.invalidate()
        event.accept()

    def mousePressEvent(self,event):
        if self.view and event.button() == Qt.MouseButton.LeftButton:
            self.drag = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self,event):
        if self.drag is None or not self.view:
            return
        scale,_ = self._transform()
        d = event.position()-self.drag
        self.drag = event.position()
        x,y = -d.x()/scale,d.y()/scale
        b = self.view
        self.view = Bounds(b.left+x,b.bottom+y,b.right+x,b.top+y)
        self.invalidate()

    def mouseReleaseEvent(self,event):
        self.drag = None
        self.unsetCursor()

    def mouseDoubleClickEvent(self,event):
        self.drag = None
        self.fit()


class RevisionInput(QLineEdit):
    dropped = Signal(list)

    def dragEnterEvent(self,event):
        if event.mimeData().hasUrls() and all(u.isLocalFile() for u in event.mimeData().urls()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self,event):
        self.dragEnterEvent(event)

    def dropEvent(self,event):
        urls = event.mimeData().urls()
        if urls and all(u.isLocalFile() for u in urls):
            self.dropped.emit([u.toLocalFile() for u in urls])
            event.acceptProposedAction()
        else:
            event.ignore()


class RevisionDialog(QDialog):
    def __init__(self, parent=None, selected_board=None):
        super().__init__(parent)
        self.setWindowTitle(f"{APP_NAME} · Gerber 改版差异对比")
        self.resize(1190,780)
        self.jobs = [(),()]
        self.selected_board = selected_board
        self.boards = self.result = self.worker = None
        layout = QVBoxLayout(self)
        form = QGridLayout()
        self.edits = []
        self.choose = []
        for i,name in enumerate(("旧版（基准）","新版")):
            form.addWidget(QLabel(name),i,0)
            path = RevisionInput()
            path.setReadOnly(True)
            path.setAcceptDrops(True)
            path.dropped.connect(lambda paths,i=i: self.set_paths(i,paths))
            path.setPlaceholderText("拖入或选择 Gerber / ZIP / RAR / 工程文件夹")
            self.edits.append(path)
            form.addWidget(path,i,1)
            button = CyberButton("选择…")
            set_action_icon(button, "open")
            self.choose.append(button)
            menu = QMenu(button)
            menu.addAction("文件 / 压缩包…",lambda i=i:self.pick(i,False))
            menu.addAction("工程文件夹…",lambda i=i:self.pick(i,True))
            if i == 0 and selected_board and selected_board.layers and not selected_board.preview_only_reason:
                menu.addAction("用当前已打开的工程",self.use_current)
            button.setMenu(menu)
            form.addWidget(button,i,2)
        self.run_button = CyberButton("开始对比")
        self.run_button.setProperty("primary",True)
        set_action_icon(self.run_button, "compare")
        self.run_button.clicked.connect(self.run_new)
        form.addWidget(self.run_button,0,3,2,1)
        layout.addLayout(form)
        alignment = QHBoxLayout()
        self.alignment = QLabel("自动平移：板框优先，钻孔辅助；不自动旋转或镜像。")
        self.alignment.setWordWrap(True)
        alignment.addWidget(self.alignment,1)
        self.x,self.y = QDoubleSpinBox(),QDoubleSpinBox()
        for label,spin in (("ΔX",self.x),("ΔY",self.y)):
            spin.setRange(-100000.,100000.)
            spin.setDecimals(4)
            spin.setSuffix(" mm")
            alignment.addWidget(QLabel(label))
            alignment.addWidget(spin)
        self.apply = CyberButton("应用平移")
        self.auto = CyberButton("自动对齐")
        self.apply.clicked.connect(lambda:self.realign((self.x.value(),self.y.value())))
        self.auto.clicked.connect(lambda:self.realign(None))
        alignment.addWidget(self.apply)
        alignment.addWidget(self.auto)
        layout.addLayout(alignment)

        split = QSplitter()
        left = QWidget()
        lbox = QVBoxLayout(left)
        lbox.setContentsMargins(0,0,4,0)
        self.layers = QTreeWidget()
        self.layers.setRootIsDecorated(False)
        self.layers.setHeaderLabels(["图层","新增","删除"])
        self.layers.setColumnWidth(0,174)
        self.layers.setColumnWidth(1,54)
        self.layers.setColumnWidth(2,54)
        self.layers.currentItemChanged.connect(self.select_layer)
        self.layers.setMinimumWidth(315)
        lbox.addWidget(self.layers,2)
        self.layer_note = QLabel()
        self.layer_note.setWordWrap(True)
        lbox.addWidget(self.layer_note)
        lbox.addWidget(QLabel("差异位置（分区，点击定位）"))
        self.areas = QListWidget()
        self.areas.currentItemChanged.connect(self.select_area)
        lbox.addWidget(self.areas,2)
        split.addWidget(left)
        right = QWidget()
        rbox = QVBoxLayout(right)
        rbox.setContentsMargins(4,0,0,0)
        bar = QHBoxLayout()
        self.mode = QComboBox()
        self.mode.addItems(["差异叠加", "仅旧版", "仅新版"])
        self.mode.currentIndexChanged.connect(self.change_mode)
        bar.addWidget(self.mode)
        self.legend = []
        for color, caption in ((GREEN, "新增"), (RED, "删除"), (COMMON, "重合")):
            label = QLabel()
            label.setTextFormat(Qt.TextFormat.RichText)
            self.legend.append((label, color, caption))
            bar.addWidget(label)
        bar.addStretch()
        fit = CyberButton("整板")
        set_action_icon(fit, "fit")
        fit.clicked.connect(lambda:self.canvas.fit())
        bar.addWidget(fit)
        rbox.addLayout(bar)
        self.canvas = DiffCanvas()
        rbox.addWidget(self.canvas,1)
        split.addWidget(right)
        split.setSizes([345,795])
        split.setStretchFactor(1,1)
        layout.addWidget(split,1)
        self.status = QLabel("列表按解析后的几何图元计数；叠加颜色按屏幕覆盖显示，放大可看细节。仅用于核对，不代替生产复核。")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        self._buttons()
        self._refresh_appearance()
        if hasattr(parent, "appearance_changed"):
            parent.appearance_changed.connect(self._refresh_appearance)

    def _refresh_appearance(self, _appearance=None):
        light = appearance_for(self) == PORCELAIN
        for label, color, caption in self.legend:
            text_ink = ({GREEN: "#126843", RED: "#A22C43", COMMON: "#445C7E"}[color]
                        if light else color)
            # The bullet is the actual overlay swatch; only the caption darkens.
            label.setText(f'<span style="color:{color}">●</span> '
                          f'<span style="color:{text_ink}">{caption}</span>')
        if self.result:
            for index, row in enumerate(self.result.rows):
                item = self.layers.topLevelItem(index)
                if item is not None:
                    self._set_diff_count_ink(item, row)
        refresh_action_icons(self)

    def _set_diff_count_ink(self, item, row):
        light = appearance_for(self) == PORCELAIN
        absent = "#546783" if light else "#8091a6"
        item.setForeground(1, QColor(("#126843" if light else GREEN) if row.added else absent))
        item.setForeground(2, QColor(("#A22C43" if light else RED) if row.removed else absent))

    def use_current(self):
        self.jobs[0] = ("",)
        self.edits[0].setText("当前工程：" + self.selected_board.name)
        self.edits[0].setToolTip("")
        self.reset_result()

    def pick(self,i,folder):
        starter = self.jobs[i][0] if self.jobs[i] else ""
        if starter and not Path(starter).is_dir():
            starter = str(Path(starter).parent)
        if folder:
            f = QFileDialog.getExistingDirectory(self,"选择版本文件夹",starter)
            paths = [f] if f else []
        else:
            paths,_ = QFileDialog.getOpenFileNames(self,"选择此版本的文件",starter,FILTER)
        self.set_paths(i,paths)

    def set_paths(self,i,paths):
        if paths and self.worker is None:
            self.jobs[i] = tuple(paths)
            self.edits[i].setText(paths[0] if len(paths)==1 else f"{len(paths)} 个文件 · {Path(paths[0]).parent}")
            self.edits[i].setToolTip("\n".join(paths))
            self.reset_result()

    def reset_result(self):
        self.boards = self.result = None
        self.layers.clear()
        self.areas.clear()
        self.layer_note.clear()
        self.canvas.show_layer(None,None)
        self.alignment.setText("自动平移：板框优先，钻孔辅助；不自动旋转或镜像。")
        self.status.setText("选好两个版本后，点「开始对比」。")
        self._buttons()

    def _buttons(self):
        busy = self.worker is not None
        self.run_button.setEnabled(not busy and all(self.jobs))
        self.apply.setEnabled(not busy and self.boards is not None)
        self.auto.setEnabled(self.apply.isEnabled())
        for b in self.choose:
            b.setEnabled(not busy)

    def run_new(self):
        if all(self.jobs) and not self.worker:
            self.start_worker(None,None)

    def realign(self,manual):
        if self.boards is not None and not self.worker:
            self.start_worker(self.boards,manual)

    def start_worker(self,boards,manual):
        worker = CompareWorker(tuple(self.jobs),boards,manual,self)
        worker.current_board = self.selected_board
        worker.outcome.connect(self.done_work)
        worker.finished.connect(self.worker_done)
        self.worker = worker
        self._buttons()
        self.status.setText("正在读取图层、核对坐标和计算几何差异…")
        worker.start()

    def worker_done(self):
        if self.worker:
            self.worker.deleteLater()
        self.worker = None
        self._buttons()

    def done_work(self,boards,result,manual,error):
        if error:
            self.status.setText("对比失败：" + error)
            return
        self.boards,self.result = boards,result
        a = result.alignment
        self.x.setValue(a.dx)
        self.y.setValue(a.dy)
        self.alignment.setText(f"{a.label}（ΔX {a.dx:+.4f}，ΔY {a.dy:+.4f} mm）")
        self.layers.clear()
        first = fallback = None
        for i,row in enumerate(result.rows):
            item = QTreeWidgetItem([row.label + ("  ⚠" if row.incomplete else ""),
                                    str(row.added) if row.areas else ("—" if row.incomplete else "0"),
                                    str(row.removed) if row.areas else ("—" if row.incomplete else "0")])
            item.setData(0,ROLE,i)
            item.setToolTip(0,"\n".join([row.note] + ["旧："+l.name for l in row.old]+["新："+l.name for l in row.new]).strip())
            self._set_diff_count_ink(item, row)
            self.layers.addTopLevelItem(item)
            if fallback is None and len(row.old)==len(row.new)==1:
                fallback = item
            if first is None and row.areas:
                first = item
        self.layers.setCurrentItem(first or fallback or self.layers.topLevelItem(0))
        diff = sum(bool(r.areas) for r in result.rows)
        uncertain = sum(r.incomplete for r in result.rows)
        limited = uncertain or not a.confirmed or result.warnings
        summary = f"{len(result.rows)} 个图层项 · {diff} 个有候选差异 · {uncertain} 个有核对限制。"
        if not diff:
            summary += " 未发现候选变化，不代表两版制造数据等价。" if limited else " 未发现可比较的图元变化。"
        if result.warnings:
            summary += f" 导入提示 {len(result.warnings)} 项（悬停查看）。"
        self.status.setToolTip("\n".join(result.warnings[:25]))
        self.status.setText(summary + " 颜色按当前缩放显示；图元拆分方式不同也可能产生候选。")

    def select_layer(self,item,_previous):
        self.areas.clear()
        if not item or not self.result:
            self.layer_note.clear()
            return
        row = self.result.rows[item.data(0,ROLE)]
        self.canvas.show_layer(self.result,row)
        note = row.note or ("未发现图元变化" if not row.areas else f"{len(row.areas)} 处候选分区")
        if len(row.areas)>MAX_DISPLAY_AREAS:
            note += f"（显示变化最多的 {MAX_DISPLAY_AREAS} 处）"
        self.layer_note.setText(note)
        for i,area in enumerate(row.areas[:MAX_DISPLAY_AREAS]):
            b = area.bounds
            text = f"+{area.added}  −{area.removed}   X {(b.left+b.right)/2:.3f}   Y {(b.bottom+b.top)/2:.3f}"
            li = QListWidgetItem(text)
            li.setToolTip("坐标单位：毫米（旧版基准）")
            li.setData(ROLE,i)
            self.areas.addItem(li)

    def select_area(self,item,_previous):
        if item and self.canvas.layer:
            self.canvas.locate(self.canvas.layer.areas[item.data(ROLE)])

    def change_mode(self,index):
        self.canvas.mode = index
        self.canvas.invalidate()

    def reject(self):
        if self.worker is None:
            super().reject()

    def closeEvent(self,event):
        if self.worker is not None:
            event.ignore()
        else:
            super().closeEvent(event)
