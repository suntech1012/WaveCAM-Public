"""Explicit selection + exact request preview before rich evidence leaves WaveCAM."""
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QListWidget,QFileDialog,
    QCheckBox,QMessageBox,QAbstractItemView,QTabWidget)
from .dfm_ai import AiReviewDialog,response_text
from .dfm_assembly_ui import EvidenceView
from .dfm_deep_ai import (GUIDANCE,DeepEvidence,selected_sources,read_bom,read_photo,capture_views,rule_packet,parse_result)

class Selection(QDialog):
    def __init__(self,parent,board,report,process,profile_loader):
        super().__init__(parent);self.setWindowTitle("AI 深度复核 · 资料选取")
        self.resize(760,570);self.board=board;self.report=tuple(report);self.process=process;self.loader=profile_loader
        self.bom=None;self.photos=[];layout=QVBoxLayout(self)
        label=QLabel("先选1–10条要复核的规则。可附完整Gerber文本、BOM可见值、自动生成正反面2D/实物仿真图、额外3D/装配PNG/JPEG。只有下一步预览后确认才发送。")
        label.setWordWrap(True);layout.addWidget(label)
        self.rules=QListWidget();self.rules.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        for item,result in self.report:self.rules.addItem(f"{item['id']} · {item['title']} · {result.status}")
        layout.addWidget(self.rules,1)
        self.raw=QCheckBox("附当前已载入图层的完整Gerber及钻孔（敏感原始设计）");layout.addWidget(self.raw)
        self.render=QCheckBox("附正反面2D分层与实物仿真4张图（非完整三维几何）");layout.addWidget(self.render)
        self.info=QLabel("未选 BOM 或外部图像");self.info.setWordWrap(True);layout.addWidget(self.info)
        buttons=QHBoxLayout();b=QPushButton("选BOM");b.clicked.connect(self.pick_bom);buttons.addWidget(b)
        b=QPushButton("选额外3D/装配图");b.clicked.connect(self.pick_photos);buttons.addWidget(b);layout.addLayout(buttons)
        b=QPushButton("预览完整请求");b.clicked.connect(self.preview);layout.addWidget(b)
        b=QPushButton("取消");b.clicked.connect(self.reject);layout.addWidget(b)
    def info_text(self):
        self.info.setText("BOM："+(Path(self.bom).name if self.bom else "未选")+"；图像："+("、".join(Path(p).name for p in self.photos) or "未选"))
    def pick_bom(self):
        path,_=QFileDialog.getOpenFileName(self,"选择允许发送的BOM","","BOM (*.csv *.tsv *.xlsx)")
        if path:self.bom=path;self.info_text()
    def pick_photos(self):
        paths,_=QFileDialog.getOpenFileNames(self,"选择允许发送的仿真/装配图","","图片 (*.png *.jpg *.jpeg)")
        if paths:self.photos=paths;self.info_text()
    def preview(self):
        indexes=[x.row() for x in self.rules.selectedIndexes()]
        if not 1<=len(indexes)<=10:
            QMessageBox.warning(self,"范围不正确","请选择1到10项规则");return
        try:
            rules=tuple(rule_packet(*self.report[i]) for i in indexes)
            texts=selected_sources(self.board) if self.raw.isChecked() else []
            if self.bom:texts.append(read_bom(self.bom))
            photos=capture_views(self.board) if self.render.isChecked() else []
            photos.extend(("外部图像 "+Path(p).name,read_photo(p)) for p in self.photos)
            e=DeepEvidence(rules,tuple(texts),tuple(photos),self.process)
            e.summary()
            d=Review(self,e,self.loader);d.exec()
        except (ValueError,OSError,UnicodeError,TypeError,KeyError,RuntimeError) as ex:
            QMessageBox.warning(self,"资料准备失败",str(ex)+"；未发送。")
class Review(AiReviewDialog):
    def __init__(self,parent,evidence,profile_loader):
        super().__init__(parent,"确认向所示模型发送完整资料（一次）");self.evidence=evidence
        self.setWindowTitle("AI 深度复核 · 发送前确认");self.resize(1000,730)
        layout=QVBoxLayout(self);layout.addWidget(self.target)
        label=QLabel("以下为准确请求文本及图像。可能包含企业设计/物料信息，请核对接收方与每张图。发送后无法撤回；不会自动写入正式DFM通过。")
        label.setWordWrap(True);layout.addWidget(label)
        tabs=QTabWidget();self.preview.setPlainText("【固定指令】\n"+GUIDANCE+"\n\n【请求文本】\n"+evidence.summary());tabs.addTab(self.preview,"实际请求全文")
        for i,(name,p) in enumerate(evidence.photos):tabs.addTab(EvidenceView(p),f"I{i+1} {name}")
        tabs.addTab(self.output,"AI意见");layout.addWidget(tabs,1)
        self.tabs=tabs;self.output_tab=tabs.count()-1
        self.status.setText("确认后一次性发送，未确认前不POST。");layout.addWidget(self.status);layout.addLayout(self.controls)
        self.prepare(profile_loader,evidence.blocks,GUIDANCE)
    def display_response(self,raw):
        data=parse_result(response_text(raw,self.profile.protocol,structured=True),[x["id"] for x in self.evidence.rules])
        text="\n\n".join(f"{p['id']} · {p['state']}\n观察：{p['observation']}\n问题：{p['problem']}\n改善：{p['improvement']}\n待补：{p['next_evidence']}" for p in data)
        self.output.setPlainText(text.replace(self.profile.key,"[已隐藏]"));self.tabs.setCurrentIndex(self.output_tab)
        self.status.setText("深度复核仅提供证据与候选意见；不会改动本地评审通过率。")
