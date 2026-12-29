"""Local company checklist UI, separate from IPC and cloud report interpretation."""
import csv
import re
from collections import Counter
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,QCheckBox,QComboBox,QDialog,QDoubleSpinBox,QFileDialog,QGridLayout,QHBoxLayout,
    QHeaderView,QInputDialog,QLabel,QLineEdit,QMessageBox,QPushButton,QScrollArea,QTableWidget,QTableWidgetItem,QVBoxLayout,QWidget,
)

from .dfm_batch_ai import NEEDS_HUMAN, CLEAR, RISK, RISK_STATES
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
    text = re.sub(r"(?:上海|温州)(?:[/／、](?:上海|温州))*", "适用厂区", text)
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
        self.active_scope=None
        self.report=[]
        self.extra_facts={}
        self.route_profile=None
        self.full_evidence={}
        self.native_pin_maps=[]
        self.native_smd_inventory=None
        self.native_bom_scope=None
        self.native_panel_pair=None
        self.focus_profile=None
        self.clause_profile=None
        from .dfm_clause_checks import default_clause_profile,load_clause_profile
        try:
            if default_clause_profile().is_file():self.clause_profile=load_clause_profile(default_clause_profile())
        except (OSError,ValueError,TypeError,KeyError):pass
        from .dfm_focus import default_focus_profile, load_focus_profile
        try:
            if default_focus_profile().is_file():
                self.focus_profile=load_focus_profile(default_focus_profile())
        except (OSError,ValueError,TypeError,KeyError):
            pass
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
        self.wave=combo("波峰焊面",empty+[("顶层","顶层"),("底层","底层"),("不采用波峰焊","无")],0,1)
        self.split=combo("实际分板",empty+[(x,x) for x in ("V 割","铣槽/锣板","不拼板")],1,1)
        self.structure=combo("板结构",empty+[(v,v) for v in ("刚性单板","FPC","刚挠结合")],0,2)
        self.confirm_drill=QCheckBox("确认成品过线孔设计尺寸（ViaDrill / 专用层）")
        facts.addWidget(self.confirm_drill,1,4,1,2)
        extra=QPushButton("补充工艺适用条件")
        extra.clicked.connect(self.edit_process)
        facts.addWidget(extra,2,2,1,2)
        ev_button=QPushButton("导入结构化评审资料")
        ev_button.clicked.connect(self.import_evidence)
        facts.addWidget(ev_button,2,4,1,2)
        assembly=QPushButton("关联 BOM / 物料 / 可选坐标")
        assembly.clicked.connect(self.import_assembly)
        facts.addWidget(assembly,3,0,1,4)
        pads=QPushButton("导入 SMT 焊盘映射")
        pads.clicked.connect(self.import_pad_map)
        facts.addWidget(pads,3,4,1,2)
        profile_button=QPushButton("确认 / 导入生产板框")
        profile_button.clicked.connect(self.choose_production_profile)
        facts.addWidget(profile_button,4,0,1,6)
        cad_sheet=QPushButton("导入 CAD 资料表（XLSX）")
        cad_sheet.clicked.connect(self.import_cad_workbook)
        facts.addWidget(cad_sheet,5,0,1,4)
        cad_template=QPushButton("下载 CAD 表模板")
        cad_template.clicked.connect(self.export_cad_template)
        facts.addWidget(cad_template,5,4,1,2)
        if getattr(self.board,"reported_design_rules",None):
            design=QPushButton("查看同包 CAD 设计约束（仅参考）")
            design.setObjectName("dfmDesignRules")
            design.clicked.connect(self.show_design_rules)
            facts.addWidget(design,6,0,1,6)
        from .gerber_job import job_text,adoption_thickness
        job=getattr(self.board,"reported_job",None)
        if job:
            job_label=QLabel(job_text(job))
            job_label.setTextFormat(Qt.TextFormat.PlainText)
            job_label.setWordWrap(True)
            job_label.setObjectName("dfmJobDeclaration")
            facts.addWidget(job_label,7,0,1,6)
            value=adoption_thickness(job) if not self.board.preview_only_reason else None
            adopt=QPushButton("采用已确认 Job 板厚")
            adopt.setObjectName("dfmAdoptJobThickness")
            adopt.setEnabled(value is not None)
            adopt.setToolTip("仅在铜层清单与板框尺寸一致、数值能精确填写时启用；不自动确认板厚或材料。")
            def adopt_job():
                if value is None:return
                if QMessageBox.question(self,"确认生产设计板厚",
                    f"Job 声明 {value:g} mm。确认此为当前版本已批准的成品板设计厚度？不代表实物测量。")==QMessageBox.StandardButton.Yes:
                    self.thickness.setValue(value)
            adopt.clicked.connect(adopt_job)
            facts.addWidget(adopt,8,0,1,6)
        panel_pair_button=QPushButton("关联同版生产拼板（可选）")
        panel_pair_button.setObjectName("dfmPanelPair")
        panel_pair_button.clicked.connect(self.import_panel_pair)
        facts.addWidget(panel_pair_button,9,0,1,6)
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

    def _dirty(self,*_,preserve_ai_evidence=False):
        if not preserve_ai_evidence:self.full_evidence.pop("ai_review_evidence",None)
        if getattr(self,"native_panel_pair",None) and self.split.currentData()=="不拼板":
            # Latest explicit product scope supersedes a prior panel audit;
            # do not carry contradictory confirmed data into review.
            self.native_panel_pair=None
        self.dirty = True
        if self.advice:
            self.advice.clear()
            self.render()
        self.changed.emit()
        self.info.setText("项目条件已修改。请按「重新评审」更新结果后再导出。")
        self.export.setEnabled(False)
        self.record.setEnabled(False)

    def confirmed_facts(self):
        from .dfm_route_profile import matching_profile_keys
        t=self.thickness.value()
        thickness=str(t) if t>0 else ''
        settings={"wave_side":self.wave.currentData(),"split":self.split.currentData()}
        route_keys=matching_profile_keys(self.route_profile,self.extra_facts,settings)
        label=(f"{self.route_profile['name']} / {self.route_profile['revision']}" if route_keys else "")
        return Facts(self.material.currentData(),self.weight.currentData(),
                    thickness,self.confirm_drill.isChecked(),
                    self.split.currentData(),self.wave.currentData(),self.structure.currentData(),
                    tuple(sorted(self.extra_facts.items())),label,route_keys)

    def edit_process(self):
        from .dfm_full import PROCESS_FIELDS
        from .dfm_route_profile import load_profile,write_profile,make_profile,apply_profile
        d=QDialog(self);d.setWindowTitle("工艺适用条件 · 仅确认已知项")
        layout=QGridLayout(d);fields={}
        scroll=QScrollArea(d);scroll.setWidgetResizable(True);scroll.setMinimumHeight(300);scroll.setMaximumHeight(460)
        content=QWidget();grid=QGridLayout(content);scroll.setWidget(content);layout.addWidget(scroll,0,0,1,4)
        for i,(key,label) in enumerate(PROCESS_FIELDS.items()):
            row,col=divmod(i,2);c=QComboBox(d)
            for name,value in (("未确认",None),("有 / 适用",True),("无 / 不适用",False)):
                c.addItem(name,value)
            c.setCurrentIndex(1 if self.extra_facts.get(key) is True else 2 if self.extra_facts.get(key) is False else 0)
            grid.addWidget(QLabel(label),row,col*2);grid.addWidget(c,row,col*2+1);fields[key]=c
        current_profile=self.route_profile
        staged={"wave_side":self.wave.currentData(),"split":self.split.currentData()}
        def values():
            return {key:c.currentData() for key,c in fields.items() if c.currentIndex()}
        def display():
            typ=(f"已采用：{current_profile['name']} / {current_profile['revision']}；适用：{current_profile['scope']}" if current_profile else "未采用工艺路线模板")
            info.setText(typ+f"。波峰焊：{staged.get('wave_side') or '未确认'}；分板：{staged.get('split') or '未确认'}。")
        def import_route():
            nonlocal current_profile,staged
            path,_=QFileDialog.getOpenFileName(d,"导入已批准工艺路线模板","","JSON (*.json)")
            if not path:return
            try:
                profile=load_profile(path)
                _,_,changes=apply_profile(values(),staged,profile)
            except (ValueError,OSError,TypeError) as exc:QMessageBox.warning(d,"工艺模板无法导入",str(exc));return
            known=sum(type(v) is bool for v in profile["flags"].values())+sum(v is not None for v in profile["settings"].values())
            if not known:
                QMessageBox.information(d,"工艺模板","模板没有明确工序参数，未采用。");return
            descriptions={**PROCESS_FIELDS,"wave_side":"波峰焊面","split":"实际分板"}
            def fmt(v):return "有/适用" if v is True else "无/不适用" if v is False else str(v or "未确认")
            lines="\n".join(f"{descriptions.get(k,k)}：{fmt(before)} → {fmt(after)}" for k,before,after in changes)
            note=(f"名称：{profile['name']}；版本：{profile['revision']}\n适用范围：{profile['scope']}\n"
                  f"明确条件 {known} 项，变更 {len(changes)} 项。未知条件保留现有值。\n{lines or '现有值均一致。'}\n"
                  "确认此已批准路线适用于当前板版本及装配变体？已确认存在的材料/工序证据仍优先，模板不代替生产验收。")
            if QMessageBox.question(d,"确认采用当前产品工艺路线",note)!=QMessageBox.StandardButton.Yes:return
            f,staged,_=apply_profile(values(),staged,profile,confirmed=True)
            for k,c in fields.items():
                c.setCurrentIndex(1 if f.get(k) is True else 2 if f.get(k) is False else 0)
            current_profile=profile;display()
        def save_route():
            name,ok=QInputDialog.getText(d,"工艺模板名称","产品族或工艺路线名称：")
            if not ok:return
            rev,ok=QInputDialog.getText(d,"工艺模板版本","已审核的路线版本/日期：")
            if not ok:return
            scope,ok=QInputDialog.getText(d,"适用范围","适用产品、版本、装配变体或产线：")
            if not ok:return
            try:profile=make_profile(name,rev,scope,values(),staged)
            except ValueError as exc:QMessageBox.warning(d,"无法保存模板",str(exc));return
            path,_=QFileDialog.getSaveFileName(d,"保存工艺路线模板","WaveCAM-工艺路线.json","JSON (*.json)")
            if not path:return
            try:write_profile(path,profile)
            except (OSError,ValueError) as exc:QMessageBox.warning(d,"无法保存模板",str(exc));return
            QMessageBox.information(d,"模板已保存","下次导入仍须确认适用于当前板版本，未确认项保持未知。")
        base=1
        info=QLabel();info.setTextFormat(Qt.TextFormat.PlainText);info.setWordWrap(True);layout.addWidget(info,base,0,1,4)
        display()
        imp=QPushButton("导入工艺路线模板");imp.setObjectName("dfmImportRouteProfile");imp.clicked.connect(import_route);layout.addWidget(imp,base+1,0,1,2)
        exp=QPushButton("保存为工艺路线模板");exp.setObjectName("dfmExportRouteProfile");exp.clicked.connect(save_route);layout.addWidget(exp,base+1,2,1,2)
        btn=QPushButton("确认并返回");btn.clicked.connect(d.accept);layout.addWidget(btn,base+2,0,1,4)
        if d.exec():
            self.extra_facts=values()
            self.route_profile=current_profile
            for field,k in ((self.wave,"wave_side"),(self.split,"split")):
                idx=field.findData(staged.get(k))
                if idx>=0:field.setCurrentIndex(idx)
            self._dirty()

    def import_panel_pair(self):
        from .archive import load_archive
        from .dfm_panel_pair import audit_panel_pair,panel_rule
        path,_=QFileDialog.getOpenFileName(self,"选择当前单板同版生产拼板","",
                                           "Gerber 压缩包 (*.zip *.rar)")
        if not path:return
        if self.split.currentData()=="不拼板":
            QMessageBox.warning(self,"工艺条件冲突","当前已明确不拼板，请先将分板方式设为未确认或实际方式。")
            return
        confirmed=QMessageBox.question(self,"确认生产拼板资料",
            "确认此拼板属于当前单板的同一版本，且为拟生产的实际拼板？仅核对本地名义阵列和几何，不采用未知分板方式或设备限值。")==QMessageBox.StandardButton.Yes
        if not confirmed:return
        try:
            panel=load_archive(path)
            report=audit_panel_pair(self.board,panel,confirmed=True)
        except (OSError,ValueError,RuntimeError,TypeError) as exc:
            QMessageBox.warning(self,"拼板资料无法核对",str(exc));return
        if not report.get("enabled"):
            QMessageBox.warning(self,"拼板无法确认","；".join(report.get("issues",[])) or "没有可靠双面配对")
            return
        self.native_panel_pair=report;self._dirty()
        r=panel_rule(report,"4.1.4b")
        QMessageBox.information(self,"名义拼板阵列核对",(str(r.measured)+"\n"+r.note) if r else "已关联同版拼板。")

    def choose_production_profile(self):
        from .dfm_profile import validated_profile,import_profile
        candidates=[x for x in self.board.layers if x.kind in ("板框","机械层","其他")]
        labels=[f"{i+1}. {x.name}" for i,x in enumerate(candidates)]
        choices=labels+["导入独立 Gerber Profile 文件","清除额外确认，恢复自动板框"]
        selected,ok=QInputDialog.getItem(self,"生产板框","选择明确的生产板框（不是装配图、锣槽示意、尺寸标注或仿真板框）。",choices,0,False)
        if not ok:return
        if selected==choices[-1]:
            self.board.confirmed_dfm_profile=None
            self._dirty();return
        try:
            if selected==choices[-2]:
                path,_=QFileDialog.getOpenFileName(self,"选择生产 Gerber Profile 文件","","Gerber (*.gbr *.gko *.gm *.ger *.art *.pho *.outline);;所有文件 (*)")
                if not path:return
                layer=import_profile(self.board,path)
            else:layer=validated_profile(self.board,candidates[labels.index(selected)])
        except (OSError,ValueError,TypeError,KeyError) as exc:
            QMessageBox.warning(self,"生产板框无法确认",str(exc));return
        bounds=layer.bounds
        desc=f"确认此闭合生产板框属于当前板版本、坐标原点及单位一致，包含所有实际外边界及开槽/内孔，且没有额外辅助图形。\n外包络名义尺寸约 {bounds.width:.3f} × {bounds.height:.3f} mm。仅影响本板评审，不改变原 Gerber 文件。"
        if QMessageBox.question(self,"确认生产板框",desc)!=QMessageBox.StandardButton.Yes:return
        self.board.confirmed_dfm_profile=layer
        self._dirty()

    def import_assembly(self):
        from .dfm_project import load_assembly
        paths=[]
        for i,title in enumerate(("选择当前产品 BOM","选择坐标文件（可取消，先关联工艺适用性）","选择物料封装规格表")):
            source,_=QFileDialog.getOpenFileName(self,title,"","表格 (*.xlsx *.csv *.tsv *.txt)")
            if not source and i!=1:return
            paths.append(source or None)
        identity_kind="code"
        try:
            from .dfm_bom import read_bom
            probe=read_bom(paths[0])
            if any(v and v!="-" for v in probe.skus.values()):
                labels=["企业物料编码（PLM）","LCSC 供应商SKU（带MPN和规格来源）"]
                choice,ok=QInputDialog.getItem(self,"物料关联键","请选择规格库实际使用的标识类型，不混用供应商SKU与企业编码。",labels,0 if probe.materials else 1,False)
                if not ok:return
                identity_kind="sku" if choice==labels[1] else "code"
        except (OSError,ValueError,TypeError):
            QMessageBox.warning(self,"关联失败","无法核对BOM标识类型。");return
        native_unit=None
        if paths[1]:
            from .dfm_project import read_rows
            try:read_rows(paths[1],("ref","x","y","angle","side"))
            except (OSError,ValueError,TypeError,KeyError,RuntimeError):
                native_unit,ok=QInputDialog.getItem(self,"原生坐标单位","标准转换模板无法识别。若为Altium/KiCad/JLC原生坐标，请明确实际坐标单位：",
                    ["mm","mil","inch"],0,False)
                if not ok:return
        note="确认BOM、物料表与当前板版本一致，明确装配状态、安装类型、实际封装属性。"
        if paths[1]:note+=(f"原生坐标单位 {native_unit}；" if native_unit else "坐标为毫米；")+"原点、X/Y轴方向与Gerber一致；角度已经是板顶视图逆时针（含底面）。不自动猜测转换。"

        else:note+="未提供坐标，只判有足够证据的适用性，不判布局。"

        if QMessageBox.question(self,"确认资料",note)!=QMessageBox.StandardButton.Yes:return
        fitted_only=False
        if any(state=="unknown" for state,_ in probe.index.values()) and not probe.dnp and not probe.issues and not probe.duplicate_refs:
            fitted_only=QMessageBox.question(self,"确认本版实装清单",
                "BOM部分记录没有明确装配状态。请仅在已有工艺/研发确认该版本BOM只包含实际计划装配的器件、无DNP项时选择是；否则按名义设计资料处理，不排除工艺。") == QMessageBox.StandardButton.Yes
        try:
            a=load_assembly(*paths,confirmed=True,board_bounds=self.board.bounds,native_unit=native_unit,identity_kind=identity_kind,fitted_only_confirmed=fitted_only)
        except (OSError,ValueError,TypeError,KeyError,RuntimeError) as exc:
            QMessageBox.warning(self,"关联失败",str(exc));return
        data=a.evidence()
        self.native_bom_scope=None
        self.native_pin_maps=[]
        self.native_smd_inventory=None
        self.full_evidence["components"]=data["components"]
        self.full_evidence.setdefault("coverage",{})["components"]=data["coverage"]["components"]
        self.full_evidence["assembly_scope"]=data["assembly_scope"]
        self.full_evidence["nominal_scope"]=data["nominal_scope"]
        self.full_evidence["coverage"]["assembly_scope"]=data["coverage"]["assembly_scope"]
        # A new body-size import is not proof that leads and full component
        # envelopes were checked; discard stale coverage across imports.
        self.full_evidence["coverage"].pop("component_envelopes",None)
        # The CAD / terminal pair mapping refers to the previous assembly
        # inventory and must not silently carry into newly imported data.
        for key in ("cad_smd_pads","electrical_terminals","electrical_pairs","cad_hole_connections","cad_sot89_pads"):
            self.full_evidence.pop(key,None)
            self.full_evidence["coverage"].pop(key,None)

        # A new component association invalidates the previous pad identity map.
        self.full_evidence.pop("smd_pads",None)
        self.full_evidence["coverage"].pop("smd_pads",None)
        self.full_evidence["assembly_issues"]=a.issues
        self._dirty()
        text=f"唯一且有规格的装配位号 {len(a.components)} / {a.fitted}；完整性 {'已确认' if a.coverage else '不完整'}。"
        text+=f"\n适用性物料关联 {len(a.scope_items)} / {a.fitted}；身份覆盖 {'完整' if a.scope_coverage else '不完整'}，各属性仍需明确。"
        text+=f"\n名义BOM规格关联 {len(a.nominal_scope_items)} / {a.nominal_count}；未确认装配状态的记录不计实装覆盖，也不用于排除工艺。"
        if a.issues:text+="\n待补："+ "；".join(a.issues[:8])
        QMessageBox.information(self,"关联结果",text)

    def import_pad_map(self):
        from .dfm_project import load_pad_map
        if not self.full_evidence.get("components"):
            QMessageBox.information(self,"焊盘映射","请先关联同版本 BOM、坐标及物料规格。")
            return
        source,_=QFileDialog.getOpenFileName(self,"选择 SMT 焊盘位号/引脚/中心坐标表","","表格 (*.xlsx *.csv *.tsv *.txt)")
        if not source:return
        note="确认焊盘映射来自同版本 CAD 数据，坐标为板顶视图 mm，原点与当前 Gerber 一致。"
        if QMessageBox.question(self,"确认资料",note)!=QMessageBox.StandardButton.Yes:return
        try:
            rows=load_pad_map(source,self.full_evidence["components"],confirmed=True,board_bounds=self.board.bounds)
        except (OSError,ValueError,TypeError,KeyError,RuntimeError) as exc:
            QMessageBox.warning(self,"映射无效",str(exc));return
        complete=QMessageBox.question(self,"确认完整性","是否包含当前板所有已装配 SMT 焊盘的精确引脚和中心坐标？部分数据选否，仍可用于风险初筛。")==QMessageBox.StandardButton.Yes
        self.full_evidence["smd_pads"]=rows
        self.full_evidence.setdefault("coverage",{})["smd_pads"]=complete
        self._dirty()
        QMessageBox.information(self,"映射结果",f"导入 {len(rows)} 个明确焊盘。")

    def show_design_rules(self):
        from .dfm_design_rules import design_rules_text
        msg=QMessageBox(self)
        msg.setWindowTitle("CAD 设计约束")
        msg.setTextFormat(Qt.TextFormat.PlainText)
        msg.setText(design_rules_text(self.board))
        msg.exec()
    def export_cad_template(self):
        from .dfm_cad_workbook import create_template
        path,_=QFileDialog.getSaveFileName(self,"保存 CAD 资料模板","CAD-evidence-template.xlsx","Excel (*.xlsx)")
        if not path:return
        try:create_template(path)
        except (OSError,ValueError,RuntimeError) as exc:QMessageBox.warning(self,"模板保存失败",str(exc));return
        QMessageBox.information(self,"已保存","按模板批量填入同版本CAD数据，完整性未确认请保留no。")
    def import_cad_workbook(self):
        from .dfm_cad_workbook import load_cad_workbook,merge_cad_workbook
        path,_=QFileDialog.getOpenFileName(self,"选择同版 CAD 资料表","","Excel (*.xlsx)")
        if not path:return
        try:parsed=load_cad_workbook(path,board_bounds=self.board.bounds)
        except (OSError,ValueError,TypeError,KeyError,RuntimeError) as exc:QMessageBox.warning(self,"CAD资料无效",str(exc));return
        count=sum(len(v) for v in parsed["records"].values())
        note=f"版本：{parsed['revision']}；共{count}条CAD记录。确认与本板同版本、同原点、顶视图毫米及真实完整性？此操作会替换之前CAD属性映射，保留BOM、坐标及工艺参数。"
        if QMessageBox.question(self,"确认本版CAD资料",note)!=QMessageBox.StandardButton.Yes:return
        self.full_evidence=merge_cad_workbook(self.full_evidence,parsed,confirmed=True)
        self._dirty()
        QMessageBox.information(self,"CAD资料已关联",f"已导入 {count} 条；重新评审自动使用匹配证据。")
    def import_evidence(self):
        from .dfm_focus import load_evidence
        path,_=QFileDialog.getOpenFileName(self,"选择当前板的结构化评审资料", "", "JSON (*.json)")
        if not path:return
        try:
            data=load_evidence(path)
        except (OSError,ValueError,TypeError,KeyError) as exc:
            QMessageBox.warning(self,"资料无效",str(exc));return
        if QMessageBox.question(self,"确认关联","请确认资料与当前板及版本一致，且完整性标记真实。是否使用？") != QMessageBox.StandardButton.Yes:return
        self.full_evidence=data;self.native_pin_maps=[];self.native_smd_inventory=None;self._dirty(preserve_ai_evidence=True)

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
        from .dfm_scope_profile import select_scope
        self.active_scope=select_scope(self.catalog,facts,self.full_evidence,self.board,self.native_panel_pair)
        self.report=review(self.board,self.catalog,facts,focus_profile=self.focus_profile,evidence=self.full_evidence,clause_profile=self.clause_profile,native_pin_maps=self.native_pin_maps,native_smd_inventory=self.native_smd_inventory,native_panel_pair=self.native_panel_pair,native_bom_scope=self.native_bom_scope)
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
            if mode == 1 and not self.inline:
                from .dfm_review_style import unresolved
                if not unresolved(("本地工艺",item["title"],result.status,ai.state if ai else "",self.manual.get(id,("未评审",""))[0],"")):
                    continue
            if mode==2 and id not in self.manual:continue
            if mode==3 and not item["check"]:continue
            if mode==4 and (not ai or ai.state not in RISK_STATES):continue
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
        return (pending, sum(a.state in RISK_STATES for a in self.advice.values()),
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
