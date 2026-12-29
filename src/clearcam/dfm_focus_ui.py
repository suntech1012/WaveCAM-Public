"""Focused review UI. The old complete DFM stays available as an explicit mode."""
import csv, json
from pathlib import Path
from collections import Counter
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QDialog,QFrame,QHBoxLayout,QVBoxLayout,QLabel,QPushButton,QComboBox,
    QTableWidget,QTableWidgetItem,QHeaderView,QPlainTextEdit,QFileDialog,QMessageBox,QAbstractItemView,
    QCheckBox,QApplication)
from .dfm_focus import (review_focus,load_evidence,RISK,MEASURED,MISSING,OK,NA,ADVICE,HUMAN)
from .dfm_review_style import STYLE,BoardMark
from .model import Component
from .ui_theme import LIGHT,SPACE
from .dfm_bom import read_bom,BomError

def _safe(v):
    return "'"+v if isinstance(v,str) and v.lstrip().startswith(("=","+","-","@")) else v

def write_focus_csv(path,rows,profile):
    with open(path,"w",encoding="utf-8-sig",newline="") as f:
        out=csv.writer(f)
        out.writerow(["序号","评审项目","算法结果","实测/候选","要求","证据与限制","待补资料","X mm","Y mm","完整清单要求"])
        for r in rows:
            out.writerow([_safe(v) for v in (r.key,r.title,r.status,r.measurement,r.limit,r.detail,
                "；".join(r.missing),*(r.xy or ("","")),profile["rules"][r.key-1]["content"])])

def show_focus(window,profile,switch_to_full):
    board=window.board
    dialog=QDialog(window)
    f=Qt.WindowType
    dialog.setWindowFlags(f.Window|f.WindowTitleHint|f.WindowSystemMenuHint|f.WindowMinimizeButtonHint|f.WindowMaximizeButtonHint|f.WindowCloseButtonHint)
    dialog.setWindowModality(Qt.WindowModality.WindowModal)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.setObjectName("dfmReview")
    dialog.setWindowTitle("DFM 评审 · 16 项重点清单")
    dialog.resize(1360,780)
    dialog.setStyleSheet(STYLE)
    root=QVBoxLayout(dialog);root.setContentsMargins(SPACE["lg"],SPACE["md"],SPACE["lg"],SPACE["md"]);root.setSpacing(SPACE["sm"])
    banner=QFrame();banner.setObjectName("banner");row=QHBoxLayout(banner)
    row.setContentsMargins(SPACE["md"],SPACE["sm"],SPACE["md"],SPACE["sm"])
    row.addWidget(BoardMark(32))
    titles=QVBoxLayout();headline=QLabel("DFM 重点评审 · 16 项");headline.setObjectName("headline");titles.addWidget(headline)
    name=QLabel(f"{Path(board.name).name}  ·  {len(board.layers)} 个图层")
    name.setTextFormat(Qt.TextFormat.PlainText);name.setToolTip(name.text())
    from PySide6.QtWidgets import QSizePolicy
    name.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
    titles.addWidget(name);row.addLayout(titles,1)
    start=QPushButton("开始评审");start.setObjectName("dfmStart");start.setAutoDefault(False)
    full=QPushButton("完整评审");full.setToolTip("原IPC及本地完整工艺清单；与重点清单独立，不重复计数")
    close=QPushButton("关闭")
    row.addWidget(full);row.addWidget(start);row.addWidget(close)
    root.addWidget(banner)
    tools=QFrame();tools.setObjectName("tools");controls=QHBoxLayout(tools)
    controls.setContentsMargins(SPACE["md"],SPACE["sm"],SPACE["md"],SPACE["sm"])
    def select(label,items):
        controls.addWidget(QLabel(label));c=QComboBox()
        for text,val in items:c.addItem(text,val)
        controls.addWidget(c);return c
    scope=select("板件",[("未确认",""),("单板","single"),("拼板","panel")])
    wave=select("波峰焊",[("未确认",None),("不采用",False),("顶层焊接","top"),("底层焊接","bottom"),("双面/方向待确认",True)])
    coat=select("涂覆",[("未确认",None),("不涂覆",False),("涂覆",True)])
    controls.addStretch()
    importrow=controls
    addbom=QPushButton("导入 BOM");add=QPushButton("导入补充资料");template=QPushButton("资料模板");exp=QPushButton("导出 CSV")
    for x in (addbom,add,template,exp):importrow.addWidget(x)
    exp.setEnabled(False);root.addWidget(tools)
    desc=QLabel("默认仅审 16 个重点项目；先算法测量，不自动调用模型。缺资料、风险候选与已确认通过严格分开。")
    desc.setWordWrap(True);root.addWidget(desc)
    summary=QLabel("准备评审")
    summary.setStyleSheet(f"font-size:16px;font-weight:700;color:{LIGHT['ink']};padding:8px; background:{LIGHT['surface']}; border:1px solid {LIGHT['border']};")
    summary.setWordWrap(True);root.addWidget(summary)
    bar=QHBoxLayout();bar.addWidget(QLabel("查看"))
    view=QComboBox()
    for title,val in (("全部项目","all"),("风险候选","risk"),("待补资料","missing"),("有实测证据","measured"),("未闭环（含风险）","open"),("需人工语义核对","human")):view.addItem(title,val)
    bar.addWidget(view);bar.addStretch();count=QLabel("0 / 16 项");bar.addWidget(count);root.addLayout(bar)
    table=QTableWidget(0,5);table.setObjectName("dfmUnifiedResults");table.setHorizontalHeaderLabels(["项目","算法结果","实测 / 候选","要求 / 限值","待补资料"])
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows);table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers);table.setAlternatingRowColors(True);table.setWordWrap(False);table.setShowGrid(False)
    table.verticalHeader().setVisible(False);table.verticalHeader().setDefaultSectionSize(36)
    h=table.horizontalHeader()
    for i,w in enumerate((244,156,350,340,260)):h.resizeSection(i,w)
    h.setSectionResizeMode(4,QHeaderView.ResizeMode.Stretch)
    root.addWidget(table,1)
    detail=QPlainTextEdit();detail.setObjectName("dfmEvidence");detail.setReadOnly(True);detail.setMaximumHeight(180);detail.setMinimumHeight(112)
    detail.hide()
    detail.setPlaceholderText("点击任一项目查看来源、算法证据、完整评审要求及缺失资料。可定位的风险会在主画布标记。")
    root.addWidget(detail)
    rows=[];visible=[];evidence={};bom=None;old=window.canvas.highlight_component
    def context():
        data=dict(evidence);proc=dict(data.get("process",{}))
        if scope.currentData():data["board_scope"]=scope.currentData()
        v=wave.currentData()
        if v is not None:
            proc["wave"]=v is not False
            if v in ("top","bottom"):proc["wave_side"]=v
            elif "wave_side" in proc:proc.pop("wave_side")
        if coat.currentData() is not None:proc["coating"]=coat.currentData()
        data["process"]=proc
        if not data.get("components") and bom is not None:
            entries=[]
            for c in board.components:
                if not c.body or bom.index.get(c.refdes.strip().upper(),("missing",))[0]!="normal":continue
                mount,w,h,angle=c.body
                entries.append(dict(ref=c.refdes,side=c.side,xy=[c.x,c.y],size=[w,h],rotation=angle,mount=mount))
            data["components"]=entries
        return data
    def pending(r):return bool(r.missing) or r.status in (RISK,HUMAN,MISSING,MEASURED)
    def update():
        mode=view.currentData();visible[:]=[r for r in rows if mode=="all" or
            mode=="risk" and r.status==RISK or mode=="missing" and r.status==MISSING or
            mode=="measured" and r.status in (MEASURED,RISK,OK,ADVICE) or
            mode=="open" and pending(r) or mode=="human" and r.status==HUMAN]
        table.setRowCount(len(visible))
        colors={RISK:LIGHT["danger"],MISSING:LIGHT["warning"],MEASURED:LIGHT["muted"],
                OK:LIGHT["success"],ADVICE:LIGHT["primary"],NA:LIGHT["muted"],HUMAN:LIGHT["warning"]}
        for i,r in enumerate(visible):
            for j,s in enumerate((f"{r.key:02d}  {r.title}",r.status,r.measurement,r.limit,"；".join(r.missing) or "—")):
                it=QTableWidgetItem(s);it.setToolTip(s)
                if j==1:
                    it.setForeground(QColor(colors.get(r.status,LIGHT["ink"])));font=it.font();font.setBold(True);it.setFont(font)
                table.setItem(i,j,it)
        count.setText(f"{len(visible)} / {len(rows)} 项")
        detail.clear();detail.hide();table.clearSelection()
    def run():
        start.setEnabled(False);summary.setText("正在执行本地几何算法…")
        try:
            rows[:]=review_focus(board,profile,context())
            c=Counter(r.status for r in rows);n=sum(pending(r) for r in rows)
            summary.setText(f"重点 {len(rows)} 项    风险候选 {c[RISK]}    实测但未闭环 {c[MEASURED]}    待补资料 {c[MISSING]}    范围内未见异常 {c[OK]}    不适用 {c[NA]}    布局建议 {c[ADVICE]}    人工语义 {c[HUMAN]}    |    未闭环 {n}")
            update();exp.setEnabled(True);start.setText("重新评审")
        except Exception as exc:
            summary.setText("评审未完成");QMessageBox.warning(dialog,"无法完成评审",str(exc))
        finally:start.setEnabled(True)
    def pick(i,*_):
        if not 0<=i<len(visible):return
        r=visible[i]
        detail.show()
        detail.setPlainText(f"{r.title}  |  {r.status}\n{r.measurement}  ·  {r.limit}\n{r.detail}\n待补：{'；'.join(r.missing) or '无'}\n完整要求：{profile['rules'][r.key-1]['content']}")
        if r.xy:
            x,y=r.xy;window.canvas.center_on(x,y);window.canvas.set_highlight(Component(r.title,x,y,side=""))
        else:window.canvas.set_highlight(old)
    def import_evidence():
        nonlocal evidence
        path,_=QFileDialog.getOpenFileName(dialog,"导入补充资料","","JSON (*.json)")
        if path:
            try:evidence=load_evidence(path)
            except (ValueError,OSError,TypeError) as e:QMessageBox.warning(dialog,"资料无效",str(e));return
            desc.setText("已加载补充资料；点击重新评审。")
    def import_bom():
        nonlocal bom
        path,_=QFileDialog.getOpenFileName(dialog,"导入BOM","","BOM (*.xlsx *.csv *.tsv)")
        if path:
            try:bom=read_bom(path)
            except (BomError,OSError,ValueError,TypeError) as e:QMessageBox.warning(dialog,"BOM无效",str(e));return
            desc.setText(f"已导入 BOM {bom.lines} 行，设计坐标 {len(board.components)} 个；需要外形/高度字段才能完整判定。")
    def save_template():
        path,_=QFileDialog.getSaveFileName(dialog,"保存补充资料模板","DFM-evidence.json","JSON (*.json)")
        if path:
            try:Path(path).write_text(json.dumps(dict(schema=1,board_scope="",process={},coverage={},components=[],test_points=[],holes=[],laser_regions=[],coating=[],fiducials=[],silk_text=[],polarity_marks=[]),ensure_ascii=False,indent=2),encoding="utf-8")
            except OSError as e:QMessageBox.warning(dialog,"保存失败",str(e))
    def save():
        path,_=QFileDialog.getSaveFileName(dialog,"导出重点评审","DFM-key-review.csv","CSV (*.csv)")
        if path:
            try:write_focus_csv(path,rows,profile)
            except OSError as e:QMessageBox.warning(dialog,"导出失败",str(e))
    def switch():
        dialog.reject();QTimer.singleShot(0,switch_to_full)
    table.currentCellChanged.connect(pick);view.currentIndexChanged.connect(update)
    start.clicked.connect(run);add.clicked.connect(import_evidence);addbom.clicked.connect(import_bom);template.clicked.connect(save_template);exp.clicked.connect(save)
    full.clicked.connect(switch);close.clicked.connect(dialog.reject)
    dialog.finished.connect(lambda _:window.canvas.set_highlight(old));dialog.showMaximized()
