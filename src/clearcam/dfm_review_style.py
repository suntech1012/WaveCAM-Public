"""Dialog-local review presentation. No manufacturing decisions."""
from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget, QPushButton, QLabel, QHBoxLayout
from string import Template
from .ui_theme import LIGHT, SPACE
from .dfm import BASE, NAMES
from .dfm_batch_ai import RISK, NEEDS_HUMAN, RISK_STATES
from .dfm_ai_evidence import AI_PENDING,AI_OK,AI_BAD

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
    if manual=="人工确认不符合" or ai in RISK_STATES or state in (
            "问题","异常","几何异常","提示","警示","风险候选","风险提示","规则判定不符合"):
        return "risks"
    if manual=="不适用" or state in ("不适用","条件不适用","本条件不适用"):
        return "na"
    if manual=="人工确认符合":
        return "ok"
    if state==AI_PENDING and ai==AI_OK:return "ok"
    if ai in NEEDS_HUMAN:
        return "review"
    if state=="未配置":
        return "unset"
    if state in ("范围内未见异常","达到名义阈值","通过","符合","规则判定符合"):
        return "ok"
    return "review"


def unresolved(display):
    """A risk candidate, missing input or incomplete algorithm is not closed."""
    _,_,state,ai,manual,_=display
    if manual in ("人工确认符合","人工确认不符合","不适用"):return False
    if state in ("规则判定符合","规则判定不符合","条件不适用","本条件不适用","不适用"):
        return False
    if state==AI_PENDING and ai in (AI_OK,AI_BAD):return False
    if ai in NEEDS_HUMAN:return True
    return bucket(display) in ("review","unset","risks")


def criterion_groups(entries):
    """Distinct review criteria vs individual geometry records.
    A criterion is unresolved if ANY underlying record is unresolved.
    Local catalog rows keep immutable indexes, including identical titles.
    """
    groups={}
    for key,display,meta in entries:
        identity=(key if key[0]=="local" else
                  (display[0],display[1],*meta[5:9]))
        groups.setdefault(identity,[]).append((key,display,meta))
    return groups


def rule_stats(entries):
    groups=criterion_groups(entries)
    return len(groups),sum(any(unresolved(d) for _,d,_ in records) for records in groups.values())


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
        box.setContentsMargins(SPACE["md"], SPACE["sm"], SPACE["md"], SPACE["sm"])
        box.setSpacing(SPACE["xs"])
        self.caption = QLabel(title)
        self.count = QLabel("—")
        self.count.setStyleSheet(f"font-size:22px;font-weight:bold;color:{color};")
        for label in (self.caption,self.count):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            box.addWidget(label)
        self.caption.setStyleSheet(f"color:{LIGHT['muted']};font-weight:600;")
        box.insertStretch(1)

    def sizeHint(self):
        return self.layout().sizeHint()


STYLE = Template("""
QDialog#dfmReview, QWidget#reviewBody, QScrollArea { background:$bg; }
QWidget { color:$ink; font-family:"Microsoft YaHei UI","Segoe UI"; font-size:14px; }
QLabel,QCheckBox { background:transparent; }
QFrame#banner { background:$surface; border:none; border-bottom:1px solid $border; }
#banner QLabel,#banner QCheckBox { color:$muted; }
#banner #headline { color:$ink; font-size:22px; font-weight:700; }
#banner #dfmSummary { color:$focus; font-weight:600; }
QPushButton,QComboBox { background:$surface; border:1px solid $border; border-radius:4px; padding:6px 10px; color:$ink; }
QPushButton:hover,QComboBox:hover { background:$hover; border-color:$accent_border; }
QPushButton:focus,QComboBox:focus { border-color:$focus; }
QPushButton:checked { background:$accent; color:$focus; }
QPushButton:disabled { background:$disabled_bg; color:$disabled; border-color:$border; }
QPushButton#dfmStart { background:$primary; color:white; font-weight:700; padding:8px 20px; border:1px solid $primary; font-size:15px; }
QPushButton#dfmStart:hover { background:$primary_hover; }
QPushButton#dfmStart:disabled { background:$disabled; border-color:$disabled; }
QPushButton#closeReview { background:$surface; color:$muted; border-color:$border; }
QPushButton[metric="true"] { border-radius:4px; padding:0; background:$surface; }
QPushButton[metric="true"]:checked { border:2px solid $primary; background:$accent; }
QComboBox { padding-right:20px; }
QComboBox QAbstractItemView { background:$surface;color:$ink;selection-background-color:$selected;selection-color:$focus; }
QFrame#tools, QFrame#emptyBox { background:$surface; border:1px solid $border; border-radius:4px; }
QLabel#ready { color:$muted; font-weight:600; }
QLabel#emptyTitle { color:$ink; font-weight:700; font-size:20px; }
QLabel#emptyHint, QLabel#filterCount { color:$muted; }
QTabBar::tab { background:transparent; padding:8px 12px; color:$muted; border-bottom:3px solid transparent; }
QTabBar::tab:selected { font-weight:700; color:$primary; border-bottom-color:$primary; }
QTabBar::tab:hover { background:$hover; }
QTableWidget#dfmUnifiedResults { background:$surface; alternate-background-color:$panel; color:$ink; border:1px solid $border; selection-background-color:$selected; selection-color:$ink; }
#dfmUnifiedResults::item { border:none; border-bottom:1px solid $divider; padding:0 8px; }
#dfmUnifiedResults::item:hover { background:$hover; }
#dfmUnifiedResults QHeaderView::section { background:$header; color:$ink; padding:8px; font-weight:600; border:0; border-right:1px solid $border; border-bottom:1px solid $border; }
QPlainTextEdit#dfmEvidence { background:$surface; color:$ink; border:1px solid $border; border-left:4px solid $primary; padding:8px; }
QScrollBar:vertical {background:$bg;width:12px;}
QScrollBar::handle:vertical {background:#B6C1CF;min-height:28px;border-radius:4px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
""").substitute(**LIGHT)
