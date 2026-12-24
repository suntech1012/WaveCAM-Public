"""Dialog-local review presentation. No manufacturing decisions."""
from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget, QPushButton, QLabel, QHBoxLayout
from .dfm import BASE, NAMES
from .dfm_batch_ai import RISK, NEEDS_HUMAN

METRICS = (("measured","实测项","#1759b1"),("risks","风险 / 问题","#c03732"),
           ("review","待复核","#985706"),("unset","未配置","#526481"),
           ("ok","范围内通过","#087251"),("na","不适用","#576882"))
PCB = {NAMES[k] for k in BASE | {"copper_gap","mask_bridge","layer_ring"}}


def category(name, hint=""):
    if name in PCB:
        return "pcb"
    text = (hint+" "+name).upper()
    for key, words in (
        ("test",("ICT","测试点","针床","飞针")),
        ("post",("分板","涂覆","返修","后加工","V-CUT")),
        ("dip",("DIP","波峰","插件","插装")),
        ("smt",("SMT","贴装","本体","坐标核对","PCBA 识别","BOM")),
        ("pcb",("PCB ","板框","铜箔","孔环","阻焊"))):
        if any(word in text for word in words):
            return key
    return "other"


def bucket(display):
    _,_,state,ai,manual,_ = display
    if manual=="人工确认不符合" or ai==RISK or state in (
            "问题","异常","几何异常","提示","警示","风险候选","风险提示"):
        return "risks"
    if manual=="不适用" or state=="不适用":
        return "na"
    if manual=="人工确认符合":
        return "ok"
    if ai in NEEDS_HUMAN:
        return "review"
    if state=="未配置":
        return "unset"
    if state in ("范围内未见异常","达到名义阈值","通过","符合"):
        return "ok"
    return "review"


class BoardMark(QWidget):
    def __init__(self, size):
        super().__init__()
        self.setFixedSize(size,size)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(self.width()/100,self.height()/100)
        for y,fill in ((33,"#2167b2"),(19,"#75bafc"),(5,"#e5f1ff")):
            p.setPen(QPen(QColor("#418dde"),2))
            p.setBrush(QColor(fill))
            p.drawPolygon(QPolygonF([QPointF(x,y+v) for x,v in
                            ((4,29),(50,3),(96,29),(50,55))]))
        p.setPen(QPen(QColor("#1956a1"),3))
        for a,b,c,d in ((25,33,43,23),(43,23,54,29),(54,29,70,20),(43,43,65,31)):
            p.drawLine(a,b,c,d)
        p.setBrush(QColor("white"))
        for x,y in ((25,33),(70,20),(43,43),(65,31)):
            p.drawEllipse(QPointF(x,y),3,3)
        p.end()


class Metric(QPushButton):
    def __init__(self,key,title,color):
        super().__init__()
        self.setObjectName("metric_"+key)
        self.setProperty("metric", True)
        self.setAutoDefault(False)
        self.setAccessibleName(title)
        box = QHBoxLayout(self)
        box.setContentsMargins(12,6,12,6)
        box.setSpacing(5)
        self.caption = QLabel(title)
        self.count = QLabel("—")
        self.count.setStyleSheet(f"font-size:22px;font-weight:bold;color:{color};")
        for label in (self.caption,self.count):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            box.addWidget(label)
        self.caption.setStyleSheet("color:#405674;font-weight:600;")
        box.insertStretch(1)

    def sizeHint(self):
        return self.layout().sizeHint()


STYLE = """
QDialog#dfmReview, QWidget#reviewBody, QScrollArea { background:#eff3f9; }
QWidget { color:#203652; font-family:"Microsoft YaHei UI","Segoe UI"; }
QLabel,QCheckBox { background:transparent; }
QFrame#banner { background:#102947; border:none; }
#banner QLabel,#banner QCheckBox { color:#d3e4fa; }
#banner #headline { color:white; font-size:21px; font-weight:bold; }
#banner #dfmSummary { color:#a8d7ff; font-weight:600; }
QPushButton,QComboBox { background:white; border:1px solid #cad5e3; border-radius:5px;
 padding:6px 11px; color:#243f60; }
QPushButton:hover,QComboBox:hover { background:#eef6ff; border-color:#5794db; }
QPushButton:focus,QComboBox:focus { border-color:#2b75d3; }
QPushButton:checked { background:#dfedff; color:#144d93; }
QPushButton:disabled { background:#edf1f7; color:#8494aa; border-color:#dbe3ee; }
QPushButton#dfmStart { background:#1769df; color:white; font-weight:bold; padding:9px 25px;
 border:1px solid #529cff; font-size:15px; }
QPushButton#dfmStart:hover { background:#267df6; }
QPushButton#dfmStart:disabled { background:#456889; }
QPushButton#closeReview { background:#1d395a; color:white; border-color:#45617e; }
QPushButton[metric="true"] { border-radius:6px; padding:0; }
QPushButton[metric="true"]:checked { border:2px solid #2a6ed0; background:#edf5ff; }
QComboBox { padding-right:20px; }
QComboBox QAbstractItemView { background:white;color:#203652;selection-background-color:#deebff;selection-color:#184b99; }
QFrame#tools, QFrame#emptyBox { background:white; border:1px solid #d6dfeb; border-radius:6px; }
QLabel#ready { color:#365779; font-weight:600; }
QLabel#emptyTitle { color:#163b68; font-weight:bold; font-size:20px; }
QLabel#emptyHint, QLabel#filterCount { color:#566f90; }
QTabBar::tab { background:transparent; padding:8px 12px; color:#465c79; border-bottom:3px solid transparent; }
QTabBar::tab:selected { font-weight:bold; color:#175dc0; border-bottom-color:#176be5; }
QTabBar::tab:hover { background:#e1ebfa; }
QTableWidget#dfmUnifiedResults { background:white; alternate-background-color:#f7faff;
 color:#1c334f; border:1px solid #ced9e6; selection-background-color:#daeaff; selection-color:#123b74; }
#dfmUnifiedResults::item { border:none; border-bottom:1px solid #e6ecf4; padding:0 8px; }
#dfmUnifiedResults::item:hover { background:#eaf3ff; }
#dfmUnifiedResults QHeaderView::section { background:#e3ebf6; color:#2f4966; padding:7px;
 font-weight:600; border:0; border-right:1px solid #cfdae9; border-bottom:1px solid #c6d4e6; }
QPlainTextEdit#dfmEvidence { background:white; color:#193654; border:1px solid #ced9e6;
 border-left:4px solid #2777d7; padding:5px; }
QScrollBar:vertical {background:#f1f5fa;width:13px;}
QScrollBar::handle:vertical {background:#b3c4da;min-height:26px;border-radius:5px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
"""
