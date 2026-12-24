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

PORCELAIN_INK = "#253857"
PORCELAIN_PRIMARY_INK = "#FFFFFF"
PORCELAIN_ICON = "#304878"
PORCELAIN_TINT = "#3566D3"
PORCELAIN_STATE_INK = "#173F96"
PORCELAIN_ICON_DISABLED = "#697890"
PORCELAIN_ALERT = (
    "background: #FFF3DD; color: #785017; "
    "border: 1px solid #F0D4A4; border-left: 3px solid #CF8B36;"
)

# The same physical controls and bindings have a second visual skin. Samples
# shown in Gerber/Excellon, simulation and panel exported geometry never use it.
PORCELAIN_STYLE = """
QMainWindow, QWidget {
    background: #F1F4FB; color: #253857;
    font-family: 'Segoe UI', 'Microsoft YaHei UI'; font-size: 13px;
}
QLabel, QCheckBox { background: transparent; }
QToolTip { background: #FFFFFF; color: #263750; border: 1px solid #BBCBE7; padding: 6px 8px; }
#header { background: #FAFBFF; }
#simFaceCorner { background: transparent; }
#simFaceSwitch { background: #F2F6FF; border: 1px solid #B7C8EA; border-radius: 12px; }
#appSubtitle { font-size: 22px; font-weight: 700; color: #16264F; }
#brandDescriptor { font-family: 'Consolas', 'Segoe UI'; font-size: 10px; color: #43608F; }
#toolDivider { background: #D7DFF0; }
#openChoices { min-width: 26px; max-width: 26px; padding-left: 2px; padding-right: 2px; }
#sidebar {
    background: qlineargradient(x1:0,y1:0,x2:.98,y2:1,stop:0 #F8FAFF,stop:.68 #F3F5FE,stop:1 #E9EEFC);
    border-right: 1px solid #D7E0F0;
}
#projectName { font-size: 16px; font-weight: 700; color: #1A2E55; padding: 0 0 5px; }
#projectKicker, #sectionTag { font-family: 'Consolas', 'Segoe UI'; font-size: 10px; font-weight: 600; }
#projectKicker { border-left: 2px solid #8C6DDE; padding-left: 7px; color: #4C4F88; }
#sectionTag { background: #E8E6FA; color: #52458F; border-radius: 7px; padding: 4px 9px; }
#sectionTitle { font-size: 18px; font-weight: 700; color: #1E315A; padding-left: 10px; border-left: 3px solid #5475D8; }
#muted, .muted { font-size: 11px; color: #4D5E7A; }
#version { font-size: 10px; color: #465E84; padding-top: 6px; border-top: 1px solid #D3DCF0; }
#panelMetrics {
    background: qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #E4EEFF,stop:1 #EEEAFB);
    color: #254877; padding: 8px 10px; border: 1px solid #CDD9F3;
    border-left: 3px solid #557ADE; border-radius: 7px; font-weight: 600;
}
#panelStatus {
    background: #F8FAFF; color: #354D71; padding: 6px 9px;
    border: 1px solid #CFDAEB; border-radius: 7px;
}
#simReviewLabel {
    background: #FFF3DD; color: #785017; border: 1px solid #E7C795;
    border-left: 3px solid #CF8B36; border-radius: 6px; font-weight: 600; padding: 3px 8px;
}
QPushButton {
    background: #FBFCFF; color: #273B60; border: 1px solid #C4D2EC;
    border-radius: 9px; padding: 7px 11px;
}
QPushButton:hover { background: #E7EEFF; border-color: #94AEF6; }
QPushButton:focus { border-color: #6374D8; }
QPushButton:disabled { color: #697890; background: #EFF2F8; border-color: #DCE3EF; }
QPushButton#statusBtn { padding: 2px 10px; font-size: 12px; }
QPushButton::menu-indicator { image: none; width: 0; }
QTreeWidget, QListWidget { background: #FFFFFF; border: 1px solid #CFD9ED; border-radius: 10px; padding: 3px; outline: none; }
QTreeWidget::item { height: 29px; padding-left: 4px; border-bottom: 1px solid #EDF1F9; border-radius: 3px; }
QTreeWidget::item:hover, QListWidget::item:hover { background: #F3F6FF; }
QTreeWidget::item:selected, QListWidget::item:selected { background: #E0EAFF; color: #203F83; }
QTreeWidget:focus, QListWidget:focus { border-color: #829BE4; }
QHeaderView::section {
    background: #ECF2FE; color: #375381; padding: 7px 6px; border: none;
    border-bottom: 1px solid #D7E2F9; font-size: 12px; font-weight: 600;
}
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: #B3C5E4; border-radius: 3px; min-height: 28px; }
QScrollBar::handle:vertical:hover { background: #889FCF; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: #B3C5E4; border-radius: 3px; min-width: 28px; }
QScrollBar::handle:horizontal:hover { background: #889FCF; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: transparent; }
#inspectionStrip { background: #EEF3FD; border-top: 1px solid #CDDBF0; }
#inspectionXY { color: #233A66; font-family: 'Consolas', 'Microsoft YaHei UI'; font-size: 13px; }
#inspectionZoom, #inspectionView { color: #284581; font-size: 12px; font-weight: 600; }
#inspectionValue { color: #3A5178; font-size: 12px; }
#inspectionDivider { background: #CCD9ED; }
#layerControls { background: #FBFCFF; border: 1px solid #D2DDEF; border-radius: 9px; }
#silkTitle { color: #2D4269; font-size: 12px; }
#silkValue { color: #354FB3; font-size: 12px; font-weight: 600; }
#silkTitle:disabled, #silkValue:disabled { color: #647188; }
#silkSlider::groove:horizontal { background: #D8E2F5; height: 5px; border-radius: 2px; }
#silkSlider::sub-page:horizontal { background: #738BED; border-radius: 2px; }
#silkSlider::handle:horizontal { background: #FFFFFF; width: 13px; border: 1px solid #6380D7; margin: -5px 0; border-radius: 6px; }
#silkSlider::handle:horizontal:focus { border: 2px solid #4866D4; background: #E0E8FF; }
#silkSlider::sub-page:horizontal:disabled { background: #9EADCA; }
#silkSlider::handle:horizontal:disabled { background: #E4E8F0; border-color: #A8B5CB; }

QStatusBar {
    background: #F7F9FF; color: #3D5479; border-top: 1px solid #D1DDEF;
    padding: 3px 12px; font-size: 12px;
}
QStatusBar::item { border: none; }
QSplitter::handle { background: #CEDAF0; }
QSplitter::handle:hover { background: #7E9DDB; }
QMenu { background: #FCFDFF; border: 1px solid #BECCEA; border-radius: 8px; padding: 5px; }
QMenu::item { padding: 7px 30px 7px 18px; border-radius: 5px; color: #223553; }
QMenu::item:selected { background: #E5EDFF; }
QMenu::item:checked { color: #304DB0; font-weight: 600; }
QMenu::item:disabled { color: #667895; }
QMenu::separator { height: 1px; background: #D9E3F3; margin: 5px 8px; }
QLineEdit, QComboBox, QAbstractSpinBox {
    background: #FFFFFF; color: #233853; border: 1px solid #BECDE6; border-radius: 6px;
    padding: 4px 6px; selection-background-color: #3868CB; selection-color: #FFFFFF;
}
QLineEdit { padding: 8px 10px; }
QLineEdit:hover, QComboBox:hover, QAbstractSpinBox:hover { border-color: #8EA6D7; }
QLineEdit:focus, QComboBox:focus, QAbstractSpinBox:focus { border-color: #5474D8; }
QLineEdit[readonly="true"] { color: #2F5085; background: #EBF1FC; border-color: #D5E0F4; }
QAbstractSpinBox QLineEdit { background: transparent; border: none; padding: 0 4px; }
QComboBox QAbstractItemView { background: #FBFCFF; color: #233853; selection-background-color: #3868CB; selection-color: white; }
QLineEdit:disabled, QLineEdit[readonly="true"]:disabled, QComboBox:disabled, QAbstractSpinBox:disabled {
    color: #646F83; background: #EEF2F8; border-color: #DBE3EF;
}
QCheckBox { spacing: 6px; }
QCheckBox:disabled { color: #646F83; }
QCheckBox:focus { color: #254BAC; }
QCheckBox::indicator { width: 12px; height: 12px; border: 1px solid #99AFD1; border-radius: 3px; background: #FFFFFF; }
QCheckBox::indicator:hover { border-color: #597CE2; background: #EFF4FF; }
QCheckBox::indicator:checked { image: url(:/cybercam/check.png); background: #355DBF; border-color: #315CC0; }
QCheckBox::indicator:disabled { background: #DCE3EE; border-color: #BECADC; }
QCheckBox::indicator:checked:disabled { background: #8595B1; }
QComboBox::drop-down {
    width: 21px; background: #3B5EA6; border-left: 1px solid #385996;
    border-top-right-radius: 5px; border-bottom-right-radius: 5px;
}
QComboBox::down-arrow, QAbstractSpinBox::down-arrow {
    image: url(:/cybercam/down.png); width: 10px; height: 10px;
}
QAbstractSpinBox::up-arrow { image: url(:/cybercam/up.png); width: 10px; height: 10px; }
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {
    background: #466BAA; width: 17px; border-left: 1px solid #4264A1;
}
QAbstractSpinBox::up-button {
    subcontrol-origin: border; subcontrol-position: top right;
    border-top-right-radius: 5px; border-bottom: 1px solid #3E5E96;
}
QAbstractSpinBox::down-button {
    subcontrol-origin: border; subcontrol-position: bottom right; border-bottom-right-radius: 5px;
}
QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover,
QComboBox::drop-down:hover { background: #355896; }
QAbstractSpinBox::up-button:pressed, QAbstractSpinBox::down-button:pressed { background: #254889; }
QAbstractSpinBox::up-button:disabled, QAbstractSpinBox::down-button:disabled,
QComboBox::drop-down:disabled { background: #7787A4; border-color: #74829D; }
QGroupBox {
    font-weight: 600; border: 1px solid #D1DCEE; border-radius: 12px;
    margin-top: 10px; padding: 10px 8px 8px 8px; background: #FBFCFF;
}
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 6px; color: #354D8C; }
QScrollArea { background: transparent; }
QDialogButtonBox QPushButton { min-width: 76px; }
"""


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
