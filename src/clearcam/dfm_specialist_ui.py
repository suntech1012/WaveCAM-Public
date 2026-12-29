"""Independent specialist verdicts, separate from manufacturing parent rules."""
from dataclasses import dataclass
from collections import Counter
import csv
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QLabel,QComboBox,
    QPushButton,QTableWidget,QTableWidgetItem,QHeaderView,QPlainTextEdit,
    QAbstractItemView,QFileDialog,QMessageBox)
from .dfm_direct_geometry import PASS,FAIL,UNKNOWN,NA

MEASURED="算法已测量"
STATES=(FAIL,UNKNOWN,MEASURED,PASS,NA)
LABELS={FAIL:"几何异常",UNKNOWN:"待补证据",MEASURED:"已测量",PASS:"几何符合",NA:"不适用"}
COLORS={FAIL:"#b42328",UNKNOWN:"#945700",MEASURED:"#1759b1",PASS:"#087251",NA:"#64748b"}
ACTION={
    FAIL:"核对实测位置、源图层、批准限值及设计例外；这不是实际成品不良判定。",
    UNKNOWN:"根据证据栏补充同版资料，必要时请工程师确认；不可将缺证据记为通过。",
    MEASURED:"按已测数值补齐实际批准工艺参数或适用性，再判断是否符合；不计作通过。",
    PASS:"仅对本条名义设计几何及已说明范围成立；父项、实际装配和验收仍按原评审。",
    NA:"仅当前明确范围不适用，不推断整个工艺路线或未提供的数据。"
}
@dataclass(frozen=True)
class Entry:
    key:str
    group:str
    title:str
    state:str
    measured:str
    detail:str

def collect(groups):
    entries=[]
    for group,items in groups:
        for i,r in enumerate(items,1):
            state=r.status if r.status in STATES else UNKNOWN
            detail=r.detail if state==r.status else f"{r.status}；{r.detail}"
            entries.append(Entry(f"{group}-{i:02d}",group,r.title,state,r.measured,detail))
    return tuple(entries)

def counts(entries):
    c=Counter(v.state for v in entries)
    return {k:c[k] for k in STATES}

def select(entries,group="",state=""):
    return tuple(v for v in entries if (not group or group==v.group) and (not state or state==v.state))

def safe_cell(value):
    s=str(value)
    return "'"+s if s.lstrip().startswith(("=","+","-","@")) else s

def export_specialist_csv(path,entries,board_name):
    """Never overwrites or changes parent review counts; explicit scope in every row."""
    with open(path,"w",encoding="utf-8-sig",newline="") as stream:
        w=csv.writer(stream)
        w.writerow(("项目","专题","子项编号","独立评审项","设计判定","实测","证据/边界","后续处理","统计口径"))
        for e in entries:
            w.writerow([safe_cell(v) for v in (board_name,e.group,e.key,e.title,e.state,e.measured,e.detail,
                  ACTION[e.state],"仅独立名义设计子项；不计入原评审父项通过率")])

class SpecialistDialog(QDialog):
    def __init__(self,parent,board_name,groups):
        super().__init__(parent)
        self.setObjectName("dfmSpecialistOverview")
        self.setWindowTitle("DFM 专项判定工作表")
        self.resize(1110,700)
        self.setMinimumSize(760,510)
        self.entries=collect(groups);self.board_name=str(board_name or "当前板");self.visible=()
        layout=QVBoxLayout(self);layout.setContentsMargins(16,12,16,12);layout.setSpacing(8)
        heading=QLabel("DFM 专项判定工作表")
        heading.setStyleSheet("font-size:21px;font-weight:700;color:#102744;")
        layout.addWidget(heading)
        desc=QLabel(f"当前板：{self.board_name}  ·  独立名义设计结果，不计入原评审父项通过率")
        desc.setTextFormat(Qt.TextFormat.PlainText);desc.setWordWrap(True)
        desc.setStyleSheet("color:#526481;")
        layout.addWidget(desc)
        summary=QLabel();summary.setObjectName("specialistSummary");summary.setWordWrap(True)
        c=counts(self.entries)
        summary.setText("共 "+str(len(self.entries))+" 项  |  "+"   ".join(f"{LABELS[k]} {c[k]}" for k in STATES))
        summary.setTextFormat(Qt.TextFormat.PlainText);summary.setStyleSheet("padding:8px;background:#eaf2fb;color:#173557;font-weight:600;border-radius:5px;")
        layout.addWidget(summary)
        bar=QHBoxLayout()
        self.group=QComboBox();self.group.setObjectName("specialistGroup")
        self.group.addItem("全部专题","")
        for group in dict.fromkeys(e.group for e in self.entries):self.group.addItem(group,group)
        self.state=QComboBox();self.state.setObjectName("specialistVerdict")
        self.state.addItem("全部判定","")
        for state in STATES:self.state.addItem(LABELS[state],state)
        self.filtered=QLabel();self.filtered.setObjectName("specialistFiltered")
        bar.addWidget(QLabel("专题"));bar.addWidget(self.group,1);bar.addWidget(QLabel("判定"));bar.addWidget(self.state,1)
        bar.addWidget(self.filtered);bar.addStretch()
        layout.addLayout(bar)
        self.table=QTableWidget(0,4);self.table.setObjectName("specialistTable")
        self.table.setHorizontalHeaderLabels(("专题","独立评审项","设计判定","实测"))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True);self.table.verticalHeader().hide()
        h=self.table.horizontalHeader()
        h.setSectionResizeMode(0,QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(1,QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(2,QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(3,QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table,1)
        self.detail=QPlainTextEdit();self.detail.setObjectName("specialistEvidence")
        self.detail.setReadOnly(True);self.detail.setMinimumHeight(95);self.detail.setMaximumHeight(145)
        layout.addWidget(self.detail)
        footer=QHBoxLayout()
        current=QPushButton("导出当前筛选 CSV");current.setObjectName("specialistExportFiltered")
        all_rows=QPushButton("导出全部专项 CSV");all_rows.setObjectName("specialistExportAll")
        done=QPushButton("关闭");done.clicked.connect(self.accept)
        footer.addWidget(current);footer.addWidget(all_rows);footer.addStretch();footer.addWidget(done)
        layout.addLayout(footer)
        current.clicked.connect(lambda:self.save(self.visible,"DFM专项-当前筛选.csv"))
        all_rows.clicked.connect(lambda:self.save(self.entries,"DFM独立专项.csv"))
        self.group.currentIndexChanged.connect(self.refresh)
        self.state.currentIndexChanged.connect(self.refresh)
        self.table.currentCellChanged.connect(self.show_detail)
        self.refresh()

    def refresh(self):
        self.visible=select(self.entries,self.group.currentData(),self.state.currentData())
        self.table.setRowCount(0);self.table.setRowCount(len(self.visible))
        for i,e in enumerate(self.visible):
            for col,v in enumerate((e.group,e.title,e.state,e.measured)):
                item=QTableWidgetItem(str(v));item.setToolTip(str(v))
                if col==2:item.setForeground(QColor(COLORS[e.state]))
                self.table.setItem(i,col,item)
        self.filtered.setText(f"显示 {len(self.visible)}/{len(self.entries)}")
        if self.visible:self.table.setCurrentCell(0,1);self.show_detail(0,1,-1,-1)
        else:self.detail.setPlainText("当前筛选无结果；原评审结论保持不变。")
    def show_detail(self,r,c,pr,pc):
        if not 0<=r<len(self.visible):return
        e=self.visible[r]
        self.detail.setPlainText(f"{e.title}  ·  {e.state}\n实测：{e.measured}\n证据：{e.detail}\n后续：{ACTION[e.state]}")
    def save(self,entries,default):
        if not entries:
            QMessageBox.information(self,"无可导出结果","当前筛选为空。");return
        path,_=QFileDialog.getSaveFileName(self,"导出独立专项（非原评审报告）",default,"CSV (*.csv)")
        if path:
            try:export_specialist_csv(path,entries,self.board_name)
            except OSError as exc:QMessageBox.warning(self,"导出失败",str(exc))
