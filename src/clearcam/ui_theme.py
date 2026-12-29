"""WaveCAM chrome palette, independent of Gerber and preview colours."""

from string import Template

ICON_NORMAL = "#D8EBFF"
ICON_ACTIVE = "#F4FFFF"
ICON_PRIMARY = "#082534"
ICON_DISABLED = "#8296B3"
ICE = "#5AF4FF"
PINK = "#FF57CC"
MINT = "#8FFEEC"
VIOLET = "#FFC0FB"
PAD = "#FF63D6"
WARNING_FG = "#FFD38A"
WARNING_BG = "#322039"
PANEL_ALERT = (f"background: {WARNING_BG}; color: {WARNING_FG}; "
               "border: 1px solid #77466B; border-left: 3px solid #F0A75F;")


WORKBENCH_STYLE = Template("""
QMainWindow, QWidget {
    background: #0B1123; color: $ink;
    font-family: 'Segoe UI', 'Microsoft YaHei UI'; font-size: 13px;
}
QLabel, QCheckBox { background: transparent; }
QToolTip { background: #202F45; color: #F0F7FF; border: 1px solid #526F90; padding: 5px 8px; }
#header { background: #10162B; }
#simFaceCorner { background: transparent; }
#simFaceSwitch { background: #111A32; border: 1px solid #46718C; border-radius: 7px; }
#appSubtitle { font-size: 22px; font-weight: 700; color: #EBFFFF; }
#brandDescriptor { font-family: 'Consolas', 'Segoe UI'; font-size: 10px; color: #8BD4EC; }
#projectKicker, #sectionTag {
    font-family: 'Consolas', 'Segoe UI'; font-size: 10px; font-weight: 600; color: #8BC8E3;
}
#projectKicker { border-left: 2px solid $pink; padding-left: 6px; }
#sectionTag { background: #19162F; color: #F3B8ED; border-left: 2px solid $pink; padding: 4px 8px; }
#toolDivider { background: #384363; }
#openChoices { min-width: 26px; max-width: 26px; padding-left: 2px; padding-right: 2px; }

/* Fallback for system/dialog-owned widgets. CyberButton paints its bevel and
   interaction states natively without changing QPushButton geometry or events. */
QPushButton {
    background: #202F44; border: 1px solid #3A506B; border-radius: 2px;
    padding: 7px 11px; color: $ink;
}
QPushButton:hover { background: #253358; border-color: #698FB8; color: white; }
QPushButton:pressed { background: #16253B; border-color: $ice; }
QPushButton:focus { border-color: #C1E2FF; }
QPushButton:disabled { background: #151D31; color: $disabled; border-color: #28334E; }
QPushButton#statusBtn { padding: 2px 10px; font-size: 12px; border-radius: 5px; }
QPushButton#statusBtn:checked { padding-bottom: 0; }
QPushButton::menu-indicator { image: none; width: 0; }

#sidebar {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #121A32,stop:.52 #0D152B,stop:1 #11142D);
    border-right: 1px solid #344165;
}
#projectName { font-size: 16px; font-weight: 650; color: #F0F9FF; padding: 0 0 5px; }
#sectionTitle { font-size: 18px; font-weight: 700; color: #EAFFFF; padding-left: 10px; border-left: 3px solid $ice; }
.muted, #muted { color: #AEC0D7; font-size: 11px; }
#version { color: #99BDD6; font-size: 10px; padding-top: 5px; border-top: 1px solid #31436A; }
#panelMetrics { background: #122B3D; color: #C4F8FF; padding: 8px 10px; border: 1px solid #254C68; border-left: 3px solid $ice; font-weight: 600; }
#panelStatus { background: #141C34; color: #C8D8EB; padding: 6px 9px; border: 1px solid #354368; border-left: 3px solid #596EAC; }
#simReviewLabel {
    color: $warning; background: $amber; border: 1px solid #77466B; border-left: 3px solid #F0A75F;
    font-weight: 600; padding: 3px 8px;
}

QTreeWidget, QListWidget {
    background: #0A1225; border: 1px solid #33466C;
    padding: 3px; outline: none;
}
QTreeWidget::item { height: 29px; padding-left: 4px; border-bottom: 1px solid #202945; }
QTreeWidget::item:hover, QListWidget::item:hover { background: #22244A; }
QTreeWidget::item:selected, QListWidget::item:selected { background: #1B3B52; color: #F3F9FF; }
QTreeWidget:focus, QListWidget:focus { border-color: #668CC1; }
QHeaderView::section {
    background: #18223C; border: none; border-bottom: 1px solid #35627C;
    color: #CCDEF6; padding: 7px 6px; font-size: 12px; font-weight: 600;
}
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: #425A76; border-radius: 3px; min-height: 28px; }
QScrollBar::handle:vertical:hover { background: #6386B1; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: #425A76; border-radius: 3px; min-width: 28px; }
QScrollBar::handle:horizontal:hover { background: #6386B1; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: transparent; }

#inspectionStrip { background: #101B33; border-top: 1px solid #435A80; }
#inspectionXY { color: #D6F4FF; font-family: 'Consolas', 'Microsoft YaHei UI'; font-size: 13px; }
#inspectionZoom, #inspectionView { color: #D0E8FD; font-size: 12px; font-weight: 600; }
#inspectionValue { color: #B9CDE9; font-size: 12px; }
#inspectionDivider { background: #334768; }
#layerControls { background: #141F36; border: 1px solid #304664; }
#silkTitle { color: #C9E2FA; font-size: 12px; }
#silkValue { color: #A3DAF6; font-size: 12px; font-weight: 600; }
#silkTitle:disabled, #silkValue:disabled { color: #93A0B9; }
#silkSlider::groove:horizontal { background: #354B69; height: 5px; border-radius: 2px; }
#silkSlider::sub-page:horizontal { background: #60D7ED; border-radius: 2px; }
#silkSlider::handle:horizontal { background: #D6FAFF; width: 13px; border: 1px solid #488DA7; margin: -5px 0; border-radius: 6px; }
#silkSlider::handle:horizontal:focus { border: 2px solid #9DF5FF; background: #56BBD5; }
#silkSlider::sub-page:horizontal:disabled { background: #657287; }
#silkSlider::handle:horizontal:disabled { background: #8490A7; border-color: #52617B; }

QStatusBar { background: #10192E; color: #B6D7EB; border-top: 1px solid #3E6A83; padding: 3px 12px; font-size: 12px; }
QStatusBar::item { border: none; }
QSplitter::handle { background: #2D4059; }
QSplitter::handle:hover { background: #6492C8; }
QMenu { background: #161C34; border: 1px solid #50778A; border-top: 2px solid $ice; padding: 5px; }
QMenu::item { padding: 7px 30px 7px 18px; color: $ink; }
QMenu::item:selected { background: #302758; }
QMenu::item:checked { color: $mint; font-weight: 600; }
QMenu::item:disabled { color: $disabled; }
QMenu::separator { height: 1px; background: #354B68; margin: 5px 8px; }

QLineEdit, QComboBox, QAbstractSpinBox {
    background: #0A1428; color: #EBF8FF; border: 1px solid #3C4F77; border-radius: 2px;
    padding: 4px 6px; selection-background-color: #3F3271; selection-color: white;
}
QLineEdit { padding: 8px 10px; }
QLineEdit:hover, QComboBox:hover, QAbstractSpinBox:hover { border-color: #668FC0; }
QLineEdit:focus, QComboBox:focus, QAbstractSpinBox:focus { border-color: $ice; }
QLineEdit[readonly="true"] { color: #BCEFFF; background: #12263E; border-color: #2E4C6D; }
QAbstractSpinBox QLineEdit { background: transparent; border: none; padding: 0 3px; }
QComboBox QAbstractItemView { background: #151E35; color: $ink; selection-background-color: #392959; selection-color: white; }
QLineEdit:disabled, QLineEdit[readonly="true"]:disabled, QComboBox:disabled, QAbstractSpinBox:disabled {
    color: #8D9FBA; background: #162131; border-color: #293951;
}
QCheckBox:disabled { color: #8D9FBA; }
QCheckBox:focus { color: $ice; }

QCheckBox { spacing: 6px; }
QCheckBox::indicator {
    width: 12px; height: 12px; border: 1px solid #719DAE;
    border-radius: 3px; background: #101A29;
}
QCheckBox::indicator:hover { border-color: $ice; background: #203B5E; }
QCheckBox::indicator:checked {
    image: url(:/cybercam/check.png); background: #14647A; border-color: $ice;
}
QCheckBox::indicator:disabled { border-color: #45576F; background: #25334A; }
QComboBox::drop-down {
    width: 21px; background: #1B3451; border-left: 1px solid #405776;
    border-top-right-radius: 4px; border-bottom-right-radius: 4px;
}
QComboBox::down-arrow, QAbstractSpinBox::down-arrow {
    image: url(:/cybercam/down.png); width: 10px; height: 10px;
}
QAbstractSpinBox::up-arrow {
    image: url(:/cybercam/up.png); width: 10px; height: 10px;
}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {
    background: #1B3451; width: 17px; border-left: 1px solid #405776;
}
QAbstractSpinBox::up-button {
    subcontrol-origin: border; subcontrol-position: top right;
    border-top-right-radius: 4px; border-bottom: 1px solid #1A2A42;
}
QAbstractSpinBox::down-button {
    subcontrol-origin: border; subcontrol-position: bottom right;
    border-bottom-right-radius: 4px;
}
QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover,
QComboBox::drop-down:hover { background: #295379; }
QAbstractSpinBox::up-button:pressed, QAbstractSpinBox::down-button:pressed { background: #235C78; }
QAbstractSpinBox::up-button:disabled, QAbstractSpinBox::down-button:disabled,
QComboBox::drop-down:disabled { background: #1C2B40; border-color: #283C54; }
QGroupBox {
    font-weight: 600; border: 1px solid #33466C; border-left: 2px solid #308299;
    margin-top: 10px; padding: 10px 8px 8px 8px; background: #10192F;
}
QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 5px; color: #B3F1FF; }
QScrollArea { background: transparent; }
QDialogButtonBox QPushButton { min-width: 76px; }
""").substitute(
    ink=ICON_NORMAL, ice=ICE, mint=MINT, disabled=ICON_DISABLED,
    warning=WARNING_FG, amber=WARNING_BG, pink=PINK,
)


# This is the workbench appearance, never the black/white PCB viewer option.
CYBER = "cyberpunk"
PORCELAIN = "porcelain"
DEFAULT_APPEARANCE = PORCELAIN
APPEARANCE_KEY = "appearance/workbench"
APPEARANCE_PROPERTY = "camAppearance"
APPEARANCES = {PORCELAIN: "瓷白流线", CYBER: "赛博朋克"}

# Fluent-inspired project tokens; geometry colours are not UI colours.
SPACE = dict(xs=4, sm=8, md=12, lg=16, xl=24, xxl=32)
LIGHT = dict(
    bg="#F3F5F7", surface="#FFFFFF", panel="#F8F9FB", ink="#233247",
    muted="#526174", border="#D5DCE5", divider="#E8EDF2",
    primary="#185ABD", primary_hover="#144C9F", primary_pressed="#123D80",
    accent="#EDF4FF", accent_border="#AAC5EE", focus="#174F9B",
    hover="#F0F4F9", selected="#DCEBFF", disabled="#758194",
    disabled_bg="#EFF1F4", header="#F0F3F7", danger="#A4262C",
    warning="#8B5200", success="#176849", muted_status="#526174",
)
PORCELAIN_INK = LIGHT["ink"]
PORCELAIN_PRIMARY_INK = "#FFFFFF"
PORCELAIN_ICON = LIGHT["ink"]
PORCELAIN_TINT = LIGHT["primary"]
PORCELAIN_STATE_INK = LIGHT["focus"]
PORCELAIN_ICON_DISABLED = LIGHT["disabled"]
PORCELAIN_ALERT = (
    "background: #FFF3DD; color: #785017; "
    "border: 1px solid #F0D4A4; border-left: 3px solid #CF8B36;"
)

# The same physical controls and bindings have a second visual skin. Samples
# shown in Gerber/Excellon, simulation and panel exported geometry never use it.
PORCELAIN_STYLE = Template('''
QMainWindow, QWidget {
    background: $bg; color: $ink;
    font-family: 'Segoe UI', 'Microsoft YaHei UI'; font-size: 14px;
}
QLabel, QCheckBox { background: transparent; }
QToolTip { background: $surface; color: $ink; border: 1px solid $border; padding: 8px; }
#header { background: $surface; }
#simFaceCorner { background: transparent; }
#simFaceSwitch { background: $panel; border: 1px solid $border; border-radius: 6px; }
#appSubtitle { font-size: 20px; font-weight: 700; color: $ink; }
#brandDescriptor { font-family: 'Consolas', 'Segoe UI'; font-size: 11px; color: $muted; }
#toolDivider { background: $border; }
#openChoices { min-width: 26px; max-width: 26px; padding-left: 2px; padding-right: 2px; }
#sidebar { background: $panel; border-right: 1px solid $border; }
#projectName { font-size: 16px; font-weight: 700; color: $ink; padding-bottom: 4px; }
#projectKicker, #sectionTag { font-size: 12px; font-weight: 600; color: $muted; }
#sectionTag { background: $accent; color: $focus; border-radius: 4px; padding: 4px 8px; }
#sectionTitle { font-size: 16px; font-weight: 700; color: $ink; padding-left: 8px; border-left: 3px solid $primary; }
#muted, .muted { font-size: 12px; color: $muted; }
#version { font-size: 11px; color: $muted; padding-top: 4px; border-top: 1px solid $border; }
#panelMetrics { background: $accent; color: $focus; padding: 8px; border: 1px solid $accent_border; border-radius: 4px; font-weight: 600; }
#panelStatus { background: $surface; color: $ink; padding: 8px; border: 1px solid $border; border-radius: 4px; }
#simReviewLabel { background: #FFF4E0; color: $warning; border: 1px solid #E7C795; border-left: 3px solid #CF8B36; font-weight: 600; padding: 4px 8px; }
QPushButton { background: $surface; color: $ink; border: 1px solid $border; border-radius: 4px; padding: 6px 12px; }
QPushButton:hover { background: $hover; border-color: $accent_border; }
QPushButton:pressed, QPushButton:checked { background: $accent; color: $focus; }
QPushButton:focus { border: 1px solid $focus; }
QPushButton:disabled { color: $disabled; background: $disabled_bg; border-color: $border; }
QPushButton#statusBtn { padding: 4px 8px; font-size: 12px; }
QPushButton::menu-indicator { image: none; width: 0; }
QTreeWidget, QListWidget { background: $surface; border: 1px solid $border; border-radius: 4px; padding: 2px; outline: none; }
QTreeWidget::item { height: 32px; padding-left: 4px; border-bottom: 1px solid $divider; }
QTreeWidget::item:hover, QListWidget::item:hover { background: $hover; }
QTreeWidget::item:selected, QListWidget::item:selected { background: $selected; color: $focus; }
QTreeWidget:focus, QListWidget:focus { border-color: $focus; }
QHeaderView::section { background: $header; color: $ink; padding: 8px; border: none; border-bottom: 1px solid $border; font-size: 12px; font-weight: 600; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: #B6C1CF; border-radius: 3px; min-height: 28px; }
QScrollBar::handle:vertical:hover { background: #8595AA; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: #B6C1CF; border-radius: 3px; min-width: 28px; }
QScrollBar::handle:horizontal:hover { background: #8595AA; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: transparent; }
#inspectionStrip { background: $panel; border-top: 1px solid $border; }
#inspectionXY { color: $ink; font-family: 'Consolas', 'Microsoft YaHei UI'; font-size: 13px; }
#inspectionZoom, #inspectionView { color: $ink; font-size: 12px; font-weight: 600; }
#inspectionValue { color: $muted; font-size: 12px; }
#inspectionDivider { background: $border; }
#layerControls { background: $surface; border: 1px solid $border; border-radius: 4px; }
#silkTitle { color: $ink; font-size: 12px; }
#silkValue { color: $primary; font-size: 12px; font-weight: 600; }
#silkTitle:disabled, #silkValue:disabled { color: $disabled; }
#silkSlider::groove:horizontal { background: $border; height: 4px; border-radius: 2px; }
#silkSlider::sub-page:horizontal { background: $primary; border-radius: 2px; }
#silkSlider::handle:horizontal { background: $surface; width: 14px; border: 1px solid $primary; margin: -5px 0; border-radius: 7px; }
#silkSlider::handle:horizontal:focus { border: 2px solid $focus; background: $accent; }
#silkSlider::sub-page:horizontal:disabled { background: #A8B5C5; }
#silkSlider::handle:horizontal:disabled { background: $disabled_bg; border-color: $border; }
QStatusBar { background: $surface; color: $muted; border-top: 1px solid $border; padding: 4px 12px; font-size: 12px; }
QStatusBar::item { border: none; }
QSplitter::handle { background: $border; }
QSplitter::handle:hover { background: $accent_border; }
QMenu { background: $surface; border: 1px solid $border; border-radius: 4px; padding: 4px; }
QMenu::item { padding: 8px 24px 8px 16px; border-radius: 3px; color: $ink; }
QMenu::item:selected { background: $accent; }
QMenu::item:checked { color: $focus; font-weight: 600; }
QMenu::item:disabled { color: $disabled; }
QMenu::separator { height: 1px; background: $divider; margin: 4px 8px; }
QLineEdit, QComboBox, QAbstractSpinBox { background: $surface; color: $ink; border: 1px solid $border; border-radius: 4px; padding: 4px 8px; selection-background-color: $primary; selection-color: white; }
QLineEdit { padding: 8px; }
QLineEdit:hover, QComboBox:hover, QAbstractSpinBox:hover { border-color: $accent_border; }
QLineEdit:focus, QComboBox:focus, QAbstractSpinBox:focus { border-color: $focus; }
QLineEdit[readonly="true"] { color: $ink; background: $panel; border-color: $border; }
QAbstractSpinBox QLineEdit { background: transparent; border: none; padding: 0 4px; }
QComboBox QAbstractItemView { background: $surface; color: $ink; selection-background-color: $primary; selection-color: white; }
QLineEdit:disabled, QLineEdit[readonly="true"]:disabled, QComboBox:disabled, QAbstractSpinBox:disabled { color: $disabled; background: $disabled_bg; border-color: $border; }
QCheckBox { spacing: 8px; }
QCheckBox:disabled { color: $disabled; }
QCheckBox:focus { color: $focus; }
QCheckBox::indicator { width: 14px; height: 14px; border: 1px solid #8B99AC; border-radius: 3px; background: $surface; }
QCheckBox::indicator:hover { border-color: $primary; background: $accent; }
QCheckBox::indicator:checked { image: url(:/cybercam/check.png); background: $primary; border-color: $primary; }
QCheckBox::indicator:disabled { background: $disabled_bg; border-color: $border; }
QCheckBox::indicator:checked:disabled { background: $disabled; }
QComboBox::drop-down { width: 20px; background: $primary; border-top-right-radius: 4px; border-bottom-right-radius: 4px; }
QComboBox::down-arrow, QAbstractSpinBox::down-arrow { image: url(:/cybercam/down.png); width: 10px; height: 10px; }
QAbstractSpinBox::up-arrow { image: url(:/cybercam/up.png); width: 10px; height: 10px; }
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button { background: $primary; width: 16px; }
QAbstractSpinBox::up-button { subcontrol-origin: border; subcontrol-position: top right; border-top-right-radius: 4px; border-bottom: 1px solid $primary_hover; }
QAbstractSpinBox::down-button { subcontrol-origin: border; subcontrol-position: bottom right; border-bottom-right-radius: 4px; }
QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover, QComboBox::drop-down:hover { background: $primary_hover; }
QAbstractSpinBox::up-button:disabled, QAbstractSpinBox::down-button:disabled, QComboBox::drop-down:disabled { background: $disabled; }
QGroupBox { font-weight: 600; border: 1px solid $border; border-radius: 4px; margin-top: 12px; padding: 12px 8px 8px; background: $surface; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 4px; color: $ink; }
QScrollArea { background: transparent; }
QDialogButtonBox QPushButton { min-width: 76px; }
''').substitute(**LIGHT)


def appearance_for(widget):
    """Find the selected appearance through Qt parents, not the PCB canvas."""
    while widget is not None:
        name = widget.property(APPEARANCE_PROPERTY)
        if name in APPEARANCES:
            return name
        widget = widget.parentWidget()
    return DEFAULT_APPEARANCE


def workbench_style(appearance):
    return PORCELAIN_STYLE if appearance == PORCELAIN else WORKBENCH_STYLE


def panel_alert(appearance):
    return PORCELAIN_ALERT if appearance == PORCELAIN else PANEL_ALERT
