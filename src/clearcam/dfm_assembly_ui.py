"""Explicit selection, preview and local comparison of assembly drawing evidence."""
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPushButton, QScrollArea, QTabWidget, QVBoxLayout,
)

from .dfm_ai import AiReviewDialog, response_text
from .dfm_assembly import (
    AssemblyEvidence, GUIDANCE, MARKS, MAX_REFS, SIDE, parse_observations, read_photo, select_refs,
)

ASSEMBLY_TITLE = "BOM＋装配图 AI 辅助评审"


class AssemblySelection(QDialog):
    def __init__(self, parent, index):
        super().__init__(parent)
        self.index = index
        self.photo = self.evidence = None
        self.setWindowTitle(ASSEMBLY_TITLE)
        self.resize(590, 270)
        layout = QVBoxLayout(self)
        warning = QLabel(
            "请先在本地裁出待核对的区域，去掉标题栏、料号和无关信息。图内可见文字也会随图片发送。"
            f"每次选择 1–{MAX_REFS} 个当前 BOM 位号。选图和预览均不会发送。"
        )
        warning.setWordWrap(True)
        layout.addWidget(warning)
        self.image_info = QLabel("未选装配图")
        bar = QHBoxLayout()
        self.choose = QPushButton("选择局部 PNG / JPEG")
        self.choose.clicked.connect(self.choose_photo)
        bar.addWidget(self.choose)
        bar.addWidget(self.image_info, 1)
        layout.addLayout(bar)
        self.refs = QLineEdit()
        self.refs.setPlaceholderText("例如 D12, U3，请逐个填写位号")
        self.side = QComboBox()
        self.side.addItem("请选择图面", "")
        for key, value in SIDE.items():
            self.side.addItem(value, key)
        self.marker = QComboBox()
        self.marker.addItem("不比较方向（只摘录标记）", "")
        for key, value in MARKS.items():
            self.marker.addItem(value, key)
        self.marker.setEnabled(False)
        self.refs.textChanged.connect(self.reset_marker)
        self.side.currentIndexChanged.connect(self.reset_marker)
        form = QFormLayout()
        form.addRow("装配图面", self.side)
        form.addRow("待核对 BOM 位号", self.refs)
        form.addRow("已人工核实的期望标记方向（选填）", self.marker)
        layout.addLayout(form)
        layout.addWidget(QLabel("方向只用于本地单个位号比对。请按图片中的上下左右选择，背面也不翻转。"))
        row = QHBoxLayout()
        self.go = QPushButton("预览待发送内容")
        self.go.clicked.connect(self.preview)
        close = QPushButton("取消")
        close.clicked.connect(self.reject)
        for button in (self.choose, self.go, close):
            button.setAutoDefault(False)
            button.setDefault(False)
        row.addWidget(self.go)
        row.addWidget(close)
        layout.addLayout(row)

    def reset_marker(self):
        # A verified direction belongs to one ref, one side and one image.
        self.marker.setCurrentIndex(0)
        try:
            single = len(select_refs(self.refs.text(), self.index)) == 1
        except ValueError:
            single = False
        self.marker.setEnabled(single)

    def choose_photo(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择已裁好的装配图", "", "图片 (*.png *.jpg *.jpeg)")
        if not path:
            return
        if self.photo is not None:
            self.reset_marker()
        self.photo = None
        self.image_info.setText("未选装配图")
        try:
            self.photo = read_photo(path)
            self.image_info.setText(f"已载入 {self.photo.width} × {self.photo.height}，已去除元数据")
        except (ValueError, OSError) as exc:
            detail = str(exc) if isinstance(exc, ValueError) else "无法读取所选图片。"
            QMessageBox.warning(self, "图片载入失败", detail)

    def preview(self):
        try:
            refs = select_refs(self.refs.text(), self.index)
            if self.photo is None or not self.side.currentData():
                raise ValueError("请选择局部装配图，并指定正面或背面。")
            self.evidence = AssemblyEvidence(self.photo, self.side.currentData(), refs, self.marker.currentData())
        except ValueError as exc:
            QMessageBox.warning(self, "资料待补充", str(exc))
            return
        self.accept()


def _draw_boxes(pix, findings):
    """Paint only on a display copy, in the orientation of the submitted pixels."""
    w, h = pix.width(), pix.height()
    with QPainter(pix) as painter:
        metrics = painter.fontMetrics()
        for ref, status, _, box in findings:
            if box is None:
                continue
            x0, y0, x1, y1 = box
            x, y = x0 * w // 1000, y0 * h // 1000
            right, bottom = min(w - 1, x1 * w // 1000), min(h - 1, y1 * h // 1000)
            rect = QRect(x, y, max(1, right - x + 1), max(1, bottom - y + 1))
            color = QColor("#b42318" if status == "疑似不一致" else "#155b90")
            painter.setPen(QPen(Qt.GlobalColor.white, 4))
            painter.drawRect(rect)
            painter.setPen(QPen(color, 2))
            painter.drawRect(rect)
            tw, th = metrics.horizontalAdvance(ref) + 8, metrics.height() + 4
            label_y = y - th if y >= th else min(bottom + 1, h - th)
            label = QRect(max(0, min(x, w - tw)), max(0, label_y), tw, th)
            painter.fillRect(label, color)
            painter.setPen(Qt.GlobalColor.white)
            painter.drawText(label, Qt.AlignmentFlag.AlignCenter, ref)


class EvidenceView(QScrollArea):
    def __init__(self, photo):
        super().__init__()
        self.original = QPixmap()
        if not self.original.loadFromData(photo.data, "PNG"):
            raise ValueError("无法显示处理后的装配图。")
        self.label = QLabel()
        self.setWidget(self.label)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.findings = ()
        self.actual_size = False
        self.marked = False
        self.redraw()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.redraw()

    def redraw(self):
        pix = QPixmap(self.original)
        if not self.actual_size:
            pix = pix.scaled(self.maximumViewportSize(), Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
        if self.marked:
            _draw_boxes(pix, self.findings)
        self.label.setFixedSize(pix.size())
        self.label.setPixmap(pix)


class AssemblyReviewDialog(AiReviewDialog):
    failure_text = "请求失败或证据格式无效，未采用任何判断。请核对模型是否支持该协议的图片输入及指定 JSON 格式。"
    waiting_text = "正在等待图面证据。关闭可停止等待，已发送的内容无法撤回。"

    def __init__(self, parent, evidence, profile_loader):
        super().__init__(parent, "确认发送图片和所选位号")
        self.evidence = evidence
        self.setWindowTitle(ASSEMBLY_TITLE)
        self.resize(1040, 670)
        layout = QVBoxLayout(self)
        layout.addWidget(self.target)
        warning = QLabel("请核对接收地址、图片中所有可见内容和请求文本。仅发送所示图片、位号、图面和固定指令。"
                         "BOM 状态、行号和期望方向留在本地。服务需支持图片输入。")
        warning.setWordWrap(True)
        layout.addWidget(warning)
        panes = QHBoxLayout()
        left = QVBoxLayout()
        photo = evidence.photo
        self.image = EvidenceView(photo)
        toolbar = QHBoxLayout()
        toolbar.addWidget(QLabel(f"{SIDE[evidence.side]} · PNG · {photo.width} × {photo.height}"))
        toolbar.addStretch()
        self.zoom = QCheckBox("原始像素")
        self.boxes = QCheckBox("显示近似框")
        self.boxes.hide()
        for box in (self.zoom, self.boxes):
            toolbar.addWidget(box)
            box.toggled.connect(self.refresh_image)
        left.addLayout(toolbar)
        left.addWidget(self.image)
        panes.addLayout(left, 3)
        self.preview.setPlainText(f"【固定指令】\n{GUIDANCE}\n\n【位号与图面】\n{evidence.summary()}")
        self.tabs = QTabWidget()
        self.tabs.addTab(self.preview, "请求文本")
        self.tabs.addTab(self.output, "本地核对")
        self.tabs.setTabEnabled(1, False)
        panes.addWidget(self.tabs, 2)
        layout.addLayout(panes, 1)
        self.status.setText("确认后只发送一次。模型只摘录图面证据，需人工核对，不写入 DFM 结果表。")
        layout.addWidget(self.status)
        layout.addLayout(self.controls)
        self.prepare(profile_loader, evidence.blocks, GUIDANCE)
        self.preview.setFocus()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Enter, Qt.Key.Key_Return):
            event.accept()
            return
        super().keyPressEvent(event)

    def refresh_image(self):
        self.image.actual_size = self.zoom.isChecked()
        self.image.marked = self.boxes.isChecked()
        self.image.redraw()

    def display_response(self, raw):
        text = response_text(raw, self.profile.protocol, structured=True)
        findings = parse_observations(text, self.evidence)
        self.output.setPlainText("\n\n".join(f"{f.ref}  ·  {f.status}\n{f.detail}" for f in findings))
        self.image.findings = findings
        if any(f.box is not None for f in findings):
            self.boxes.show()
            self.boxes.setChecked(True)
        self.tabs.setTabEnabled(1, True)
        self.tabs.setCurrentIndex(1)
        self.status.setText("框选仅供近似定位。请逐项人工复核，缺少图面证据不能判断缺件或不装。结果未写入评审表。")


def show_assembly(parent, index, profile_loader):
    selection = AssemblySelection(parent, index)
    selection.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

    def review():
        if selection.evidence is None:
            return
        try:
            dialog = AssemblyReviewDialog(parent, selection.evidence, profile_loader)
        except ValueError:
            QMessageBox.warning(parent, "图片预览失败", "无法显示处理后的装配图，未发送。")
            return
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.open()

    selection.accepted.connect(review)
    selection.open()
