"""Local company checklist UI, separate from IPC and cloud report interpretation."""
import csv
import re
from collections import Counter
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,QCheckBox,QComboBox,QDialog,QDoubleSpinBox,QFileDialog,QGridLayout,QHBoxLayout,
    QHeaderView,QLabel,QLineEdit,QMessageBox,QPushButton,QTableWidget,QTableWidgetItem,QVBoxLayout,QWidget,
)

from .dfm_batch_ai import NEEDS_HUMAN, CLEAR, RISK
from .dfm_company import Facts, default_catalog, load_catalog, review
from .model import Component


def _display_text(value):
    """Expose the review item without private source references."""
    text = re.sub(r"\s*[（(](?:表|图)\s*\d+(?:\s*[–—-]\s*\d+)?\s*[）)]", "", value)
    text = re.sub(r"\s*[；;]?\s*合并参考\s*§\s*\d+(?:\.\d+)*", "", text)
    text = re.sub(r"以下\s*T\d+\s*明细", "分项核查记录", text)
    text = re.sub(r"§\s*\d+(?:\.\d+)*", "对应规则", text)
    text = re.sub(r"(?:表|图)\s*\d+(?:\s*[–—-]\s*\d+)?\s*", "", text)
    text = re.sub(r"(?<![0-9])0[0-9]{3}\s*设计规范", "配套设计规范", text)
    return text.strip()


def write_review(path, report, manual, *, advice=None):
    def escape(value):
        if type(value) is str and value.lstrip().startswith(("=","+","-","@")):
            return "'" + value
        return value
    with open(path,"w",encoding="utf-8-sig",newline="") as f:
        out=csv.writer(f)
        head = ("评审项","适用条件","需查证据","系统结果","测量/说明",
                      "本地 X mm","本地 Y mm","人工结论","证据/原因") 
        out.writerow(head if advice is None else head + ("AI 复核意见", "AI 建议"))
        for item,result in report:
            x,y=result.xy or (None,None)
            decision,reason=manual.get(item["id"],("未评审",""))
            values = (_display_text(item["title"]),_display_text(item["scope"]),
                         _display_text(item["evidence"]),result.status,_display_text(result.note),x,y,decision,reason)
            if advice is not None:
                ai = advice.get(item["id"])
                values += (ai.state, ai.note) if ai else ("未生成", "")
            out.writerow([escape(v) for v in values])



class CompanyPane(QWidget):
    changed = Signal()

    def __init__(self, parent, window, catalog, *, inline=True):
        super().__init__(parent)
        self.inline = inline
        self.board=window.board
        self.canvas=window.canvas
        self.window=window
        self.old=self.canvas.highlight_component
        self.catalog=catalog
        self.report=[]
        self.manual={}
        self.advice={}
        self.ai_running=False
        self.visible_ids=[]
        self.selected=None
        layout=QVBoxLayout(self)
        if inline:
            layout.setContentsMargins(0, 0, 0, 0)
        self.info=QLabel()
        self.info.setTextFormat(Qt.TextFormat.PlainText)
        self.info.setWordWrap(True)
        layout.addWidget(self.info)
        self.facts_panel = QWidget()
        facts=QGridLayout(self.facts_panel)
        facts.setContentsMargins(0, 0, 0, 0)
        def combo(label,opts,col,row):
            facts.addWidget(QLabel(label),row,col*2)
            field=QComboBox()
            for shown,value in opts: field.addItem(shown,value)
            facts.addWidget(field,row,col*2+1)
            return field
        th=catalog["thresholds"]
        empty=[("未确认","")]
        facts.addWidget(QLabel("成品板厚"),0,0)
        self.thickness=QDoubleSpinBox()
        self.thickness.setRange(0,20)
        self.thickness.setDecimals(3)
        self.thickness.setSingleStep(.1)
        self.thickness.setSuffix(" mm")
        self.thickness.setSpecialValueText("未确认")
        facts.addWidget(self.thickness,0,1)
        self.thickness.valueChanged.connect(self._dirty)
        self.material=combo("板材",empty+[(x,x) for x in ("铝基板","非铝基板")],1,0)
        self.weight=combo("铜厚",empty+[(v+" oz",v) for v in sorted(th["al_width_by_copper"],key=float)],2,0)
        self.wave=combo("波峰焊面",empty+[("顶层","顶层"),("底层","底层")],0,1)
        self.split=combo("实际分板",empty+[(x,x) for x in ("V 割","铣槽/锣板","不拼板")],1,1)
        self.structure=combo("板结构",empty+[(v,v) for v in ("刚性单板","FPC","刚挠结合")],0,2)
        self.confirm_drill=QCheckBox("唯一钻孔层已确认是专用成品过线孔")
        facts.addWidget(self.confirm_drill,1,4,1,2)
        layout.addWidget(self.facts_panel)
        if inline:
            self.facts_panel.hide()
            self.info.setText("点页面顶部「开始评审」后查看清单。工艺参数未确认也可以开始。")
        else:
            self.rerun = QPushButton("按已确认资料重新评审")
            self.rerun.clicked.connect(self.refresh)
            layout.addWidget(self.rerun)
        for field in (self.material,self.weight,self.wave,self.split,self.structure):
            field.currentIndexChanged.connect(self._dirty)
        self.confirm_drill.toggled.connect(self._dirty)
        self.filter=QComboBox()
        self.filter.addItems(["全部项目","待人工复核" if inline else "待人工评审","已记录人工结论","自动初筛项"])
        if inline:
            self.filter.addItems(["AI 风险提示", "AI 初判明确", "AI 未返回"])
        self.filter.currentIndexChanged.connect(self.render)
        if inline:
            self.filter.setCurrentIndex(3)
        layout.addWidget(self.filter)
        self.table=QTableWidget(0,6 if inline else 5)
        self.table.setHorizontalHeaderLabels(("评审项","适用条件","系统结果","需查证据及结果说明","人工结论") + (("AI 复核",) if inline else ()))
        if inline:
            self.table.horizontalHeaderItem(5).setText("AI 初审")
            self.table.horizontalHeaderItem(4).setText("人工复核结论")
            self.table.horizontalHeader().moveSection(5, 4)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        if inline:
            self.table.setMinimumHeight(205)
        layout.addWidget(self.table, 1)
        self.table.currentCellChanged.connect(self.pick)
        self.details=QLabel("点选一行查看证据；能定位的候选会在图上标记。")
        self.details.setTextFormat(Qt.TextFormat.PlainText)
        self.details.setWordWrap(True)
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.details)
        bar=QHBoxLayout()
        self.verdict=QComboBox()
        self.verdict.addItems(["未评审","人工确认符合","人工确认不符合","不适用","待补证据"])
        self.evidence=QLineEdit()
        self.evidence.setMaxLength(240)
        self.evidence.setPlaceholderText("输入核对的文件、测量或不适用原因")
        self.record=QPushButton("记录本条")
        self.record.clicked.connect(self.save_decision)
        self.export=QPushButton("导出工艺评审 CSV")
        self.export.clicked.connect(self.export_report)
        for widget in (self.verdict,self.evidence,self.record,self.export):
            bar.addWidget(widget)
        layout.addLayout(bar)
        self.export.setEnabled(False)
        self.record.setEnabled(False)
        self.dirty = True
        if not inline:
            self.refresh()

    def _dirty(self):
        self.dirty = True
        if self.advice:
            self.advice.clear()
            self.render()
        self.changed.emit()
        self.info.setText("项目条件已修改。请按「重新评审」更新结果后再导出。")
        self.export.setEnabled(False)
        self.record.setEnabled(False)

    def confirmed_facts(self):
        t=self.thickness.value()
        thickness=str(t) if t>0 else ''
        return Facts(self.material.currentData(),self.weight.currentData(),
                    thickness,self.confirm_drill.isChecked(),
                    self.split.currentData(),self.wave.currentData(),self.structure.currentData())
    def review_context(self):
        facts = self.confirmed_facts()
        fields = {"板材": facts.material, "铜厚 oz": facts.copper_oz,
                  "成品板厚 mm": facts.thickness_mm, "分板方式": facts.split,
                  "波峰焊面": facts.wave_side, "板结构": facts.structure}
        if facts.drill_role_confirmed:
            fields["成品过线孔专用钻孔层"] = "已人工确认"
        return {key: value for key, value in fields.items() if value}

    def refresh(self):
        facts = self.confirmed_facts()
        self.report=review(self.board,self.catalog,facts)
        self.dirty = False
        self.export.setEnabled(True)
        self.render()
        self.changed.emit()

    def render(self,*_):
        if not self.report: return
        mode=self.filter.currentIndex()
        data=[]
        for item,result in self.report:
            id=item["id"]
            decided=self.manual.get(id,("未评审",""))[0] in {"人工确认符合","人工确认不符合","不适用"}
            ai = self.advice.get(id)
            if mode == 1 and self.inline and (decided or not ai or ai.state not in NEEDS_HUMAN):
                continue
            if mode == 1 and not self.inline and (decided or result.status == '条件不适用'):
                continue
            if mode==2 and id not in self.manual:continue
            if mode==3 and not item["check"]:continue
            if mode==4 and (not ai or ai.state != RISK):continue
            if mode==5 and (not ai or ai.state not in CLEAR):continue
            if mode==6 and ai:continue
            data.append((item,result))
        self.visible_ids=data
        self.table.blockSignals(True)
        self.table.clearContents()
        self.table.setRowCount(len(data))
        keep=-1
        for n,(item,result) in enumerate(data):
            id=item["id"]
            state=self.manual.get(id,("未评审",""))[0]
            cells=(_display_text(item["title"]),_display_text(item["scope"]),result.status,
                   _display_text(item["evidence"])+"；"+_display_text(result.note),state)
            if self.inline:
                ai = self.advice.get(id)
                cells += ((ai.state if ai else "—"),)
            for j,v in enumerate(cells):
                cell=QTableWidgetItem(v)
                cell.setToolTip(v)
                self.table.setItem(n,j,cell)
            if id==self.selected:keep=n
        if self.inline:
            header = self.table.horizontalHeader()
            for col in (0, 1, 3):
                header.setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
            for col in (2, 4, 5):
                header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        else:
            for i,w in enumerate((270,165,105,405,125)):
                self.table.setColumnWidth(i,w)
        self.table.blockSignals(False)
        if self.export.isEnabled():
            self.info.setText(f"本地规则 · {len(self.report)} 项 · 可见 {len(data)} 项。"
                              "初筛结果不等于验收；人工记录仅在本窗口保留，可导出。")
        if keep>=0:self.table.selectRow(keep)
        self.pick(keep)

    def ai_summary(self):
        pending = sum(a.state in NEEDS_HUMAN and self.manual.get(key, ("", ""))[0]
                      not in ("人工确认符合", "人工确认不符合", "不适用")
                      for key, a in self.advice.items())
        from .dfm_batch_ai import ai_candidates
        return (pending, sum(a.state == RISK for a in self.advice.values()),
                sum(a.state in CLEAR for a in self.advice.values()), sum(item["id"] not in self.advice for item,_ in ai_candidates(self.report)))

    def apply_advice(self, updates):
        self.advice.update(updates)
        if not self.inline or not updates:
            return
        for idx, (item, _) in enumerate(self.visible_ids):
            suggestion = updates.get(item["id"])
            if suggestion:
                cell = self.table.item(idx, 5)
                if cell is not None:
                    cell.setText(suggestion.state)
                    cell.setToolTip(suggestion.note)
        if self.selected in updates:
            row = self.table.currentRow()
            if row >= 0:
                self.pick(row)

    def pick(self,row,*_):
        valid=0<=row<len(self.visible_ids)
        self.record.setEnabled(valid and self.export.isEnabled() and not self.ai_running)
        if not valid:
            self.selected=None
            self.details.setText("点选一行查看证据；能定位的候选会在图上标记。")
            self.evidence.clear()
            return
        item,result=self.visible_ids[row]
        self.selected=item["id"]
        decision,reason=self.manual.get(self.selected,("未评审",""))
        self.verdict.setCurrentText(decision)
        self.evidence.setText(reason)
        self.details.setText(f"{_display_text(item['title'])}\n{_display_text(result.note)}\n需核对：{_display_text(item['evidence'])}")
        ai = self.advice.get(self.selected)
        if ai:
            parts = [self.details.text(), f"AI 初审：{ai.state} · {ai.note}"]
            if ai.problem:
                parts.append(f"问题描述：{ai.problem}")
            if ai.improvement:
                parts.append(f"工艺改善建议：{ai.improvement}")
            self.details.setText("\n".join(parts))
        if result.xy and self.window.board is self.board:
            x,y=result.xy
            self.canvas.center_on(x,y)
            self.canvas.set_highlight(Component(_display_text(item["title"]),x,y,side=""))
        else:
            self.restore_marker()

    def restore_marker(self,*_):
        if self.window.board is self.board:
            self.canvas.set_highlight(self.old)

    def save_decision(self):
        if self.ai_running or not self.selected or not self.export.isEnabled():
            return
        v,e=self.verdict.currentText(),self.evidence.text().strip()
        if v!="未评审" and not e:
            QMessageBox.information(self,"需要依据","请记录采用的证据、缺少的资料或不适用原因。")
            return
        if v=="未评审":self.manual.pop(self.selected,None)
        else:self.manual[self.selected]=(v,e)
        self.render()
        self.changed.emit()

    def export_report(self):
        name,_=QFileDialog.getSaveFileName(self,"导出工艺评审","工艺评审.csv","CSV (*.csv)")
        if name:
            try:
                write_review(name,self.report,self.manual,advice=self.advice if self.inline else None)
            except OSError:
                QMessageBox.warning(self,"导出未完成","请检查文件是否被占用及写入权限。")


class CompanyDialog(QDialog):
    """Compatibility wrapper for callers that explicitly need a standalone pane."""
    def __init__(self, parent, window, catalog):
        super().__init__(parent)
        self.setWindowTitle("本地工艺评审")
        self.resize(1130, 690)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        layout = QVBoxLayout(self)
        self.pane = CompanyPane(self, window, catalog, inline=False)
        layout.addWidget(self.pane)
        close = QPushButton("关闭")
        close.clicked.connect(self.reject)
        layout.addWidget(close)
        self.finished.connect(self.pane.restore_marker)

    def __getattr__(self, name):
        pane = self.__dict__.get("pane")
        if pane is not None:
            return getattr(pane, name)
        raise AttributeError(name)


def show_company(parent,window):
    path=default_catalog()
    if not path.is_file():
        name,_=QFileDialog.getOpenFileName(parent,"选择本地工艺规则","","本地规则 JSON (*.json)")
        if not name:return
        path=Path(name)
    try:
        data=load_catalog(path)
    except (OSError,ValueError,TypeError,KeyError):
        QMessageBox.warning(parent,"规则无法加载","请检查本地规则文件格式和权限；没有进行评审。")
        return
    dialog=CompanyDialog(parent,window,data)
    dialog.exec()
