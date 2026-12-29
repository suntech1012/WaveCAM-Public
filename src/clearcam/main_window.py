"""Main WaveCAM window."""

from __future__ import annotations

import math
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSettings, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QDesktopServices, QKeySequence, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFileDialog, QFormLayout, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QScrollArea, QSizePolicy, QSlider,
    QSplitter, QSpinBox, QStyle, QStyledItemDelegate, QStyleOptionViewItem,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from . import ui_controls_rc  # noqa: F401 - embedded indicators for the dark theme
from .archive import ArchiveError, UNSUPPORTED_ARCHIVE_SUFFIXES, is_archive, load_archive
from .branding import APP_NAME, APP_VERSION
from .canvas import CanvasStatus, GerberCanvas, SILK_KINDS
from .model import Board, Layer
from .pcbdoc import is_pcbdoc, load_pcbdoc
from .panelize import PanelParams, PanelResult, build_panel, export_panel
from .panelview import PanelSchematicCanvas
from .panelplan import (
    DEFAULT_FIDUCIAL_DIAMETER, DEFAULT_FIDUCIAL_MASK_DIAMETER, DEFAULT_RAIL_WIDTH,
    MODES, MAX_BUILD_OBJECTS, measure_profile,
)
from .project import LAYER_COLORS, assign_display_names, is_supported, load_directory, load_files
from .render import sort_layers
from .simulate import FINISH_PRESETS, MASK_PRESETS
from .ui_chrome import ChromeHeader, CyberButton, TraceRule
from .ui_icons import (
    HEADER_GLYPHS, apply_header_icons, make_app_icon,
    make_button_icon, make_eye_icon, make_layer_row_icon, refresh_action_icons, set_action_icon,
)
from .settings_dialog import SettingsDialog, load_bindings
from .ui_theme import (
    APPEARANCE_KEY, APPEARANCE_PROPERTY, APPEARANCES, DEFAULT_APPEARANCE, PORCELAIN,
    ICON_NORMAL, PORCELAIN_ICON, PORCELAIN_TINT, ICE, LIGHT, SPACE, appearance_for, panel_alert, workbench_style,
)

FILE_FILTER = "Gerber / 钻孔文件 (*.gbr *.ger *.gtl *.gbl *.gts *.gbs *.gto *.gbo *.gtp *.gbp *.gko *.gm1 *.drl *.xln *.rout *.zip *.rar *.tgz *.tar.gz *.odb *.odb++ *.PcbDoc);;ODB++Design (*.tgz *.tar.gz *.zip *.odb *.odb++);;Altium PCB (*.PcbDoc *.pcbdoc);;工程压缩包 (*.zip *.rar);;所有文件 (*)"

EYE_CLICK_ZONE = 43  # eye and its swatch; the separate text zone selects


def _settings() -> QSettings:
    return QSettings("ClearCAM", "ClearCAM")


def remembered_folder() -> str:
    """Last folder the user opened, persisted across sessions."""
    return _settings().value("last_folder", "", type=str)


def remember_folder(path: str | Path) -> None:
    _settings().setValue("last_folder", str(path))


# These brighter chips are an identification aid, not the palette used to
# composite or export CAM artwork.
LAYER_LABEL_SWATCHES = {
    "顶层钢网": "#39CBA0",
    "底层钢网": "#FFAE58",
    "顶层阻焊": "#AB78EF",
    "底层阻焊": "#F05EB7",
}
LAYER_ICON_SIZE = QSize(40, 20)


class LayerRowDelegate(QStyledItemDelegate):
    """Draw disabled-looking rows without disabling focus or the eye control."""

    def sizeHint(self, option, index) -> QSize:
        base = super().sizeHint(option, index)
        return QSize(base.width(), 34)

    def paint(self, painter, option, index) -> None:
        layer = index.data(Qt.ItemDataRole.UserRole)
        if layer is None:
            super().paint(painter, option, index)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        hovered = bool(opt.state & QStyle.StateFlag.State_MouseOver)
        light = appearance_for(self.parent()) == PORCELAIN
        visible = layer.visible
        if light:
            ink, dim = LIGHT["ink"], LIGHT["muted"]
            on, off = LIGHT["selected"], LIGHT["disabled_bg"]
            hover, idle_off = LIGHT["hover"], LIGHT["panel"]
            accent, line = LIGHT["primary"], LIGHT["divider"]
        else:
            ink, dim = "#DCE9FC", "#A6ADB9"
            on, off = "#19394C", "#242C39"
            hover, idle_off = "#172B44", "#171B25"
            accent, line = "#64D7F1", "#23314A"
        fill = (on if visible else off) if selected else (
            (hover if hovered else None) if visible else (off if hovered else idle_off))
        rect = QRectF(opt.rect).adjusted(1, 1, -1, -1)
        painter.save()
        try:
            painter.setClipRect(opt.rect)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            if fill:
                painter.setBrush(QColor(fill))
                painter.drawRoundedRect(rect, 4, 4)
            if selected:
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor(accent), 1.3))
                painter.drawRoundedRect(rect, 4, 4)
                painter.setPen(QPen(QColor(accent), 2.4))
                painter.drawLine(QPointF(rect.left() + 1, rect.top() + 7),
                                 QPointF(rect.left() + 1, rect.bottom() - 7))
            else:
                painter.setPen(QColor(line))
                painter.drawLine(QPointF(rect.left() + 6, rect.bottom()),
                                 QPointF(rect.right() - 6, rect.bottom()))
            icon_x = opt.rect.left() + 6
            icon_box = QRect(icon_x, opt.rect.top() + (opt.rect.height() - 20) // 2, 40, 20)
            opt.icon.paint(painter, icon_box, Qt.AlignmentFlag.AlignCenter)
            label_box = opt.rect.adjusted(51, 0, -8, 0)
            painter.setFont(opt.font)
            painter.setPen(QColor(ink if visible else dim))
            label = opt.fontMetrics.elidedText(opt.text, Qt.TextElideMode.ElideRight, label_box.width())
            painter.drawText(label_box, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, label)
        finally:
            painter.restore()


class InspectorValue(QLabel):
    """A persistent single-line readout with a full tooltip when space is tight."""

    def __init__(self, caption: str, minimum: int, parent=None) -> None:
        super().__init__(parent)
        self._caption = caption
        self._full = ""
        self.setAccessibleName(caption)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setObjectName("inspectionValue")
        self.setMinimumWidth(minimum)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.set_value("—")

    def set_value(self, value: str, description: str | None = None) -> None:
        full = f"{self._caption} {value}"
        tooltip = description or full
        if self.toolTip() != tooltip:
            self.setToolTip(tooltip)
            self.setAccessibleDescription(tooltip)
        if self._full != full:
            self._full = full
            self._update_elision()

    def _update_elision(self) -> None:
        text = self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight,
                                           max(self.contentsRect().width(), 1))
        if text != self.text():
            self.setText(text)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_elision()


class LayerTree(QTreeWidget):
    """Layer list whose left eye icon is the only visibility control.

    The eye works on the very first click, without selecting the row first:
    the toggle fires on press, with a release fallback for the case where the
    window-activating click swallows the press event.
    """

    eyeToggled = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._eye_pressed = False

    def _eye_item_at(self, pos):
        item = self.itemAt(pos.toPoint())
        if item is not None:
            rect = self.visualItemRect(item)
            if pos.x() <= rect.left() + EYE_CLICK_ZONE:
                return item
        return None

    def mousePressEvent(self, event) -> None:
        self._eye_pressed = False
        if event.button() == Qt.MouseButton.LeftButton:
            item = self._eye_item_at(event.position())
            if item is not None:
                self._eye_pressed = True
                self.eyeToggled.emit(item.data(0, Qt.ItemDataRole.UserRole))
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._eye_pressed:
            self._eye_pressed = False
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            item = self._eye_item_at(event.position())
            if item is not None:
                self.eyeToggled.emit(item.data(0, Qt.ItemDataRole.UserRole))
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:
        current = self.currentItem()
        if (current is not None and current.isSelected()
                and event.key() == Qt.Key.Key_Space
                and event.modifiers() == Qt.KeyboardModifier.NoModifier):
            self.eyeToggled.emit(current.data(0, Qt.ItemDataRole.UserRole))
            event.accept()
            return
        super().keyPressEvent(event)


class PanelPreviewWindow(QWidget):
    """Bare top-level canvas that shows nothing but the flat 简易拼板示意图.

    It deliberately has none of the main window's chrome (no header buttons,
    layer tree or status bar): the panelize dialog already owns the parameters,
    so the preview is just the picture. Wheel zoom and drag pan still work
    because they live on the canvas itself."""

    def __init__(self, board: Board, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowIcon(make_app_icon())
        self.setStyleSheet("PanelPreviewWindow { background: #000000; }")
        self.board = board
        self.canvas = GerberCanvas()            # the layout below reparents it
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.canvas)
        self.canvas.set_board(board)
        self.canvas.set_view_mode("simple")
        self.resize(1100, 760)

    def showEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().showEvent(event)
        # the first fit ran against the pre-layout size; refit once the canvas
        # has its real geometry so the panel fills the window
        QTimer.singleShot(0, self.canvas.fit)


# Preview windows are registered separately from project windows so Qt never
# garbage-collects one while it is open, and so multi-window accounting for
# real projects (``_WINDOWS``) is not confused by previews.
_PREVIEWS: list[PanelPreviewWindow] = []


def create_preview_window(board: Board, title: str) -> PanelPreviewWindow:
    """Create a registered 简易图 preview window for ``board`` and show it."""
    window = PanelPreviewWindow(board)

    def _forget(*_args: object) -> None:
        if window in _PREVIEWS:
            _PREVIEWS.remove(window)

    window.destroyed.connect(_forget)
    _PREVIEWS.append(window)
    window.setWindowTitle(title)
    window.show(); window.raise_(); window.activateWindow()
    return window


class PanelizeDialog(QDialog):
    """Common panel settings and live schematic, with optional technical sections."""

    def __init__(self, main_window: "MainWindow") -> None:
        super().__init__(main_window)
        self._win = main_window
        self._manual_bridges = {}
        self._edge_picks = {}
        self._edge_history = []
        self._feature_moves = {}
        self._feature_layout = None
        self._bridge_layout = None
        self.setWindowTitle(f"{APP_NAME} | 拼板设计")
        self.setObjectName("panelDesigner")
        self.resize(1160, 740)
        self._build_settings()
        self._build_preview()
        self._status_alert = False
        self._export_alert = False
        self._on_change()
        self.recipes.start()
        refresh_action_icons(self)
        main_window.appearance_changed.connect(self._refresh_panel_alert)

    def _refresh_panel_alert(self, _appearance=None) -> None:
        alert = panel_alert(appearance_for(self))
        self.status.setStyleSheet(alert if self._status_alert else "")
        self.export_note.setStyleSheet(alert if self._export_alert else "")

    def _set_panel_alert(self, show: bool) -> None:
        self._status_alert = bool(show)
        self._refresh_panel_alert()

    # -- left: settings -----------------------------------------------------
    def _build_settings(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(12)

        try:
            self.profile = measure_profile(self._win.board)
        except ValueError:
            self.profile = None
        bounds = self.profile.bounds if self.profile else None
        self.unit_size = bounds

        # Keep everyday controls pinned. Only the optional sections scroll.
        self.settings_column = QWidget(self)
        self.settings_column.setFixedWidth(328)
        form = QVBoxLayout(self.settings_column)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(7)
        title = QLabel("拼板设置")
        title.setObjectName("sectionTitle")
        form.addWidget(title)

        def spin(lo: float, hi: float, value: float, step: float = .1) -> QDoubleSpinBox:
            box = QDoubleSpinBox()
            box.setRange(lo, hi)
            box.setDecimals(2)
            box.setValue(value)
            box.setSingleStep(step)
            box.setSuffix(" mm")
            box.setMinimumWidth(102)
            return box

        def count(lo: int, hi: int, value: int) -> QSpinBox:
            box = QSpinBox()
            box.setRange(lo, hi)
            box.setValue(value)
            return box

        def field(label: str, widget: QWidget) -> QWidget:
            cell = QWidget()
            cell.setObjectName("panelField")
            cell.setStyleSheet("#panelField { background: transparent; }")
            column = QVBoxLayout(cell)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(3)
            caption = QLabel(label)
            caption.setBuddy(widget)
            widget.setAccessibleName(label)
            column.addWidget(caption)
            column.addWidget(widget)
            return cell

        def row(*widgets: QWidget) -> QWidget:
            line = QWidget()
            line.setObjectName("panelFieldRow")
            line.setStyleSheet("#panelFieldRow { background: transparent; }")
            grid = QHBoxLayout(line)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setSpacing(9)
            for widget in widgets:
                grid.addWidget(widget, 1)
            return line

        def note(text: str = "") -> QLabel:
            lab = QLabel(text)
            lab.setObjectName("muted")
            lab.setWordWrap(True)
            lab.setTextFormat(Qt.TextFormat.PlainText)
            return lab

        def readonly(text: str) -> QLineEdit:
            edit = QLineEdit(text)
            edit.setReadOnly(True)
            edit.setAlignment(Qt.AlignmentFlag.AlignRight)
            edit.setProperty("readonly", True)
            return edit

        def group(title: str) -> tuple[QGroupBox, QVBoxLayout]:
            box = QGroupBox(title)
            entries = QVBoxLayout(box)
            entries.setSpacing(7)
            return box, entries

        # Everyday setup: counts, separation, and only editable gap axes.
        arrange_box, arrange = group("排列与分板")
        self.cols, self.rows = count(1, 50, 2), count(1, 50, 2)
        arrange.addWidget(row(field("X 列数", self.cols), field("Y 行数", self.rows)))
        self.separation = QComboBox()
        self.separation.addItems(["双向锣槽", "双向 V 割（零间隙）", "仅阵列（不分板）",
                                  "X 向 V 割 · Y 向锣槽", "X 向锣槽 · Y 向 V 割"])
        self._routing_gaps = [2.0, 2.0]
        self._scored_axes = [False, False]
        arrange.addWidget(field("分板方式", self.separation))
        self.gap_x, self.gap_y = spin(0.0, 50.0, 2.0), spin(0.0, 50.0, 2.0)
        self.gap_fields = (field("X 净间隙", self.gap_x), field("Y 净间隙", self.gap_y))
        self.gap_row = row(*self.gap_fields)
        arrange.addWidget(self.gap_row)
        self.gap_hint = note()
        arrange.addWidget(self.gap_hint)
        self.contour_route = QCheckBox("异形沿边锣槽 · 工艺边同间隙留桥")
        self.contour_route.setChecked(bool(self.profile and not self.profile.rectangular))
        self.contour_route.setToolTip("按原板框补偿刀心，选桥需通过真实轮廓核验。取消勾选可查看候选位置。")

        form.addWidget(arrange_box)

        rail_box, rails = group("工艺边")
        self.rail_tb = QCheckBox("上下"); self.rail_tb.setChecked(True)
        self.rail_lr = QCheckBox("左右")
        self.rail_width = spin(3.0, 30.0, DEFAULT_RAIL_WIDTH)
        self.rail_tb.setAccessibleName("上下工艺边")
        self.rail_lr.setAccessibleName("左右工艺边")
        self.rail_width.setToolTip("已选工艺边共用同一个每边宽度。贴合的工艺边标为通长 V 割。")
        rail_controls = QHBoxLayout()
        rail_controls.setSpacing(8)
        for control in (self.rail_tb, self.rail_lr):
            rail_controls.addWidget(control)
        self.rail_width.setAccessibleName("每边工艺边宽度")
        rails.addLayout(rail_controls)
        self.rail_summary = note()
        self.rail_summary.setToolTip("Mark 的内圈是铜点，外圈是阻焊开窗，不是钻孔。调整尺寸请展开高级设置。")
        rails.addWidget(self.rail_summary)
        form.addWidget(rail_box)

        # Buttons stay above the optional scroll area, so closing a section
        # never requires scrolling all the way back up.
        def fold(label: str, glyph: str, body: QWidget) -> CyberButton:
            button = CyberButton(label + "  ▼")
            button.setAccessibleName(label)
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            set_action_icon(button, glyph)
            body.hide()
            button.toggled.connect(body.setVisible)
            button.toggled.connect(lambda checked: button.setText(label + ("  ▲" if checked else "  ▼")))
            return button

        size_box, size = group("尺寸与排满")
        self.max_w, self.max_h = spin(1.0, 9999.0, 250.0, 5.0), spin(1.0, 9999.0, 250.0, 5.0)
        size.addWidget(note("排满上限含工艺边，保留原板方向。"))
        size.addWidget(row(field("最大宽度 X", self.max_w), field("最大高度 Y", self.max_h)))
        self.auto_btn = CyberButton("按上限自动排满")
        self.auto_btn.setToolTip("按当前间隙和工艺边计算最大行列数，单向最多 50 只")
        self.auto_btn.clicked.connect(self._fit_limit)
        size.addWidget(self.auto_btn)

        self.manual_size = QCheckBox("手动校正单只尺寸")
        self.manual_size.setToolTip("只改排布范围，不缩放原图元。校正范围不同于实际外形时，不会生成制造刀路。")
        self.manual_w = spin(.01, 9999.0, 1.0)
        self.manual_h = spin(.01, 9999.0, 1.0)
        for box, value in ((self.manual_w, bounds.width if bounds else 1.0),
                           (self.manual_h, bounds.height if bounds else 1.0)):
            box.setDecimals(3)
            box.setValue(value)
        size.addWidget(self.manual_size)
        self.manual_fields = row(field("单只宽度 X", self.manual_w), field("单只高度 Y", self.manual_h))
        size.addWidget(self.manual_fields)
        # The existing millimetre read-outs keep their precision for editing
        # and testing; the live preview also shows these without expanding.
        self.unit_w = readonly(f"{bounds.width:.3f}" if bounds else "—")
        self.unit_h = readonly(f"{bounds.height:.3f}" if bounds else "—")
        self.panel_w, self.panel_h = readonly(""), readonly("")
        size.addWidget(row(field("原板宽度 X / mm", self.unit_w), field("原板高度 Y / mm", self.unit_h)))
        size.addWidget(row(field("拼板宽度 X / mm", self.panel_w), field("拼板高度 Y / mm", self.panel_h)))
        self.size_toggle = fold("尺寸与自动排满", "fit", size_box)

        advanced = QWidget()
        advanced_layout = QVBoxLayout(advanced)
        advanced_layout.setContentsMargins(0, 0, 0, 0)
        advanced_layout.setSpacing(8)
        advanced_layout.addWidget(field("每边工艺边宽度", self.rail_width))
        advanced_layout.addWidget(self.contour_route)
        self.routing_group, router = group("锣槽与连接桥")
        self.router_dia = spin(.5, 3.2, 1.6)
        self.mouse_bite = QCheckBox("连接桥打邮票孔")
        self.mouse_bite.setChecked(True)
        self.mb_dia = spin(.3, 1.0, .55, .05)
        self.mb_space = spin(.4, 2.0, .85, .05)
        self.mb_count = count(2, 40, 8)
        self.groups = count(1, 10, 1)
        self.tab_shift = spin(-100.0, 100.0, 0.0)
        self.solid_tab = spin(0.0, 50.0, 3.0)
        self.solid_tab.setSpecialValueText("不留桥")
        self.solid_tab.setToolTip("关闭邮票孔后保留实心连接桥。设为 0 将形成贯通锣槽，有散板风险。")
        router.addWidget(field("锣刀直径 Ø", self.router_dia))
        self.route_clearance = spin(.05, 10., .15, .05)
        self.clearance_field = field("异形板铜及原钻槽最小边距", self.route_clearance)
        router.addWidget(self.clearance_field)
        router.addWidget(self.mouse_bite)
        router.addWidget(row(field("邮票孔径", self.mb_dia), field("孔中心间距", self.mb_space)))
        router.addWidget(row(field("每组孔数", self.mb_count), field("每边组数", self.groups)))
        router.addWidget(row(field("连接桥偏移", self.tab_shift), field("实心桥宽", self.solid_tab)))
        advanced_layout.addWidget(self.routing_group)

        self.fiducial_group, mark = group("定位孔与 Mark")
        self.tooling_dia = spin(0.0, 5.0, 2.0)
        self.fiducial_dia = spin(0.0, 3.0, DEFAULT_FIDUCIAL_DIAMETER)
        # Earlier control was an increment (0–5 mm) on up to 3 mm copper.
        # Keep the full adjustable range, but display the final diameter.
        self.mask_outer = spin(.01, 8.0, DEFAULT_FIDUCIAL_MASK_DIAMETER)
        for box in (self.tooling_dia, self.fiducial_dia):
            box.setSpecialValueText("关闭")
        mark.addWidget(field("定位孔直径 Ø", self.tooling_dia))
        mark.addWidget(row(field("Mark 外圈 · 阻焊", self.mask_outer),
                           field("Mark 内圈 · 铜点", self.fiducial_dia)))
        mark.addWidget(note("两个值都是直径。Mark 只生成铜点和阻焊开窗，不钻孔。"))
        advanced_layout.addWidget(self.fiducial_group)

        alt_box, alt = group("阴阳拼板")
        self.alternate = QComboBox()
        self.alternate.addItems(["同向排列", "按列左右翻面 · 交换顶底层", "按行上下翻面 · 交换顶底层",
                                 "按列旋转 180° · 不换面", "按行旋转 180° · 不换面"])
        self.alternate.setAccessibleName("阴阳拼板方向")
        self.alt_first = QCheckBox("从第一只开始交替")
        alt.addWidget(self.alternate)
        alt.addWidget(self.alt_first)
        advanced_layout.addWidget(alt_box)
        self.advanced_toggle = fold("高级设置", "panel", advanced)
        from .panel_recipes import Recipes
        self.recipes = Recipes(self,_settings(),form)
        form.addWidget(row(self.size_toggle, self.advanced_toggle))

        extra = QWidget()
        extra_layout = QVBoxLayout(extra)
        extra_layout.setContentsMargins(0, 0, 3, 0)
        extra_layout.setSpacing(8)
        extra_layout.addWidget(size_box)
        extra_layout.addWidget(advanced)
        extra_layout.addStretch()
        self.extra_scroll = QScrollArea()
        self.extra_scroll.setWidget(extra)
        self.extra_scroll.setWidgetResizable(True)
        self.extra_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.extra_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.settings_form = form
        self.extra_layout = extra_layout
        form.addWidget(self.extra_scroll, 1)
        root.addWidget(self.settings_column)

        for widget in (self.cols, self.rows, self.gap_x, self.gap_y, self.rail_width, self.router_dia,
                       self.mb_dia, self.mb_space, self.mb_count, self.tooling_dia, self.fiducial_dia,
                       self.manual_w, self.manual_h, self.groups, self.tab_shift, self.solid_tab, self.mask_outer,
                       self.route_clearance):
            widget.valueChanged.connect(self._on_change)
        for box in (self.rail_tb, self.rail_lr, self.mouse_bite, self.alt_first, self.manual_size, self.contour_route):
            box.toggled.connect(self._on_change)
        for combo in (self.separation, self.alternate):
            combo.currentIndexChanged.connect(self._on_change)

    # -- right: live preview ------------------------------------------------
    def _build_preview(self) -> None:
        self.schematic = PanelSchematicCanvas(self._win.board)
        self.schematic.bridge_edited.connect(self._edit_bridge)
        self.schematic.bridge_message.connect(self._bridge_feedback)
        self.edit_bridge_btn = QCheckBox("手动放置连接桥")
        self.edit_bridge_btn.toggled.connect(self.schematic.set_bridge_edit_mode)
        self.edge_btn = QCheckBox("曲斜边选桥")
        self.edge_btn.setToolTip("异形沿边锣槽，每边一组，每排 2–12 个偶数孔。"
                                 "在圆弧或斜边之间单击替换自动桥，拖动改位。小圆角请先缩短孔排。")
        self.edge_btn.toggled.connect(lambda on: on and self.edit_bridge_btn.setChecked(False))
        self.edit_bridge_btn.toggled.connect(lambda on: on and self.edge_btn.setChecked(False))
        self.edge_btn.toggled.connect(self.schematic.set_edge_mode)
        self.schematic.edge_edited.connect(self._edit_edge)
        self.feature_btn = QCheckBox("移动 Mark / 定位孔")
        self.feature_btn.setToolTip("直接拖动工艺边上的 Mark 或定位孔，越界或冲突会保留原位置。")
        self.feature_btn.toggled.connect(self.schematic.set_feature_mode)
        self.feature_btn.toggled.connect(lambda on: on and (self.edge_btn.setChecked(False),self.edit_bridge_btn.setChecked(False)))
        self.edge_btn.toggled.connect(lambda on: on and self.feature_btn.setChecked(False))
        self.edit_bridge_btn.toggled.connect(lambda on: on and self.feature_btn.setChecked(False))
        self.schematic.feature_edited.connect(self._edit_feature)

        self.undo_edge_btn = CyberButton("撤销选桥")
        self.undo_edge_btn.setShortcut("Ctrl+Z")
        self.undo_edge_btn.clicked.connect(self._undo_edge)
        self.reset_bridges_btn = CyberButton("恢复自动位置")
        self.reset_bridges_btn.clicked.connect(self._reset_bridges)
        self.reset_bridges_btn.setEnabled(False)
        self.view3d_btn = CyberButton("3D 仿真")
        self.view3d_btn.setToolTip("查看当前有效拼板的真实孔槽、保留板框与工艺边")
        self.view3d_btn.clicked.connect(self._preview_3d)
        self.mechanical_btn = CyberButton("导出机械参考…")
        self.mechanical_btn.setToolTip("仅导出工程用刀扫、保留外缘、边条和新增孔。无铜、无原钻槽，不可投产。")
        self.mechanical_btn.clicked.connect(self.export_mechanical)
        self.export_btn = CyberButton("导出 Gerber…")
        self.export_btn.setProperty("primary", True)
        self.export_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_btn.clicked.connect(self.export)
        close_btn = CyberButton("关闭")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.reject)
        self.result_label = QLabel()
        self.result_label.setObjectName("panelMetrics")
        self.result_label.setWordWrap(True)
        self.result_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setMinimumHeight(34)
        self.status.setObjectName("panelStatus")
        self.export_note = QLabel()
        self.export_note.setObjectName("panelStatus")
        self.export_note.setAccessibleName("导出状态")
        self.export_note.setWordWrap(True)
        self.export_note.setTextFormat(Qt.TextFormat.PlainText)
        set_action_icon(self.export_btn, "export")
        set_action_icon(self.auto_btn, "panel")
        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(0, 0, 0, 0)
        toolbar.addStretch()
        for b in (self.mechanical_btn, self.export_btn, close_btn):
            toolbar.addWidget(b)
        # Keep drawing tools next to the settings, not in a sprawling canvas toolbar.
        edit_box = QGroupBox("手动微调")
        edit_layout = QVBoxLayout(edit_box)
        edit_layout.setSpacing(5)
        edits = QHBoxLayout()
        edits.setSpacing(6)
        edits.addWidget(self.edit_bridge_btn)
        edits.addWidget(self.edge_btn)
        edit_layout.addLayout(edits)
        edit_layout.addWidget(self.feature_btn,0,Qt.AlignmentFlag.AlignLeft)
        edit_actions = QHBoxLayout()
        edit_actions.setSpacing(6)
        edit_actions.addWidget(self.undo_edge_btn)
        edit_actions.addWidget(self.reset_bridges_btn)
        edit_layout.addLayout(edit_actions)
        self.settings_form.insertWidget(self.settings_form.count()-1, edit_box)
        # Empty optional-scroll space becomes the review summary. Warning text remains
        # accessible even on a small screen, and never displaces the main canvas.
        self.extra_layout.insertWidget(self.extra_layout.count()-1,self.status)
        right = QVBoxLayout()
        right.setSpacing(6)
        preview_head = QLabel("拼板预览")
        preview_head.setObjectName("sectionTitle")
        self.view_orientation = QComboBox()
        self.view_orientation.setAccessibleName("预览方向")
        self.view_orientation.addItems(["自动适配","原始方向","旋转视图 90°"])
        self.view_orientation.setToolTip("仅旋转画面，不修改拼板、选位坐标或 Gerber 导出")
        self.view_orientation.currentIndexChanged.connect(
            lambda i: self.schematic.set_view_orientation(("auto","original","rotate")[i]))
        preview_head_row = QHBoxLayout()
        preview_head_row.addWidget(preview_head)
        preview_head_row.addWidget(self.view3d_btn)
        preview_head_row.addStretch()
        preview_head_row.addWidget(self.view_orientation)
        right.addLayout(preview_head_row)
        right.addWidget(self.result_label)
        right.addWidget(self.schematic, 1)
        right.addWidget(self.export_note)
        right.addLayout(toolbar)
        self.layout().addLayout(right, 1)

    def _params(self) -> PanelParams:
        sep = ("route", "vcut", "none", "x_vcut", "y_vcut")[self.separation.currentIndex()]
        alt = ("none", "flip_x", "flip_y", "turn_x", "turn_y")[self.alternate.currentIndex()]
        tb, lr = self.rail_tb.isChecked(), self.rail_lr.isChecked()
        inner = self.fiducial_dia.value()
        # The planner stores total added diameter; the operator enters the
        # outer solder-mask diameter. Keep an invalid negative difference for
        # validation instead of silently clamping a manufacturing dimension.
        mask_extra = (round(self.mask_outer.value() - inner, 2)
                      if sep != "none" and (tb or lr) and inner > 0 else 0.0)
        return PanelParams(
            cols=self.cols.value(), rows=self.rows.value(),
            contour_route=(self.contour_route.isChecked() and sep == "route"),
            route_clearance=self.route_clearance.value(),
            gap_x=self.gap_x.value(), gap_y=self.gap_y.value(),
            rail_top=tb, rail_bottom=tb, rail_left=lr, rail_right=lr,
            rail_width=self.rail_width.value(), separation=sep,
            router_bit_diameter=self.router_dia.value(),
            mouse_bite=self.mouse_bite.isChecked(), mouse_bite_diameter=self.mb_dia.value(),
            mouse_bite_spacing=self.mb_space.value(), mouse_bite_count=self.mb_count.value(),
            tooling_hole_diameter=self.tooling_dia.value(), fiducial_diameter=inner,
            alternate=alt, first_alternate=self.alt_first.isChecked(),
            groups=self.groups.value(), tab_shift=self.tab_shift.value(),
            solid_tab_width=self.solid_tab.value(), fiducial_mask_opening=mask_extra,
            unit_width=self.manual_w.value() if self.manual_size.isChecked() else None,
            unit_height=self.manual_h.value() if self.manual_size.isChecked() else None,
            manual_bridge_centers=tuple((*key,centers) for key,centers in sorted(self._manual_bridges.items())),
            edge_picks=tuple((*k,v) for k,v in sorted(self._edge_picks.items())),
            feature_moves=tuple((*k,*v) for k,v in sorted(self._feature_moves.items())),
        )

    def _bridge_feedback(self, message):
        self.status.setText(message + "\n现有方案保持不变。")
        self._set_panel_alert(True)

    def _edit_feature(self, kind, index, x, y):
        if not self.schematic.plan or self._export_reason(self.schematic.plan):
            return self._bridge_feedback("请先得到可完整导出的拼板方案")
        candidate=dict(self._feature_moves)
        candidate[kind,index]=(x,y)
        params=replace(self._params(),feature_moves=tuple((*k,*v) for k,v in sorted(candidate.items())))
        try:
            plan=self.schematic.plan_for(params)
            reason=self._export_reason(plan,params)
            points=plan.tooling if kind=="tooling" else plan.fiducials
            if reason or not 0<=index<len(points) or abs(points[index].x-x)>1e-6 or abs(points[index].y-y)>1e-6:
                raise ValueError(reason or "选位未通过全层验证")
        except (ValueError,MemoryError) as e:
            return self._bridge_feedback(str(e))
        self._feature_moves=candidate
        self._on_change()

    def _edit_edge(self, key, at, cross):
        # Pointer proximity proposes neighbours. Only two proven contact
        # points on the real contours can authorize a placement.
        picks = dict(self._edge_picks)
        picks[key] = at
        trial = replace(self._params(),edge_picks=tuple((*k,v) for k,v in sorted(picks.items())))
        try:
            plan = self.schematic.plan_for(trial)
            if not plan.route_proof and not plan.pending_edge_bridges:
                raise ValueError(plan.export_block_reason or "无法核验曲斜边接点")
            edge = next((b for b in plan.visible_edge_bridges if b.key==key),None)
            if edge is None:
                raise ValueError("所选间隙没有有效桥")
            a,b = (pt.x if key[0]=="X" else pt.y for pt in edge.contacts)
            if not a <= cross <= b:
                raise ValueError("光标未落在两侧真实接点之间")
        except ValueError as error:
            self._bridge_feedback(str(error))
            return
        if self._edge_picks != picks:
            self._edge_history.append(self._edge_picks)
            self._edge_picks = picks
        self._on_change()

    def _undo_edge(self):
        if self._edge_history:
            self._edge_picks = self._edge_history.pop()
            self._on_change()

    def _reset_bridges(self):
        self._edge_picks.clear()
        self._edge_history.clear()
        self._manual_bridges.clear()
        self._feature_moves.clear()
        self._on_change()

    def _edit_bridge(self, key, centers):
        # Trial the exact same planner before committing. A rejected edit
        # cannot leave stale displayed geometry or modify the export result.
        manual = dict(self._manual_bridges)
        manual[key] = centers
        trial = replace(self._params(),manual_bridge_centers=tuple(
            (*k,v) for k,v in sorted(manual.items())))
        try:
            plan = self.schematic.plan_for(trial)
            if plan.profile.rectangular and plan.export_block_reason:
                raise ValueError(plan.export_block_reason)
            if trial.contour_route and not plan.route_proof:
                raise ValueError(plan.export_block_reason or "无法核验该连接桥")
            if not plan.profile.rectangular and not trial.contour_route:
                if not plan.preview_bridge_holes or not any(x.key==key for x in plan.bridge_lanes):
                    raise ValueError("该位置没有已核验的共同直边")
                collision = next((w for w in plan.warnings if "与原始钻孔/槽孔相碰" in w),None)
                if collision:
                    raise ValueError(collision)
        except ValueError as error:
            self._bridge_feedback(str(error))
            return
        self._manual_bridges = manual
        self._on_change()

    def _fit_limit(self) -> None:
        if not self.unit_size:
            return
        p = self._params()
        w, h = p.unit_width or self.unit_size.width, p.unit_height or self.unit_size.height
        def capacity(limit, rails, span, gap):
            frame = rails * (p.rail_width + (gap if p.contour_route else 0))
            # Reserve the outside tool and chord tolerance of the retained edge.
            return min(50, math.floor((limit-frame+gap-(.01 if p.contour_route else 0)+1e-8)/(span+gap)))
        nx = capacity(self.max_w.value(), p.rail_left + p.rail_right, w, p.gap_x)
        ny = capacity(self.max_h.value(), p.rail_top + p.rail_bottom, h, p.gap_y)
        if min(nx, ny) <= 0:
            self._set_panel_alert(True)
            self.status.setText("目标上限容不下一只板及当前工艺边，已保留旧方案。")
            return
        for widget, n in ((self.cols, nx), (self.rows, ny)):
            widget.blockSignals(True); widget.setValue(n); widget.blockSignals(False)
        self._on_change()
        self.schematic.fit()

    def _on_change(self) -> None:
        """Use the planner's dimensions/diagnostics, never stale last-good parameters."""
        if not hasattr(self, "schematic"):
            return
        modes = MODES[self._params().separation]
        for i, (widget, field) in enumerate(zip((self.gap_x, self.gap_y), self.gap_fields)):
            scored = modes[i] == "vcut"
            if scored != self._scored_axes[i]:
                if scored:
                    self._routing_gaps[i] = widget.value()
                widget.blockSignals(True)
                widget.setValue(0 if scored else self._routing_gaps[i])
                widget.blockSignals(False)
                self._scored_axes[i] = scored
            widget.setEnabled(not scored)
            field.setVisible(not scored)
        self.gap_row.setVisible(not all(self._scored_axes))
        p = self._params()
        layout = (p.cols,p.rows,p.separation,p.alternate,p.first_alternate,
                  p.unit_width,p.unit_height,p.mouse_bite,p.solid_tab_width>0,
                  p.contour_route, p.rail_top if p.contour_route else None,
                  p.rail_left if p.contour_route else None)
        if self._bridge_layout is not None and layout != self._bridge_layout:
            self._manual_bridges.clear()
            self._edge_picks.clear()
            self._edge_history.clear()
            p = self._params()
        self._bridge_layout = layout
        feature_layout=(p.cols,p.rows,p.gap_x,p.gap_y,p.separation,p.contour_route,
                        p.rail_top,p.rail_left,p.rail_width,p.tooling_hole_diameter,
                        p.fiducial_diameter,p.fiducial_mask_opening,p.unit_width,p.unit_height)
        feature_reset=bool(self._feature_moves and self._feature_layout is not None and feature_layout!=self._feature_layout)
        if feature_reset:
            self._feature_moves.clear()
            p=self._params()
        self._feature_layout=feature_layout
        self.contour_route.setVisible(bool(self.profile and not self.profile.rectangular
                                             and p.separation == "route"))
        self.clearance_field.setVisible(p.contour_route)
        self.gap_hint.setText("工艺边与单板之间也留出相应净间隙。" if p.contour_route else {
            "none": "仅排布图层；不生成分板刀路。",
            "vcut": "双向 V 割，间隙固定为 0。",
            "x_vcut": "X 向 V 割，间隙为 0。",
            "y_vcut": "Y 向 V 割，间隙为 0。",
            "route": "填板与板之间的净空，不含板宽。",
        }[p.separation])

        routed = "route" in modes
        self.routing_group.setVisible(routed)
        self.router_dia.setEnabled(routed)
        self.mouse_bite.setEnabled(routed)
        self.solid_tab.setEnabled(routed and not p.mouse_bite)
        for widget in (self.groups, self.tab_shift):
            widget.setEnabled(routed and (p.mouse_bite or p.solid_tab_width > 0))
        for widget in (self.mb_dia, self.mb_space, self.mb_count):
            widget.setEnabled(routed and p.mouse_bite)
        rails = p.rail_top or p.rail_left
        with_features = rails and p.separation != "none"
        self.rail_width.setEnabled(rails)
        self.rail_width.setToolTip("异形锣槽在边条和单板间留出净间隙，并以邮票孔连接桥相连。" if p.contour_route
                                   else "已选工艺边共用同一个每边宽度。贴合的工艺边标为通长 V 割。")
        self.fiducial_group.setVisible(with_features)
        for widget in (self.tooling_dia, self.fiducial_dia):
            widget.setEnabled(with_features)
        self.mask_outer.setEnabled(with_features and p.fiducial_diameter > 0)
        if p.separation == "none":
            summary = "阵列参考不生成定位孔或 Mark。"
        elif not rails:
            summary = "未启用工艺边；不添加定位孔或 Mark。"
        else:
            hole = f"定位孔 Ø{p.tooling_hole_diameter:g}" if p.tooling_hole_diameter else "定位孔关闭"
            mark = (f"Mark 外 Ø{self.mask_outer.value():g} / 内 Ø{p.fiducial_diameter:g}"
                    if p.fiducial_diameter else "Mark 关闭")
            summary = f"{hole} · {mark}"
            if routed and p.mouse_bite:
                summary += f" · 邮票孔 Ø{p.mouse_bite_diameter:g} × {p.mouse_bite_count} / 间距 {p.mouse_bite_spacing:g}"
        self.recipes.sync()
        self.rail_summary.setText((f"边宽 {p.rail_width:g} · " if with_features else "") + summary)
        self.alt_first.setEnabled(p.alternate != "none")
        self.manual_fields.setVisible(self.manual_size.isChecked())

        self.schematic.set_params(p)
        plan = self.schematic.plan
        can_edit = bool(plan and plan.bridge_lanes and p.mouse_bite)
        self.edit_bridge_btn.setEnabled(can_edit)
        if not can_edit:
            self.edit_bridge_btn.setChecked(False)
        from .panelplan import copper_stack_error
        self.edge_btn.setVisible(p.contour_route)
        self.undo_edge_btn.setVisible(p.contour_route)
        can_pick = bool(p.contour_route and plan and not plan.profile.export_block_reason
                        and not plan.profile.rectangular and not copper_stack_error(self._win.board.layers)
                        and p.mouse_bite and p.groups==1 and 2<=p.mouse_bite_count<=12
                        and not p.mouse_bite_count%2)
        self.edge_btn.setEnabled(can_pick)
        if not can_pick:
            self.edge_btn.setChecked(False)
        self.undo_edge_btn.setEnabled(bool(self._edge_history))
        self.reset_bridges_btn.setEnabled(bool(self._manual_bridges or self._edge_picks or self._feature_moves))
        can_move=bool(plan and (plan.tooling or plan.fiducials) and not self._export_reason(plan,p))
        self.feature_btn.setEnabled(can_move)
        if not can_move:
            self.feature_btn.setChecked(False)
        valid = plan is not None and plan.object_estimate <= MAX_BUILD_OBJECTS
        export_reason = self._export_reason(plan, p)
        if plan is None and p.fiducial_mask_opening < 0:
            self.schematic.error = export_reason
        reference_only = bool(getattr(plan, "array_reference_only", False))
        self.export_btn.setText("导出阵列参考..." if reference_only else "导出 Gerber...")
        self.export_btn.setEnabled(valid and not export_reason)
        self.view3d_btn.setEnabled(valid and not export_reason and not reference_only)
        self.mechanical_btn.setVisible(p.contour_route)
        self.mechanical_btn.setEnabled(bool(valid and plan.route_proof))
        if export_reason:
            export_tip = export_reason
            export_line = "暂不能导出：" + export_reason if plan else "不能导出。请修正上方提示。"
            if plan and plan.route_proof:
                export_line = "仅机械参考，缺原铜层和原钻槽，不可投产。全层受限 · " + export_reason
        elif reference_only:
            export_tip = export_line = "仅导出图层阵列参考，不含分板刀路，不可投产。"
        else:
            export_tip = "导出 Gerber / Excellon，用于 CAM 复核"
            export_line = "导出 Gerber / Excellon 后请做 CAM 复核，不可直接投产。"
        self.export_btn.setToolTip(export_tip)
        self.export_note.setText(export_line)
        self.export_note.setToolTip(export_tip)
        self._export_alert = bool(export_reason or reference_only)
        self._set_panel_alert(not plan or plan.warnings)
        if not plan:
            self.panel_w.setText("—"); self.panel_h.setText("—")
            self.result_label.setText("请调整拼板参数")
            self.status.setText(export_reason or self.schematic.error)
            return
        l, b, r, t = plan.panel
        self.panel_w.setText(f"{r-l:.3f}"); self.panel_h.setText(f"{t-b:.3f}")
        self.result_label.setText(
            f"{p.cols} × {p.rows} · {len(plan.cells)} 只    |    "
            f"拼板 {r-l:.3f} × {t-b:.3f} mm    |    利用率 {plan.utilisation:.1%}")
        warnings = [message for message in plan.warnings if message != export_reason]
        if len(warnings)>5 and plan.visible_edge_bridges:
            warnings = warnings[:4]+[f"共 {len(plan.visible_edge_bridges)} 段曲斜边选桥，详见复核清单"]
        dimensions = (
            f"原板 {self.unit_size.width:g} × {self.unit_size.height:g} mm · "
            if self.unit_size else "")
        self.status.setText(
            dimensions + f"步距 X {plan.pitch[0]:.3f} / Y {plan.pitch[1]:.3f} mm"
            + (f"  ·  预览候选桥 {sum(len(x.centers) for x in plan.bridge_lanes)} / 候选孔 {len(plan.preview_bridge_holes)}"
             if plan.preview_bridge_holes else
             f"  ·  桥 {len(plan.tabs)} / 邮票孔 {len(plan.bites)} / 定位孔 {len(plan.tooling)} / Mark {len(plan.fiducials)}")
            + ("\n" + "；".join(warnings) if warnings else ""))
        if feature_reset:
            self.status.setText(self.status.text()+"\n阵列或工艺边尺寸已变更，定位孔 / Mark 恢复自动位置。")
        elif self._feature_moves:
            self.status.setText(self.status.text()+f"\n已手动调整 {len(self._feature_moves)} 个工艺边特征。")
        self.status.setToolTip(plan.profile.source)

    def _build(self) -> "PanelResult | None":
        """Full build (copies every primitive: seconds on large boards); wait cursor."""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            return build_panel(self._win.board, self._params())
        except (ValueError, MemoryError) as error:
            QMessageBox.warning(self, "无法拼板", str(error))
            return None
        finally:
            QApplication.restoreOverrideCursor()

    def _preview_3d(self) -> None:
        if not self.view3d_btn.isEnabled():
            return
        result = self._build()
        if result is not None:
            from .viewer3d import show_viewer
            show_viewer(self,self._win.board,result,mask=self._win.canvas.mask_preset,
                        finish=self._win.canvas.finish_preset)

    def preview(self) -> None:
        """Build the panel and show it as a bare 简易图 in its own preview window."""
        result = self._build()
        if result is None:
            return
        l, b, r, t = result.panel_bounds
        create_preview_window(result.board, f"拼板预览 — {r - l:.1f} × {t - b:.1f} mm")
        self.accept()

    def _export_reason(self, plan, params: PanelParams | None = None) -> str:
        """Report the same reason beside the buttons and in the export action."""
        p = params if params is not None else self._params()
        if p.fiducial_mask_opening < 0:
            return (f"Mark 外圈开窗 Ø{self.mask_outer.value():g} mm "
                    f"不能小于内圈铜点 Ø{p.fiducial_diameter:g} mm。")
        if p.contour_route and plan and not plan.route_proof and plan.export_block_reason:
            return plan.export_block_reason
        if self._win.board.preview_only_reason or self._win.board.production_export_reason:
            return self._win.board.preview_only_reason or self._win.board.production_export_reason
        if plan is None:
            return self.schematic.error or "当前参数没有可导出的拼板"
        if plan.object_estimate > MAX_BUILD_OBJECTS:
            return "图元超出上限，请缩小拼板"
        return getattr(plan, "export_block_reason", "")

    def export_mechanical(self):
        from .panel_mechanical import export_mechanical_reference
        if not self.schematic.plan or not self.schematic.plan.route_proof:
            QMessageBox.warning(self, "机械参考不可用", self._export_reason(self.schematic.plan))
            return
        base = QFileDialog.getExistingDirectory(self, "选择机械参考存放目录", remembered_folder())
        if not base:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            destination = export_mechanical_reference(self._win.board, self._params(), base)
        except (OSError, ValueError, MemoryError) as error:
            QMessageBox.warning(self, "机械参考导出失败", str(error))
            return
        finally:
            QApplication.restoreOverrideCursor()
        QMessageBox.information(self, "已回读机械参考",
                                f"{destination}\n不含电路图层、原钻槽或 Mark，不可投产。")

    def export(self) -> None:
        reason = self._export_reason(self.schematic.plan)
        if reason:
            QMessageBox.warning(self, "拼板暂不能导出", reason)
            return
        directory = QFileDialog.getExistingDirectory(self, "选择导出目录", remembered_folder())
        if not directory:
            return
        result = self._build()
        if result is None:
            return
        try:
            written = export_panel(result, directory)
        except (OSError, ValueError, MemoryError) as error:
            QMessageBox.warning(self, "导出失败", str(error))
            return
        if getattr(result.plan, "array_reference_only", False):
            note = "仅图层阵列参考：不含分板刀路，未生成工厂加工外形，不可投产。"
        else:
            note = "请按 CAM 复核说明核对外形、V 割、锣槽和原始钻孔，不可直接投产。"
        QMessageBox.information(self, "导出完成",
                                f"已导出 {len(written)} 个图层到：\n{directory}\n{note}")
        self.accept()


class MainWindow(QMainWindow):
    appearance_changed = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(make_app_icon())
        self.resize(1440, 900)
        self.setMinimumSize(800, 480)
        self.setAcceptDrops(True)
        self.board = Board()
        # View a window falls back to when the active material view is toggled
        # off: "layered" for normal project windows, "simple" for panel previews.
        self.base_view_mode = "layered"
        saved = _settings().value(APPEARANCE_KEY, DEFAULT_APPEARANCE, type=str)
        self._appearance = saved if saved in APPEARANCES else DEFAULT_APPEARANCE
        self.setProperty(APPEARANCE_PROPERTY, self._appearance)
        self._layer_eyes = {}
        self._last_status_mode = None
        self._build_actions()
        self._build_ui()
        self._build_status_controls()
        self.editable_actions = {name: getattr(self, name + "_action") for name in
                                 ("folder", "open", "fit", "mirror", "rotate", "measure")}
        self.shortcut_defaults = {k: a.shortcut() for k, a in self.editable_actions.items()}
        self.apply_bindings(load_bindings(_settings(), self.shortcut_defaults))
        self._apply_style()
        self.statusBar().showMessage("就绪 · 所有文件仅在本机解析")

    def apply_bindings(self, bindings):
        for name, sequence in bindings.items():
            self.editable_actions[name].setShortcut(sequence)
        self.folder_btn.setToolTip(
            f"打开工程文件夹（{self.folder_action.shortcut().toString()}）；"
            f"右键打开文件或 ZIP / RAR（{self.open_action.shortcut().toString()}）")
        self.open_choices.setToolTip(f"打开文件 / 压缩包（{self.open_action.shortcut().toString()}）")
        self.fit_btn.setToolTip(f"适配整板（{self.fit_action.shortcut().toString()}；画布 Home）")
        self.measure_btn.setToolTip(f"测量开关（{self.measure_action.shortcut().toString()}）；下拉选择点距、边距、最短净距或最小孔环")
        self.mirror_btn.setToolTip(f"左右镜像（{self.mirror_action.shortcut().toString()}）")
        self._rotate_hint()
        self.canvas.folder_shortcut = self.folder_action.shortcut().toString()
        self.canvas.update()

    def _open_settings(self):
        dialog = SettingsDialog(self, _settings())
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
        dialog.show()

    def _build_status_controls(self):
        self.sim_review_label = QLabel("仿真待复核", self)
        self.sim_review_label.setObjectName("simReviewLabel")
        self.statusBar().insertPermanentWidget(0, self.sim_review_label)
        self.sim_review_label.hide()

    @property
    def appearance(self) -> str:
        return self._appearance

    def set_appearance(self, appearance: str) -> None:
        """Only persist the chrome choice; preserve each open board and view."""
        if appearance not in APPEARANCES:
            raise ValueError(f"Unknown appearance: {appearance}")
        _settings().setValue(APPEARANCE_KEY, appearance)
        for window in QApplication.topLevelWidgets():
            if isinstance(window, MainWindow) and window.appearance != appearance:
                window._appearance = appearance
                window._apply_style()
                window.appearance_changed.emit(appearance)

    def _build_actions(self) -> None:
        self.open_action = QAction("打开文件 / 压缩包", self)
        self.open_action.setShortcut("Ctrl+Shift+O")
        self.addAction(self.open_action)
        self.open_action.triggered.connect(self.open_files)
        self.folder_action = QAction("打开工程文件夹", self)
        self.folder_action.setShortcut("Ctrl+O")
        self.folder_action.triggered.connect(self.open_folder)
        self.addAction(self.folder_action)
        self.fit_action = QAction("整板视图", self)
        self.fit_action.setShortcut(QKeySequence("V,F"))
        self.fit_action.triggered.connect(lambda: self.canvas.fit())
        self.addAction(self.fit_action)
        self.clear_action = QAction("关闭工程", self)
        self.clear_action.setShortcut("Ctrl+W")
        self.clear_action.triggered.connect(self.clear_board)
        self.mirror_action = QAction("镜像", self)
        self.mirror_action.setShortcut(QKeySequence("V,B"))
        self.mirror_action.triggered.connect(self._toggle_mirror)
        self.addAction(self.mirror_action)
        self.rotate_action = QAction("旋转", self)
        self.rotate_action.setShortcut(QKeySequence("V,R"))
        self.rotate_action.triggered.connect(self._rotate_view)
        self.addAction(self.rotate_action)
        self.measure_action = QAction("精确测量", self)
        self.measure_action.setShortcut("Ctrl+M")
        self.measure_action.triggered.connect(self._toggle_measure)
        self.addAction(self.measure_action)
        exit_action = QAction("退出", self)
        exit_action.setShortcut("Ctrl+Q")
        exit_action.triggered.connect(self.close)
        file_menu = self.menuBar().addMenu("文件(&F)")
        file_menu.addActions([self.open_action, self.folder_action, self.clear_action])
        file_menu.addSeparator()
        file_menu.addAction(exit_action)
        view_menu = self.menuBar().addMenu("视图(&V)")
        view_menu.addAction(self.fit_action)
        self.menuBar().setVisible(False)

    def _build_ui(self) -> None:
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.canvas = GerberCanvas()
        root.addWidget(self._header())
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setHandleWidth(4)
        self.splitter.addWidget(self._sidebar())
        self.canvas_host = QWidget(self.splitter)
        canvas_grid = QGridLayout(self.canvas_host)
        canvas_grid.setContentsMargins(0, 0, 0, 0)
        canvas_grid.setSpacing(0)
        canvas_grid.addWidget(self.canvas, 0, 0)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([252, 1188])
        root.addWidget(self.splitter, 1)
        root.addWidget(self._build_inspector())
        self.setCentralWidget(central)
        self.canvas.statusChanged.connect(self._canvas_status_changed)
        self.canvas.silkOpacityChanged.connect(self._sync_silk_value)
        self.silk_slider.valueChanged.connect(self._apply_silk_opacity)
        self._sync_silk_value(self.canvas.silk_opacity)
        self._canvas_status_changed(self.canvas.view_status())

    def _build_inspector(self) -> QFrame:
        strip = QFrame()
        strip.setObjectName("inspectionStrip")
        layout = QHBoxLayout(strip)
        layout.setContentsMargins(SPACE["md"], SPACE["xs"], SPACE["md"], SPACE["xs"])
        layout.setSpacing(SPACE["md"])
        self.coordinates_readout = QLabel()
        self.coordinates_readout.setObjectName("inspectionXY")
        self.coordinates_readout.setMinimumWidth(222)
        self.coordinates_readout.setAccessibleName("光标板坐标")
        self.zoom_readout = QLabel()
        self.zoom_readout.setObjectName("inspectionZoom")
        self.zoom_readout.setAccessibleName("缩放比例")
        self.zoom_readout.setMinimumWidth(87)
        self.view_readout = QLabel()
        self.view_readout.setObjectName("inspectionView")
        self.view_readout.setMinimumWidth(72)
        for label in (self.coordinates_readout, self.zoom_readout, self.view_readout):
            layout.addWidget(label)
        divider = QFrame()
        divider.setObjectName("inspectionDivider")
        divider.setFixedSize(1, 18)
        layout.addWidget(divider)

        self.pointer_layer_readout = InspectorValue("光标层", 82)
        self.selected_layer_readout = InspectorValue("选中层", 82)
        self.selected_object_readout = InspectorValue("对象", 70)
        for label in (self.pointer_layer_readout, self.selected_layer_readout, self.selected_object_readout):
            layout.addWidget(label, 1)
        return strip

    def _apply_silk_opacity(self, percent: int) -> None:
        self.canvas.set_silk_opacity(percent / 100.0)

    def _sync_silk_value(self, opacity: float) -> None:
        percent = round(opacity * 100)
        if self.silk_slider.value() != percent:
            was_blocked = self.silk_slider.blockSignals(True)
            self.silk_slider.setValue(percent)
            self.silk_slider.blockSignals(was_blocked)
        self.silk_value.setText(f"{percent}%")

    def _sync_silk_availability(self, mode: str) -> None:
        has_silk = any(layer.kind in SILK_KINDS for layer in self.board.layers)
        enabled = has_silk and mode == "layered"
        self.silk_slider.setEnabled(enabled)
        self.silk_title.setEnabled(enabled)
        self.silk_value.setEnabled(enabled)
        if mode != "layered":
            why = "仿真/简易图不使用丝印透明度。"
        elif not has_silk:
            why = "当前工程没有丝印层。"
        else:
            why = "只影响分层屏幕显示，不改 Gerber、仿真或导出。"
        self.silk_slider.setToolTip(why)
        self.silk_title.setToolTip(why)

    def _canvas_status_changed(self, status: CanvasStatus) -> None:
        pos = status.position
        coordinates = (f"X {pos.x():.4f} mm   Y {pos.y():.4f} mm"
                       if pos is not None else "X — mm   Y — mm")
        if coordinates != self.coordinates_readout.text():
            self.coordinates_readout.setText(coordinates)
        zoom = f"缩放 {status.zoom:.1%}"
        if zoom != self.zoom_readout.text():
            self.zoom_readout.setText(zoom)
        mode = {"layered": "分层", "sim": "仿真", "simple": "简易图"}.get(status.mode, status.mode)
        if status.side in ("top", "bottom"):
            mode += " · " + ("背面" if status.side == "bottom" else "正面")
        if mode != self.view_readout.text():
            self.view_readout.setText(mode)
        hits = status.hit_layers
        if hits:
            pointer = hits[0] + (f" +{len(hits) - 1}" if len(hits) > 1 else "")
            self.pointer_layer_readout.set_value(pointer, "光标实际命中：" + " / ".join(hits))
        else:
            self.pointer_layer_readout.set_value(
                "—", "光标未落在可确认的独立图层图元上")
        self.selected_object_readout.set_value(status.selected_object or "—")
        # Don't re-scan layers or repolish widgets on every mouse move.
        if status.mode != self._last_status_mode:
            self._last_status_mode = status.mode
            self._sync_silk_availability(status.mode)

    def _sync_layer_selection(self) -> None:
        if not hasattr(self, "selected_layer_readout"):
            return
        selected = self.layer_tree.selectedItems()
        item = selected[0] if selected else None
        if item is None:
            self.selected_layer_readout.set_value("—", "在图层列表点击图层名以选中")
            self.canvas.set_measure_copper(None)
            return
        layer = item.data(0, Qt.ItemDataRole.UserRole)
        self.selected_layer_readout.set_value(item.text(0) + ("" if layer.visible else "（隐藏）"))
        self.canvas.set_measure_copper(layer)

    def _build_sim_controls(self, parent) -> QWidget:
        self.sim_controls = QWidget(parent)
        face_corner = self.sim_controls
        face_corner.setObjectName("simToolbarControls")
        corner_layout = QHBoxLayout(face_corner)
        corner_layout.setContentsMargins(0, 0, 0, 0)
        corner_layout.setSpacing(6)
        self.sim_face_switch = QFrame(face_corner)
        self.sim_face_switch.setObjectName("simToolbarFaces")
        self.sim_face_switch.setAccessibleName("\u4eff\u771f\u89c6\u89d2")
        faces = QHBoxLayout(self.sim_face_switch)
        faces.setContentsMargins(0, 0, 0, 0)
        faces.setSpacing(6)
        self.sim_face_group = QButtonGroup(self.sim_face_switch)
        self.sim_face_group.setExclusive(True)
        self.front_btn = CyberButton("\u6b63\u9762")
        self.side_btn = CyberButton("\u80cc\u9762")
        for button, face in ((self.front_btn, "top"), (self.side_btn, "bottom")):
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setToolTip("\u67e5\u770b\u6b63\u9762" if face == "top" else
                              "\u67e5\u770b\u80cc\u9762\uff08\u81ea\u52a8\u5de6\u53f3\u955c\u50cf\uff09")
            button.clicked.connect(lambda checked, which=face: self._select_sim_face(which) if checked else None)
            self.sim_face_group.addButton(button)
            faces.addWidget(button)
        self.front_btn.setChecked(True)
        self.sim_material_btn = CyberButton("板面配色 ▾")
        self.sim_material_btn.setAccessibleName("仿真阻焊颜色和表面处理")
        self.sim_material_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sim_material_menu = QMenu(self.sim_material_btn)
        mask_menu = self.sim_material_menu.addMenu("阻焊颜色")
        finish_menu = self.sim_material_menu.addMenu("表面处理")
        self.sim_mask_actions = self._simulation_preset_actions(
            mask_menu, MASK_PRESETS, self.canvas.mask_preset, "mask")
        self.sim_finish_actions = self._simulation_preset_actions(
            finish_menu, FINISH_PRESETS, self.canvas.finish_preset, "finish")
        self.sim_material_menu.addSeparator()
        self.sim_material_menu.addAction("恢复默认", self._reset_simulation_material)
        self.sim_material_btn.setMenu(self.sim_material_menu)
        self._sync_simulation_material_label()
        corner_layout.addWidget(self.sim_material_btn)
        corner_layout.addWidget(self.sim_face_switch)
        face_corner.hide()
        self._resize_sim_controls(self.width())
        return face_corner

    def _resize_sim_controls(self, width: int) -> None:
        if hasattr(self, "header_rows"):
            stacked = width < 1240
            header = self.sim_controls.parentWidget()
            if self.header_actions.indexOf(self.sim_controls) >= 0 and stacked:
                self.header_actions.removeWidget(self.sim_controls)
                self.header_rows.addWidget(self.sim_controls, 0, Qt.AlignmentFlag.AlignRight)
            elif self.header_rows.indexOf(self.sim_controls) >= 0 and not stacked:
                self.header_rows.removeWidget(self.sim_controls)
                self.header_actions.addWidget(self.sim_controls, 0, Qt.AlignmentFlag.AlignVCenter)
            header.setFixedHeight(104 if stacked and not self.sim_controls.isHidden() else 64)
            self.header_actions.setSpacing(SPACE["xs"] if stacked else SPACE["sm"])
        compact = width < 1100
        self.sim_material_btn.setText("配色 ▾" if compact else "板面配色 ▾")
        for button in (self.sim_material_btn, self.front_btn, self.side_btn):
            button.setFixedSize(62 if compact else 84, 32)

    def _header(self) -> QWidget:
        header = ChromeHeader()
        header.setObjectName("header")
        header.setFixedHeight(64)
        header.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.header_rows = QVBoxLayout(header)
        self.header_rows.setContentsMargins(0, 0, 0, 0)
        self.header_rows.setSpacing(0)
        self.header_actions = layout = QHBoxLayout()
        self.header_rows.addLayout(layout)
        layout.setContentsMargins(SPACE["md"], SPACE["sm"], SPACE["md"], SPACE["sm"])
        layout.setSpacing(SPACE["sm"])
        title_column = QVBoxLayout()
        title_column.setSpacing(1)
        subtitle = QLabel(APP_NAME)
        subtitle.setObjectName("appSubtitle")
        self.app_subtitle = subtitle
        title_column.addWidget(subtitle)
        descriptor = QLabel(APP_VERSION)
        descriptor.setAccessibleName(f"WaveCAM 版本 {APP_VERSION}")
        descriptor.setObjectName("brandDescriptor")
        self.brand_descriptor = descriptor
        title_column.addWidget(descriptor)
        layout.addLayout(title_column)
        layout.addSpacing(8)

        def divider():
            line = QFrame()
            line.setObjectName("toolDivider")
            line.setFixedSize(1, 24)
            layout.addWidget(line)
        # All header buttons share the standard QPushButton style (same font/height).
        self.folder_btn = CyberButton("打开")
        self.folder_btn.setProperty("primary", True)
        self.folder_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.folder_btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.folder_btn.customContextMenuRequested.connect(lambda _pos: self.open_files())
        self.folder_btn.clicked.connect(self.open_folder)
        layout.addWidget(self.folder_btn)
        # Preserve the direct folder action and right-click binding. A visible
        # menu makes archive import discoverable without knowing the shortcuts.
        self.open_choices = CyberButton("▼")
        self.open_choices.setObjectName("openChoices")
        self.open_choices.setAccessibleName("更多打开方式")
        choices = QMenu(self.open_choices)
        choices.addActions([self.open_action, self.folder_action])
        choices.addSeparator()
        choices.addAction(self.clear_action)
        self.open_choices.setMenu(choices)
        layout.addWidget(self.open_choices)
        divider()
        self.fit_btn = CyberButton("整板视图")
        self.fit_btn.setProperty("accent", True)
        self.fit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.fit_btn.clicked.connect(lambda: self.canvas.fit())
        layout.addWidget(self.fit_btn)
        self.measure_btn = CyberButton("测量 ▼")
        self.measure_btn.setCheckable(True)
        self.measure_btn.setProperty("accent", True)
        self.measure_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.measure_menu = QMenu(self.measure_btn)
        self.point_action = self.measure_menu.addAction("点对点测量")
        self.edge_action = self.measure_menu.addAction("边对边测量")
        self.clearance_action = self.measure_menu.addAction("最短净距")
        self.annular_action = self.measure_menu.addAction("最小孔环")
        self.measure_menu.setToolTipsVisible(True)
        self.clearance_action.setToolTip("点击两个孔、铜图元或原始板边；铜层可从左侧选择")
        self.annular_action.setToolTip("先选择一个铜层，再点击镀通孔")
        for a,k in ((self.clearance_action,"clearance"),(self.annular_action,"annular")):
            a.setCheckable(True)
            a.triggered.connect(lambda checked=False,kind=k: self._measure_menu_selected(kind))
        self.point_action.setCheckable(True)
        self.edge_action.setCheckable(True)
        self.point_action.triggered.connect(lambda: self._measure_menu_selected("point"))
        self.edge_action.triggered.connect(lambda: self._measure_menu_selected("edge"))
        self.hole_size_action = self.measure_menu.addAction("孔径")
        self.hole_pitch_action = self.measure_menu.addAction("孔距")
        for action, mode, caption in (
                (self.hole_size_action, "hole_size", "点选圆孔、槽孔或椭圆孔，显示孔径或长 × 短径。"),
                (self.hole_pitch_action, "hole_pitch", "依次点选两个孔，测量两孔中心距。")):
            action.setCheckable(True)
            action.setToolTip(caption)
            action.triggered.connect(lambda checked=False, k=mode: self._measure_menu_selected(k))
        self.measure_btn.setMenu(self.measure_menu)
        layout.addWidget(self.measure_btn)
        divider()
        self.mirror_btn = CyberButton("镜像")
        self.mirror_btn.setCheckable(True)
        self.mirror_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mirror_btn.clicked.connect(self._toggle_mirror)
        layout.addWidget(self.mirror_btn)
        self.rotate_btn = CyberButton("旋转")
        self.rotate_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rotate_btn.clicked.connect(self._rotate_view)
        layout.addWidget(self.rotate_btn)
        self.sim_btn = CyberButton("仿真")
        self.sim_btn.setCheckable(True)
        self.sim_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sim_btn.setToolTip("实物仿真效果图（阻焊/焊盘/丝印/钻孔）")
        self.sim_btn.clicked.connect(lambda: self._set_material_view("sim"))
        layout.addWidget(self.sim_btn)
        self.view3d_btn = CyberButton("3D 仿真")
        self.view3d_btn.setToolTip("旋转检查真实裸板，或载入 SOP 装配参考模型")
        self.view3d_btn.clicked.connect(self._open_3d_view)
        layout.addWidget(self.view3d_btn)
        divider()
        self.analysis_btn = CyberButton("更多 ▼")
        self.analysis_btn.setAccessibleName("更多工具")
        self.analysis_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.analysis_btn.setToolTip("查找、DFM 评审、拼板设计、改版对比、设置和帮助")
        self.analysis_menu = QMenu(self.analysis_btn)
        self.analysis_menu.setToolTipsVisible(True)
        from .dfm_ui import DFM_REVIEW_TITLE, show_dfm
        self.dfm_action = self.analysis_menu.addAction(DFM_REVIEW_TITLE)
        self.dfm_action.setToolTip("检查 Gerber 的制造风险，支持定位问题和导出 CSV")
        self.dfm_action.triggered.connect(lambda: show_dfm(self))
        # A frequent workflow should not require opening the overflow menu.
        self.dfm_btn = CyberButton(DFM_REVIEW_TITLE)
        self.dfm_btn.setObjectName("primaryDfmEntry")
        self.dfm_btn.setProperty("accent", True)
        self.dfm_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dfm_btn.setToolTip(self.dfm_action.toolTip())
        self.dfm_btn.clicked.connect(self.dfm_action.trigger)
        layout.addWidget(self.dfm_btn)
        set_action_icon(self.dfm_btn, "dfm")
        self.dfm_btn.setVisible(self.width() >= 900)
        self.panel_action = self.analysis_menu.addAction("拼板设计")
        self.panel_action.setToolTip("阵列、工艺边、V 割、邮票孔及 Gerber 导出")
        self.panel_action.triggered.connect(self._open_panel_dialog)
        self.eco_action = self.analysis_menu.addAction("改版对比")
        self.eco_action.setToolTip("比较旧版与新版 Gerber / ZIP / RAR")
        self.eco_action.triggered.connect(self._open_revision_compare)
        self.settings_action = self.analysis_menu.addAction("设置")
        self.settings_action.setToolTip("显示与快捷键")
        self.settings_action.triggered.connect(self._open_settings)
        self.help_action = self.analysis_menu.addAction("帮助")
        self.help_action.setToolTip("打开本地帮助文档和意见反馈模板")
        self.help_action.triggered.connect(self._open_help)
        self.analysis_btn.setMenu(self.analysis_menu)
        layout.addWidget(self.analysis_btn)
        layout.addStretch()
        layout.addWidget(self._build_sim_controls(header), 0, Qt.AlignmentFlag.AlignVCenter)
        apply_header_icons(self)  # icon left of the label on every header button
        return header

    def _open_help(self) -> None:
        page = Path(__file__).resolve().with_name("help.html")
        if not page.is_file():
            QMessageBox.warning(self, "帮助", "缺少本地帮助文档，请检查安装是否完整。")
        elif not QDesktopServices.openUrl(QUrl.fromLocalFile(str(page))):
            QMessageBox.information(self, "帮助", "无法打开本地帮助文档，请检查默认浏览器和 HTML 文件关联。")

    def _open_revision_compare(self) -> None:
        from .eco_ui import RevisionDialog
        RevisionDialog(self, self.canvas.board).exec()

    def _sidebar(self) -> QWidget:
        side = QFrame()
        side.setObjectName("sidebar")
        side.setMinimumWidth(224)
        side.setMaximumWidth(390)
        layout = QVBoxLayout(side)
        layout.setContentsMargins(SPACE["sm"], SPACE["md"], SPACE["sm"], SPACE["md"])
        layout.setSpacing(SPACE["sm"])
        self.layer_tree = LayerTree()
        self.layer_tree.setObjectName("layerTree")
        self.layer_tree.setAccessibleName("图层列表")
        self.layer_tree.setHeaderLabels(["图层  /  LAYERS"])
        self.layer_tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.layer_tree.setRootIsDecorated(False)
        self.layer_tree.setUniformRowHeights(True)
        self.layer_tree.setAlternatingRowColors(False)
        self.layer_tree.setMouseTracking(True)
        self.layer_tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.layer_tree.setItemDelegate(LayerRowDelegate(self.layer_tree))
        self.layer_tree.eyeToggled.connect(self._eye_toggled)
        self.layer_tree.itemSelectionChanged.connect(self._sync_layer_selection)
        self.layer_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.layer_tree.customContextMenuRequested.connect(self._layer_context_menu)
        layout.addWidget(self.layer_tree, 1)

        silk_box = QFrame()
        silk_box.setObjectName("layerControls")
        silk_layout = QVBoxLayout(silk_box)
        silk_layout.setContentsMargins(SPACE["sm"], SPACE["sm"], SPACE["sm"], SPACE["sm"])
        silk_layout.setSpacing(SPACE["xs"])
        label_row = QHBoxLayout()
        self.silk_title = QLabel("丝印不透明度")
        self.silk_title.setObjectName("silkTitle")
        self.silk_value = QLabel("100%")
        self.silk_value.setObjectName("silkValue")
        label_row.addWidget(self.silk_title)
        label_row.addStretch()
        label_row.addWidget(self.silk_value)
        silk_layout.addLayout(label_row)
        self.silk_slider = QSlider(Qt.Orientation.Horizontal)
        self.silk_slider.setObjectName("silkSlider")
        self.silk_slider.setAccessibleName("丝印不透明度")
        self.silk_slider.setRange(0, 100)
        self.silk_slider.setValue(100)
        self.silk_slider.setSingleStep(5)
        self.silk_slider.setPageStep(10)
        self.silk_title.setBuddy(self.silk_slider)
        silk_layout.addWidget(self.silk_slider)
        layout.addWidget(silk_box)
        return side

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # the header action row needs the space on narrow windows
        if hasattr(self, "app_subtitle"):
            show_brand = self.width() >= 1100
            self.app_subtitle.setVisible(show_brand)
            self.brand_descriptor.setVisible(show_brand)
        if hasattr(self, "dfm_btn"):
            self.dfm_btn.setVisible(self.width() >= 900)
        if hasattr(self, "sim_controls"):
            self._resize_sim_controls(self.width())

    def open_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "打开 ODB++、Gerber、PcbDoc、钻孔文件或压缩包", "", FILE_FILTER)
        if paths:
            self.load_paths(paths)

    def dragEnterEvent(self, event) -> None:
        """Dropping a folder, a .zip project or loose Gerber files opens them."""
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls()
                 if url.isLocalFile() and url.toLocalFile()]
        if not paths:
            return
        event.acceptProposedAction()
        self.open_paths(paths)

    def open_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "打开 Gerber 或 ODB++ 工程文件夹", remembered_folder())
        if path:
            self.open_paths([Path(path)])

    def load_paths(self, paths: list[str]) -> None:
        self.open_paths([Path(path) for path in paths])

    def open_paths(self, paths: list[Path]) -> None:
        """Load folders, ZIP/RAR archives and loose Gerber files in one go.

        Every folder / archive becomes its own project window when the current
        window already shows one; loose files are combined into a single board.
        """
        boards: list[Board] = []
        loose: list[str] = []
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for path in paths:
                if is_pcbdoc(path):
                    boards.append(load_pcbdoc(path))
                elif not path.is_dir() and is_archive(path):
                    boards.append(load_archive(path))
                elif path.is_file() and path.suffix.lower() in UNSUPPORTED_ARCHIVE_SUFFIXES:
                    raise ArchiveError(
                        f"{path.name}：只支持 ZIP / RAR 和 ODB++Design 工程包，其他格式请先解压后再打开"
                    )
                elif path.is_dir():
                    remember_folder(str(path))
                    boards.append(load_directory(path))
                elif path.is_file() and is_supported(path):
                    loose.append(str(path))
            if loose:
                boards.append(load_files(loose))
        except (OSError, ValueError, ArchiveError) as error:
            QMessageBox.warning(self, "无法打开", str(error))
            return
        finally:
            QApplication.restoreOverrideCursor()

        boards = [board for board in boards if board.layers]
        if not boards:
            QMessageBox.information(self, "没有可识别文件",
                                    "所选内容中没有支持的 Gerber / Excellon 文件。")
            return
        for board in boards:
            self._present_board(board)

    def _present_board(self, board: Board) -> None:
        """Load here when this window is still empty, otherwise open a new window.

        Keeps the previously opened project alive (one window per project).
        """
        if self.board.layers:
            window = create_window(board)
            window.show()
            window.raise_()
            window.activateWindow()
        else:
            self.set_board(board)

    def set_board(self, board: Board) -> None:
        self.board = board
        self.setWindowTitle(f"{APP_NAME} — {board.name}" if board.layers and board.name else APP_NAME)
        assign_display_names(board)
        self.canvas.set_board(board)
        self._sync_view_buttons()
        self.app_subtitle.setToolTip(self.windowTitle())
        self.rotate_btn.setText("旋转")  # canvas.set_board resets the rotation
        self._rotate_hint()
        self.layer_tree.blockSignals(True)
        self.layer_tree.clear()
        for index, layer in enumerate(sort_layers(board.layers)):
            item = QTreeWidgetItem([layer.display_name or layer.name])
            item.setData(0, Qt.ItemDataRole.UserRole, layer)
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
            self._style_layer_item(item, layer)
            self.layer_tree.addTopLevelItem(item)
        self.layer_tree.blockSignals(False)
        self._sync_layer_selection()
        self._sync_silk_availability(self.canvas.view_mode)
        warnings = [f"{layer.name}: {warning}" for layer in board.layers for warning in layer.warnings]
        if warnings:
            self.statusBar().showMessage(f"已加载，{len(warnings)} 条解析提示（详见图元提示）", 12000)
        else:
            self.statusBar().showMessage(f"已加载 {len(board.layers)} 层 · 本地处理完成", 8000)

    def _open_3d_view(self) -> None:
        from .viewer3d import show_viewer
        show_viewer(self,self.board,mask=self.canvas.mask_preset,finish=self.canvas.finish_preset)

    def _open_panel_dialog(self) -> None:
        if not self.board.layers:
            QMessageBox.information(self, "拼板", "请先打开一个 Gerber 工程，再进行拼板设计。")
            return
        PanelizeDialog(self).exec()

    def _toggle_mirror(self) -> None:
        self.canvas.set_mirrored(not self.canvas.mirrored)
        self.mirror_btn.setChecked(self.canvas.mirrored)

    def _rotate_view(self) -> None:
        """Turn the view 90° clockwise; the button label shows the current angle."""
        self.canvas.rotate_view()
        angle = 90 * self.canvas.rotation
        self.rotate_btn.setText("旋转" if not angle else f"旋转 {angle}°")
        self._rotate_hint()

    def _rotate_hint(self):
        angle = 90 * self.canvas.rotation
        self.rotate_btn.setToolTip(f"顺时针旋转 90°（{self.rotate_action.shortcut().toString()}）  当前 {angle}°")

    def _toggle_simulation(self) -> None:
        """Legacy entry (tests / shortcuts): toggle the HQDFM-style simulation."""
        self._set_material_view("sim")

    def _set_material_view(self, mode: str) -> None:
        """Switch between layered / sim / simple; pressing the active one returns to the window's base view."""
        current = self.canvas.view_mode
        target = self.base_view_mode if current == mode else mode
        self.canvas.set_view_mode(target)
        self._sync_view_buttons()

    def _simulation_preset_actions(self, menu, presets, default, key):
        group = QActionGroup(menu)
        group.setExclusive(True)
        actions = {}
        for name, values in presets.items():
            action = menu.addAction(values[0])
            action.setCheckable(True)
            group.addAction(action)
            action.setChecked(name == default)
            action.triggered.connect(
                lambda checked, v=name, k=key: self._set_simulation_material(**{k: v}) if checked else None)
            actions[name] = action
        return actions

    def _set_simulation_material(self, **selection):
        self.canvas.set_sim_material(**selection)
        self._sync_simulation_material_label()
        self._sync_sim_review()

    def _reset_simulation_material(self):
        self.sim_mask_actions["green"].setChecked(True)
        self.sim_finish_actions["enig"].setChecked(True)
        self._set_simulation_material(mask="green", finish="enig")

    def _sync_simulation_material_label(self):
        mask = MASK_PRESETS[self.canvas.mask_preset][0]
        finish = FINISH_PRESETS[self.canvas.finish_preset][0]
        self.sim_material_btn.setToolTip(f"当前：{mask}阻焊 · {finish}。仅模拟外观，不代表板厂工艺。")

    def _sync_view_buttons(self) -> None:
        mode = self.canvas.view_mode
        self.sim_btn.setChecked(mode == "sim")
        show_faces = mode == "sim" and bool(self.board.layers)
        self.sim_controls.setVisible(show_faces)
        self._resize_sim_controls(self.width())
        self.sim_face_switch.setEnabled(show_faces)
        (self.side_btn if self.canvas.sim_side == "bottom" else self.front_btn).setChecked(True)
        self._sync_sim_review()

    def _sync_sim_review(self) -> None:
        """Keep source quality warnings visible while the coordinate status updates."""
        notes = (self.canvas.simulation_notes()
                 if self.board.layers and self.canvas.view_mode in ("sim", "simple") else [])
        if self.canvas.view_mode == "sim" and self.canvas.finish_preset != "enig":
            notes = [note for note in notes if "金色" not in note]
            notes.append("仅在可确认的阻焊开窗与铜层重叠处显示所选表面处理，颜色仅供示意。")
        odb = self.board.preview_only_reason.startswith("ODB++")
        self.sim_review_label.setText("ODB++ 仅预览 · 导入提示" if odb else "仿真待复核")
        if odb and self.board.layers:
            notes = [*self.board.layers[0].warnings, *notes]
        details = "\n".join(notes)
        self.sim_review_label.setToolTip(details)
        self.sim_review_label.setAccessibleDescription(details)
        self.sim_review_label.setVisible(bool(notes))

    def _select_sim_face(self, face: str) -> None:
        if self.canvas.view_mode != "sim" or face == self.canvas.sim_side:
            return
        bottom = face == "bottom"
        # The back face is the board seen from below: turn the board over, i.e.
        # mirror the view; returning to the front face turns it back.
        self.canvas.set_mirrored(bottom)
        self.mirror_btn.setChecked(self.canvas.mirrored)
        self.canvas.set_sim_side(face)
        self._sync_view_buttons()

    def _toggle_measure(self) -> None:
        self.canvas.set_measure_mode(not self.canvas.measure_mode)
        self._sync_measure_ui()

    def _measure_menu_selected(self, kind: str) -> None:
        # selecting the active kind again turns measurement off
        if self.canvas.measure_mode and self.canvas.measure_kind == kind:
            self.canvas.set_measure_mode(False)
        else:
            self.canvas.set_measure_kind(kind)
            self.canvas.set_measure_mode(True)
        self._sync_measure_ui()

    def _sync_measure_ui(self) -> None:
        on = self.canvas.measure_mode
        self.measure_btn.setChecked(on)
        self.clearance_action.setChecked(on and self.canvas.measure_kind=="clearance")
        self.annular_action.setChecked(on and self.canvas.measure_kind=="annular")
        self.point_action.setChecked(on and self.canvas.measure_kind == "point")
        self.edge_action.setChecked(on and self.canvas.measure_kind == "edge")
        self.hole_size_action.setChecked(on and self.canvas.measure_kind == "hole_size")
        self.hole_pitch_action.setChecked(on and self.canvas.measure_kind == "hole_pitch")

    def _eye_toggled(self, layer: Layer) -> None:
        layer.visible = not layer.visible
        for index in range(self.layer_tree.topLevelItemCount()):
            item = self.layer_tree.topLevelItem(index)
            if item.data(0, Qt.ItemDataRole.UserRole) is layer:
                self._style_layer_item(item, layer)
                break
        self.layer_tree.viewport().update()
        self._sync_layer_selection()
        self._canvas_status_changed(self.canvas.view_status())
        self.canvas.update()

    def _layer_context_menu(self, pos: QPoint) -> None:
        if not self.board.layers:
            return
        menu = self._build_layer_menu()
        menu.exec(self.layer_tree.viewport().mapToGlobal(pos))

    def _build_layer_menu(self) -> QMenu:
        """Right-click menu on the layer list (mirrors HQDFM 全部打开/全部关闭)."""
        menu = QMenu(self.layer_tree)
        open_all = menu.addAction("全部打开")
        close_all = menu.addAction("全部关闭")
        open_all.setIcon(self._eye_open)
        close_all.setIcon(self._eye_closed)
        open_all.triggered.connect(lambda: self._set_all_layers_visible(True))
        close_all.triggered.connect(lambda: self._set_all_layers_visible(False))
        return menu

    def _set_all_layers_visible(self, visible: bool) -> None:
        for layer in self.board.layers:
            layer.visible = visible
        self.layer_tree.blockSignals(True)
        for index in range(self.layer_tree.topLevelItemCount()):
            item = self.layer_tree.topLevelItem(index)
            layer = item.data(0, Qt.ItemDataRole.UserRole)
            self._style_layer_item(item, layer)
        self.layer_tree.blockSignals(False)
        self.layer_tree.viewport().update()
        self._sync_layer_selection()
        self._canvas_status_changed(self.canvas.view_status())
        self.canvas.update()

    def clear_board(self) -> None:
        self.set_board(Board())
        self.canvas.fit()

    def _layer_eye_icon(self, layer: Layer):
        canvas_color = LAYER_COLORS.get(layer.kind, "#79a8d8")
        swatch = LAYER_LABEL_SWATCHES.get(layer.kind, canvas_color)
        key = (layer.visible, swatch)
        if key not in self._layer_eyes:
            self._layer_eyes[key] = make_layer_row_icon(layer.visible, self._appearance, swatch)
        return self._layer_eyes[key]

    def _style_layer_item(self, item: QTreeWidgetItem, layer: Layer) -> None:
        item.setIcon(0, self._layer_eye_icon(layer))
        # Keep a semantic visible/hidden role for screen readers. Do not set
        # ItemIsEnabled=False; hidden rows are still inspectable and togglable.
        state = "可见" if layer.visible else "隐藏"
        item.setData(0, Qt.ItemDataRole.AccessibleTextRole, f"{item.text(0)}，{state}")
        if self._appearance == PORCELAIN:
            ink = LIGHT["ink"] if layer.visible else LIGHT["muted"]
        else:
            ink = "#DCE9FC" if layer.visible else "#A6ADB9"
        item.setForeground(0, QColor(ink))
        description = (f"{layer.name} · {layer.kind} · {state}\n"
                       f"{layer.object_count:,} 个图元 · {layer.source or ''}\n"
                       "点左侧图标或按空格切换显隐。侧栏色标仅供识别，画布色不变。")
        item.setData(0, Qt.ItemDataRole.AccessibleDescriptionRole, description)
        item.setToolTip(0, description)

    def _apply_style(self) -> None:
        self.setProperty(APPEARANCE_PROPERTY, self._appearance)
        self.setStyleSheet(workbench_style(self._appearance))
        self.layer_tree.setIconSize(LAYER_ICON_SIZE)
        self._eye_open = make_eye_icon(True, self._appearance)
        self._eye_closed = make_eye_icon(False, self._appearance)
        self._layer_eyes.clear()
        self.layer_tree.blockSignals(True)
        for index in range(self.layer_tree.topLevelItemCount()):
            item = self.layer_tree.topLevelItem(index)
            self._style_layer_item(item, item.data(0, Qt.ItemDataRole.UserRole))
        self.layer_tree.blockSignals(False)
        self.layer_tree.viewport().update()
        refresh_action_icons(self)
        ink = PORCELAIN_ICON if self._appearance == PORCELAIN else ICON_NORMAL
        detail = PORCELAIN_TINT if self._appearance == PORCELAIN else ICE
        for action, glyph in ((self.settings_action, "appearance"),
                              (self.dfm_action, "dfm"), (self.panel_action, "panel"),
                              (self.eco_action, "compare"), (self.help_action, "help")):
            action.setIcon(make_button_icon(glyph, ink, detail_color=detail, appearance=self._appearance))


# Top-level windows are kept here so Qt never garbage-collects a window the
# application no longer holds a reference to (one window per opened project).
_WINDOWS: list["MainWindow"] = []


def create_window(board: Board | None = None) -> "MainWindow":
    """Create a registered main window, optionally already showing ``board``."""
    window = MainWindow()
    # closing a project window must free its geometry caches, not merely hide it
    window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
    _WINDOWS.append(window)

    def _forget(*_args: object) -> None:
        if window in _WINDOWS:
            _WINDOWS.remove(window)

    window.destroyed.connect(_forget)
    if board is not None:
        window.set_board(board)
    return window
