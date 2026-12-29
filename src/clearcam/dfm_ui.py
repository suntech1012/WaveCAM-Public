import csv
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QFrame, QTabBar, QPlainTextEdit, QSizePolicy, QGridLayout
from .dfm_review_style import BoardMark, Metric, METRICS, STYLE, bucket, category, unresolved, rule_stats
from .ui_theme import SPACE
from hashlib import sha256
from collections import Counter
from pathlib import Path
from PySide6.QtWidgets import QComboBox, QCheckBox, QHeaderView, QScrollArea, QWidget
from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtWidgets import (QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)
from .dfm import HEAD, analyze, load_rules
from .dfm_ai import load_profile
from .dfm_batch_ai import BatchReview, prepare_batches, NEEDS_HUMAN, CLEAR, grouped_evidence, review_route, ai_candidates
from .dfm_ai import request_parts
from .dfm_bom import BomError, read_bom, review_rows
from .dfm_company import default_catalog, load_catalog
from .dfm_scope_profile import scope_note
from .dfm_company_ui import CompanyPane, _display_text
from .model import Component

DFM_REVIEW_TITLE = "DFM 评审"

def export(path, rows):
    def safe(v):
        if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + v
        return v

    with open(path, "w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(HEAD)
        writer.writerows(["未配置" if j == 3 and v is None else safe(v)
                          for j, v in enumerate(row)] for row in rows)

def show_dfm(window, *, advanced=False, focused=False):
    if focused:
        from .dfm_focus import default_focus_profile, load_focus_profile
        focus = default_focus_profile()
        if focus.is_file():
            try:
                profile = load_focus_profile(focus)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                QMessageBox.warning(window, "Focus profile", str(exc))
                return
            from .dfm_focus_ui import show_focus
            return show_focus(window, profile, lambda: show_dfm(window, advanced=True))

    try:
        data = load_rules()
    except (ValueError, OverflowError, OSError) as exc:
        QMessageBox.warning(window, "dfm.json 无效", str(exc))
        return
    rows = []
    geometry_rows = []
    bom_rows = []
    bom_result = None
    dialog = QDialog(window)
    flags = Qt.WindowType
    dialog.setWindowFlags(flags.Window | flags.WindowTitleHint | flags.WindowSystemMenuHint
                          | flags.WindowMinimizeButtonHint | flags.WindowMaximizeButtonHint
                          | flags.WindowCloseButtonHint)
    dialog.setWindowModality(Qt.WindowModality.WindowModal)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.setWindowTitle(DFM_REVIEW_TITLE)
    dialog.resize(1100, 760)
    outer = QVBoxLayout(dialog)
    dialog.setObjectName("dfmReview")
    dialog.setStyleSheet(STYLE)
    outer.setContentsMargins(0,0,0,0)
    outer.setSpacing(0)
    board = window.board
    from .odb_bom import evidence_rows as embedded_bom_rows
    reported_bom = getattr(board,"reported_bom",None)
    bom_rows[:] = embedded_bom_rows(reported_bom)
    from .odb_toeprints import evidence_rows as odb_pin_rows
    from .odb_pin_features import evidence_rows as odb_feature_rows
    design_rows = odb_pin_rows(getattr(board, 'reported_odb_pins', None)) + odb_feature_rows(getattr(board, 'reported_odb_features', None))
    board_layers = getattr(board, "layers", ()) or ()
    board_name = getattr(board, "name", "") or "未命名板"
    banner = QFrame()
    banner.setObjectName("banner")
    controls = QHBoxLayout(banner)
    controls.setContentsMargins(SPACE["lg"], SPACE["md"], SPACE["lg"], SPACE["md"])
    controls.setSpacing(SPACE["md"])
    controls.addWidget(BoardMark(32))
    titles = QVBoxLayout()
    titles.setSpacing(1)
    headline = QLabel("DFM 评审")
    headline.setObjectName("headline")
    titles.addWidget(headline)
    board_text = QLabel()
    board_text.setTextFormat(Qt.TextFormat.PlainText)
    board_text.setText(f"{Path(board_name).name}   ·   {len(board_layers)} 个图层")
    from .archive import related_evidence_text, related_evidence_path
    archive_evidence=related_evidence_text(getattr(board,"reported_archive_evidence",[]))
    board_text.setToolTip(board_text.text()+("\n"+archive_evidence if archive_evidence else ""))
    board_text.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
    titles.addWidget(board_text)
    controls.addLayout(titles,1)
    start = QPushButton("开始评审")
    start.setObjectName("dfmStart")
    start.setProperty("accent", True)
    start.setAutoDefault(False)
    options = QPushButton("工艺参数")
    options.setCheckable(True)
    import_local = QPushButton("导入工艺清单")
    close = QPushButton("关闭")
    close.clicked.connect(dialog.reject)
    close.setObjectName("closeReview")
    summary = QLabel("准备就绪" if board_layers else "尚无图层")
    summary.setObjectName("dfmSummary")
    controls.addWidget(summary)

    label = QLabel()
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QScrollArea.Shape.NoFrame)
    outer.addWidget(scroll, 1)
    body = QWidget()
    scroll.setWidget(body)
    outer.insertWidget(0,banner)
    body.setObjectName("reviewBody")
    layout = QVBoxLayout(body)
    layout.setContentsMargins(SPACE["lg"], SPACE["md"], SPACE["lg"], SPACE["md"])
    layout.setSpacing(SPACE["sm"])
    tools = QFrame()
    tools.setObjectName("tools")
    toolbar = QHBoxLayout(tools)
    toolbar.setContentsMargins(SPACE["md"], SPACE["sm"], SPACE["md"], SPACE["sm"])
    toolbar.setSpacing(SPACE["xs"])
    layout.addWidget(tools)
    params = QWidget()
    param_layout = QVBoxLayout(params)
    param_layout.setContentsMargins(0, 0, 0, 0)
    ipc_params = QHBoxLayout()
    ipc_params.addWidget(QLabel("几何预检等级"))
    grade = QComboBox()
    grade.setObjectName('dfmGrade')
    grade.addItems(["未选等级", "Class 1", "Class 2", "Class 3 外层名义筛查（0.050 mm）"])
    grade.setCurrentIndex(2)
    ordinary = QCheckBox("确认普通圆形镀通孔 PTH，未填塞、未盖镀")
    ipc_params.addWidget(grade)
    ipc_params.addWidget(ordinary)
    ipc_params.addStretch()
    param_layout.addLayout(ipc_params)
    layout.addWidget(params)
    params.hide()
    approved_hole_gap=None
    hole_limit_button=QPushButton("批准孔间净距：未配置")
    hole_limit_button.setObjectName("dfmApprovedHoleGap")
    hole_limit_button.setToolTip("适用于当前板及全部相关已载入通孔的正式机械边缘净距。仅影响此项名义预审。")
    param_layout.addWidget(hole_limit_button)
    def choose_hole_limit():
        nonlocal approved_hole_gap
        from PySide6.QtWidgets import QInputDialog
        from .dfm_hole_limit import validate_limit
        raw,ok=QInputDialog.getText(dialog,"批准孔间净距（mm）","输入当前版批准的统一最小机械孔边净距（mm），留空清除：",text=str(approved_hole_gap["min_mm"]) if approved_hole_gap else "")
        if not ok:return
        if not raw.strip():
            approved_hole_gap=None;hole_limit_button.setText("批准孔间净距：未配置");refresh();return
        try:v=float(raw)
        except ValueError:QMessageBox.warning(dialog,"限值无效","请输入真实正数毫米值。");return
        source,ok=QInputDialog.getText(dialog,"批准限值来源","当前版适用的规范/采购文件及版本、条款：",text=approved_hole_gap["source"] if approved_hole_gap else "")
        if not ok:return
        info=dict(min_mm=v,source=source,confirmed=True,all_pairs=True)
        try:validate_limit(info)
        except ValueError as e:QMessageBox.warning(dialog,"限值未采用",str(e));return
        if QMessageBox.question(dialog,"确认当前版批准范围",f"确认 {v:g} mm 来源于当前版批准文件，统一适用于全部相关通孔孔对，所有相关通孔文件均已载入？\n仅判名义机械净距，不代表成品验收。")!=QMessageBox.StandardButton.Yes:return
        approved_hole_gap=info;hole_limit_button.setText(f"批准孔间净距：{v:g} mm（当前板）");refresh()
    hole_limit_button.clicked.connect(choose_hole_limit)
    from .dfm_mask_bridge import load_saved as load_mask_approved,save_current as save_mask_approved
    approved_mask_bridge=load_mask_approved(window.board)
    mask_limit_button=QPushButton(f"批准阻焊桥：{approved_mask_bridge['min_mm']:g} mm（当前板）" if approved_mask_bridge else "批准阻焊桥：未配置（有公开参考预检）")
    mask_limit_button.setObjectName("dfmApprovedMaskBridge")
    param_layout.addWidget(mask_limit_button)
    def choose_mask_limit():
        nonlocal approved_mask_bridge
        from PySide6.QtWidgets import QInputDialog
        from .dfm_mask_bridge import validate_approved,REFERENCE_MM
        raw,ok=QInputDialog.getText(dialog,"批准独立阻焊开窗净距","输入当前板统一的独立开窗最小净距（mm），留空清除：",text=str(approved_mask_bridge["min_mm"] if approved_mask_bridge else REFERENCE_MM))
        if not ok:return
        if not raw.strip():
            approved_mask_bridge=None
            save_mask_approved(window.board,None)
            mask_limit_button.setText("批准阻焊桥：未配置（有公开参考预检）")
            refresh();return
        try:v=float(raw)
        except ValueError:QMessageBox.warning(dialog,"限值无效","请输入有效毫米值。");return
        source,ok=QInputDialog.getText(dialog,"批准依据","输入当前板适用的已确认设计预检依据、文件版本：",text=approved_mask_bridge["source"] if approved_mask_bridge else "")
        if not ok:return
        info=dict(min_mm=v,source=source,confirmed=True)
        try:validate_approved(info)
        except ValueError as e:QMessageBox.warning(dialog,"限值未采用",str(e));return
        if QMessageBox.question(dialog,"确认当前板适用范围",f"确认 {v:g} mm 为本次已批准的名义独立开窗净距限值，两面阻焊数据完整？\n仅评审独立开窗之间净距，不判合并开窗是否适用、焊盘级阻焊桥或成品验收。")!=QMessageBox.StandardButton.Yes:return
        approved_mask_bridge=info
        save_mask_approved(window.board,info)
        mask_limit_button.setText(f"批准阻焊桥：{v:g} mm（当前板）")
        refresh()
    mask_limit_button.clicked.connect(choose_mask_limit)
    from .dfm_copper_gap_limit import load_saved as load_copper_approved,save_current as save_copper_approved
    approved_copper_gap=load_copper_approved(window.board)
    copper_limit_button=QPushButton(f"批准同层铜净距：{approved_copper_gap['min_mm']:g} mm（当前板）" if approved_copper_gap else "批准同层铜净距：未配置（有公开参考预检）")
    copper_limit_button.setObjectName("dfmApprovedCopperGap")
    param_layout.addWidget(copper_limit_button)
    def choose_copper_limit():
        nonlocal approved_copper_gap
        from PySide6.QtWidgets import QInputDialog
        from .dfm_copper_gap_limit import validate,REFERENCE_MM
        raw,ok=QInputDialog.getText(dialog,"批准同层独立铜净距","当前板统一最小独立铜面净距（mm），留空清除：",text=str(approved_copper_gap["min_mm"] if approved_copper_gap else REFERENCE_MM))
        if not ok:return
        if not raw.strip():
            approved_copper_gap=None;save_copper_approved(window.board,None)
            copper_limit_button.setText("批准同层铜净距：未配置（有公开参考预检）");refresh();return
        try:v=float(raw)
        except ValueError:QMessageBox.warning(dialog,"限值无效","请输入有效毫米值。");return
        source,ok=QInputDialog.getText(dialog,"批准依据","当前板同层独立铜面设计预检依据（非异网电气间隙）：",text=approved_copper_gap["source"] if approved_copper_gap else "")
        if not ok:return
        info=dict(min_mm=v,source=source,confirmed=True,all_layers=True)
        try:validate(info)
        except ValueError as e:QMessageBox.warning(dialog,"限值未采用",str(e));return
        if QMessageBox.question(dialog,"当前板批准范围",f"确认 {v:g} mm 为当前板名义独立铜面净距限值，所有相关铜层已经载入？\n不判异网电气安全间隙及成品验收。")!=QMessageBox.StandardButton.Yes:return
        approved_copper_gap=info;save_copper_approved(window.board,info)
        copper_limit_button.setText(f"批准同层铜净距：{v:g} mm（当前板）");refresh()
    copper_limit_button.clicked.connect(choose_copper_limit)


    approved_stencil=None
    stencil_limit_button=QPushButton("批准钢网参数：未配置")
    stencil_limit_button.setObjectName("dfmApprovedStencil")
    param_layout.addWidget(stencil_limit_button)
    def choose_stencil_limit():
        nonlocal approved_stencil
        from PySide6.QtWidgets import QInputDialog
        from .dfm_stencil_direct import validate, fingerprint
        raw,ok=QInputDialog.getText(dialog,"批准当前板钢网专项参数","输入统一厚度(mm),最小面积比(无量纲),最小独立孔净距(mm)，英文逗号分隔；留空清除：",
              text=",".join(str(approved_stencil[k]) for k in ("thickness_mm","area_ratio_min","web_min_mm")) if approved_stencil else "")
        if not ok:return
        if not raw.strip():
            approved_stencil=None;stencil_limit_button.setText("批准钢网参数：未配置");refresh();return
        try:t,a,w=map(float,raw.split(","))
        except ValueError:QMessageBox.warning(dialog,"无效参数","请输入3个正数，英文逗号分隔。");return
        source,ok=QInputDialog.getText(dialog,"批准依据","当前板适用的钢网规格/工艺文件及版本：",text=approved_stencil["source"] if approved_stencil else "")
        if not ok:return
        info=dict(thickness_mm=t,area_ratio_min=a,web_min_mm=w,source=source,uniform=True,confirmed=True,board_key=fingerprint(window.board))
        try:validate(window.board,info)
        except ValueError as e:QMessageBox.warning(dialog,"限值未采用",str(e));return
        if QMessageBox.question(dialog,"确认当前板钢网参数",f"确认当前板全部已载入相关钢网统一厚度 {t:g} mm，且批准面积比≥{a:g}、独立孔净距≥{w:g} mm？\n若正反面厚度不同、阶梯钢网或限值不同，请勿采用。仅作名义设计几何判断。")!=QMessageBox.StandardButton.Yes:return
        approved_stencil=info;stencil_limit_button.setText(f"批准钢网参数：{t:g} mm / {a:g} / {w:g} mm");refresh()
    stencil_limit_button.clicked.connect(choose_stencil_limit)
    options.toggled.connect(params.setVisible)
    table = QTableWidget(len(rows), len(HEAD))
    table.setObjectName("dfmIpcTable")
    table.setMinimumHeight(0)
    table.setParent(body)
    table.setHorizontalHeaderLabels(HEAD)
    for col in (4, 5, 6, 7, 9, 10, 11):
        table.setColumnHidden(col, True)
    table.hide()
    ipc_detail = QPlainTextEdit()
    ipc_detail.setObjectName("dfmEvidence")
    ipc_detail.setReadOnly(True)
    ipc_detail.setFixedHeight(max(84,dialog.fontMetrics().height()*4+18))

    ipc_detail.hide()
    layout.addWidget(ipc_detail)
    table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    bom_hint = QLabel()
    bom_hint.setObjectName("ready")
    bom_hint.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred)
    def readiness():
        if bom_result:
            bom = f"BOM {bom_result.lines} 行"
        elif reported_bom and reported_bom.get("status")!="ambiguous":
            bom = f"内嵌 BOM {reported_bom['source_records']} 条（设计证据）"
        elif reported_bom:
            bom = "内嵌 BOM 版本待确认"
        else:
            bom = "BOM 可选"
        components = getattr(board, "components", ()) or ()
        coords = f"坐标 {len(components)} 项" if components else "无坐标"
        source = "IPC 预检" if data["source"]=="IPC 刚性板预审" else "本地 JSON"
        bom_hint.setText(f"{source}    ·    {coords}    ·    {bom}")
        paste_note="；".join(("顶面" if k=="top" else "底面")+f"明确空钢网：{v}" for k,v in getattr(board,"explicit_empty_paste",{}).items()) if board else ""
        bom_hint.setToolTip(bom_hint.text()+"\n"+data["source"]+("\n"+paste_note+"（不代表无贴装工序）" if paste_note else ""))
        import_local.setText("更换清单" if pane else "导入清单")

    started = False
    pane = None
    batch = BatchReview(dialog)
    last_batch = None
    ai_status = QLabel("")
    ai_status.setTextFormat(Qt.TextFormat.PlainText)
    ai_status.setWordWrap(True)
    layout.addWidget(ai_status)
    ai_status.hide()
    # Keep engineering result table readable even with more specialist checks.
    specialist_grid=QGridLayout()
    specialist_grid.setContentsMargins(0,0,0,0)
    specialist_grid.setHorizontalSpacing(SPACE["xs"])
    specialist_grid.setVerticalSpacing(SPACE["xs"])
    specialist_grid.setColumnStretch(0,1)
    specialist_grid.setColumnStretch(1,1)
    layout.addLayout(specialist_grid)
    def add_specialist(button,r,c,span=1):
        button.setMinimumWidth(0)
        button.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Fixed)
        specialist_grid.addWidget(button,r,c,1,span)
    direct_button = QPushButton("专项判定汇总")
    direct_button.setObjectName("dfmDirectGeometry")
    direct_button.setToolTip("统一查看所有独立专项、筛选和CSV导出，不更改原评审父项分母。")
    direct_button.hide()
    add_specialist(direct_button,0,0,1)
    direct_results=[]
    def specialist_groups():
        return (("Gerber几何",direct_results),("Mark",mark_results),("密脚DIP",dip_results),
                ("SMT/DIP净距",smt_dip_results),("ICT测试点",ict_results),("钢网及CAD意图",stencil_results))
    def show_direct():
        from .dfm_specialist_ui import SpecialistDialog
        SpecialistDialog(dialog,window.board.name,specialist_groups()).exec()
    direct_button.clicked.connect(show_direct)
    mark_button=QPushButton("Mark 专项 · 六项独立判定")
    mark_button.setObjectName("dfmMarkDirect")
    mark_button.setToolTip("分开显示存在/数量/铜圆/开窗/板边/布局；原完整工艺规则仍保留。")
    mark_button.hide()
    add_specialist(mark_button,0,1,1)
    mark_results=[]
    def show_mark_direct():
        QMessageBox.information(dialog,"Mark 专项设计初筛（六个子项）",
            "\n\n".join(f"{r.title} · {r.status}\n{r.measured}\n{r.detail}" for r in mark_results))
    mark_button.clicked.connect(show_mark_direct)
    dip_button=QPushButton("密脚 DIP 专项 · 五项独立判定")
    dip_button.setObjectName("dfmDenseDipDirect")
    dip_button.setToolTip("密脚识别/节距/排列轴/过炉夹角/末端盗锡，已测量与通过分开统计。")
    dip_button.hide()
    add_specialist(dip_button,1,0,1)
    dip_results=[]
    def show_dip_direct():
        QMessageBox.information(dialog,"密脚DIP专项设计初筛（五个子项）",
            "\n\n".join(f"{r.title} · {r.status}\n{r.measured}\n{r.detail}" for r in dip_results))
    dip_button.clicked.connect(show_dip_direct)
    smt_dip_button=QPushButton("SMT/DIP 专项 · 四项独立判定")
    smt_dip_button.setObjectName("dfmSmtDipDirect")
    smt_dip_button.setToolTip("明确X2焊盘类别、两面最短名义净距；实装本体工艺净距另核。")
    smt_dip_button.hide()
    add_specialist(smt_dip_button,1,1,1)
    smt_dip_results=[]
    def show_smt_dip_direct():
        QMessageBox.information(dialog,"SMT/DIP净距设计初筛",
            "\n\n".join(f"{r.title} · {r.status}\n{r.measured}\n{r.detail}" for r in smt_dip_results))
    smt_dip_button.clicked.connect(show_smt_dip_direct)
    ict_button=QPushButton("ICT 测试点 · 六项独立判定")
    ict_button.setObjectName("dfmIctDirect")
    ict_button.setToolTip("明确源测试点、露铜接触、尺寸、同面中心距、板边距及实际工艺证据。")
    ict_button.hide()
    add_specialist(ict_button,2,0,1)
    ict_results=[]
    def show_ict_direct():
        QMessageBox.information(dialog,"ICT 测试点专项设计初筛",
            "\n\n".join(f"{r.title} · {r.status}\n{r.measured}\n{r.detail}" for r in ict_results))
    ict_button.clicked.connect(show_ict_direct)
    stencil_button=QPushButton("钢网 · 六项独立判定")
    stencil_button.setObjectName("dfmStencilDirect")
    stencil_button.setToolTip("两面独立孔净距及面积比、同版CAD需浆焊盘与无Paste测试点；无批准参数时只展示测量。")
    stencil_button.hide()
    add_specialist(stencil_button,2,1,1)
    stencil_results=[]
    def show_stencil_direct():
        QMessageBox.information(dialog,"钢网专项设计初筛",
            "\n\n".join(f"{r.title} · {r.status}\n{r.measured}\n{r.detail}" for r in stencil_results))
    stencil_button.clicked.connect(show_stencil_direct)
    deep_button=QPushButton("AI 深度复核（可附Gerber/BOM/图像）")
    deep_button.setObjectName("dfmDeepEvidence")
    deep_button.setToolTip("选条目和完整资料，核对接收方及发送内容后一次性发送；默认不发送原始资料。")
    deep_button.hide()
    add_specialist(deep_button,3,0,2)
    def open_deep():
        if pane is None or pane.dirty:return
        from .dfm_deep_ai_ui import Selection
        d=Selection(dialog,window.board,pane.report,pane.review_context(),current_profile)
        d.exec()
    deep_button.clicked.connect(open_deep)
    evidence_summary = QLabel("")
    evidence_summary.setTextFormat(Qt.TextFormat.PlainText)
    evidence_summary.setWordWrap(True)
    param_layout.addWidget(evidence_summary)
    if archive_evidence:
        dossier=QLabel("压缩包内相关资料（仅发现，未采用）：\n"+archive_evidence)
        dossier.setObjectName("dfmArchiveEvidence")
        dossier.setTextFormat(Qt.TextFormat.PlainText)
        dossier.setWordWrap(True)
        param_layout.addWidget(dossier)
    evidence_export = QPushButton("导出未闭环资料清单")
    evidence_export.setObjectName("dfmEvidenceExport")
    evidence_export.setEnabled(False)
    evidence_export.setToolTip("按同类资料整理未闭环本地规则；仍保留每条规则，不等于已通过。")
    param_layout.addWidget(evidence_export)
    source_audit_button=QPushButton("核对同版 BOM / 坐标 / Gerber")
    source_audit_button.setObjectName("dfmSourceAudit")
    source_audit_button.setToolTip("仅本地核对位号、明确单位和同面源焊盘范围，不自动采用生产物料或旋转。")
    param_layout.addWidget(source_audit_button)
    source_audit_rows=[]
    source_audit_report=None
    verified_parts_path=None
    verified_parts_binding=None
    parts_button=QPushButton("导入器件规格库")
    parts_button.setObjectName("dfmVerifiedParts")
    parts_button.setToolTip("可选：已核验的 LCSC SKU 或企业物料编码、制造商料号、名义封装、范围及来源；仅本地使用。")
    param_layout.addWidget(parts_button)
    parts_clear=QPushButton("移除器件库")
    parts_clear.setObjectName("dfmVerifiedPartsClear")
    parts_clear.setEnabled(False)
    param_layout.addWidget(parts_clear)
    cad_audit_button=QPushButton("导入同版 KiCad CAD")
    cad_audit_button.setObjectName("dfmNativeCadAudit")
    cad_audit_button.setEnabled(True)
    cad_audit_button.setToolTip("无需先导入 BOM/CPL。确认与当前 Gerber 同版和原点后，采用设计焊盘和孔属性；不推断实装。")
    param_layout.addWidget(cad_audit_button)
    def reset_parts_audit():
        nonlocal source_audit_report
        source_audit_report=None
        if pane is not None and pane.native_bom_scope is not None:
            pane.native_bom_scope=None
            pane._dirty()
        source_audit_rows.clear()
        cad_audit_button.setEnabled(True)
        if pane is not None and (pane.native_pin_maps or pane.native_smd_inventory):
            pane.native_pin_maps=[]
            pane.native_smd_inventory=None
            pane._dirty()
        update_table()
        update_summary()
    def choose_verified_parts():
        nonlocal verified_parts_path,verified_parts_binding
        from .dfm_t21_parts import verified_parts
        from .dfm_t21_scope import _file
        file,_=QFileDialog.getOpenFileName(dialog,"选择已审核的器件规格库","","规格库 (*.csv *.tsv)")
        if not file:return
        try:
            binding=_file(file)
            verified_parts(file)
            if _file(file)!=binding:raise ValueError('器件库在读取期间已修改')
        except (OSError,ValueError) as exc:
            QMessageBox.warning(dialog,"器件库无效",str(exc));return
        if QMessageBox.question(dialog,"确认器件库证据","确认该库的编码、制造商料号、名义封装、分类及来源已经核验，并适用于当前料号版本？仅作名义焊盘规则判断，不代表实装或制造公差。")!=QMessageBox.StandardButton.Yes:return
        verified_parts_path=file
        verified_parts_binding=binding
        parts_button.setText("器件库："+Path(file).name)
        parts_clear.setEnabled(True)
        reset_parts_audit()
    def clear_verified_parts():
        nonlocal verified_parts_path,verified_parts_binding
        verified_parts_path=None
        verified_parts_binding=None
        parts_button.setText("导入器件规格库")
        parts_clear.setEnabled(False)
        reset_parts_audit()
    parts_button.clicked.connect(choose_verified_parts)
    parts_clear.clicked.connect(clear_verified_parts)
    def source_audit():
        nonlocal source_audit_report
        from PySide6.QtWidgets import QInputDialog
        from .dfm_source_association import audit_sources, evidence_rows
        bom,_=QFileDialog.getOpenFileName(dialog,"选择同版 BOM",related_evidence_path(board,"bom"),"BOM (*.xlsx *.csv *.tsv)")
        if not bom:return
        cpl,_=QFileDialog.getOpenFileName(dialog,"选择 Altium / KiCad / JLC 坐标文件",related_evidence_path(board,"placement"),"坐标 (*.csv *.tsv *.txt)")
        if not cpl:return
        unit,ok=QInputDialog.getItem(dialog,"明确坐标单位","选择文件实际使用的单位（不会猜测）：",["mm","mil","inch"],0,False)
        if not ok:return
        confirmed=QMessageBox.question(dialog,"确认同版资料",
            "确认 BOM、坐标和当前 Gerber 属于同一板版本，坐标原点及 X/Y 轴与板顶视图一致？"
            "不确认仍可核对位号，但不会采用对应位置。")==QMessageBox.StandardButton.Yes
        try:
            if verified_parts_path is not None:
                from .dfm_t21_scope import _file
                if _file(verified_parts_path)!=verified_parts_binding:
                    raise ValueError('器件库已修改，请重新导入并确认')
            report=audit_sources(board,bom,cpl,unit=unit,confirmed=confirmed,verified_parts_path=verified_parts_path,parts_confirmed=verified_parts_path is not None)
        except (OSError,ValueError,OverflowError,TypeError) as exc:
            QMessageBox.warning(dialog,"资料核对失败",str(exc));return
        source_audit_report=report
        if pane is not None and pane.native_bom_scope is not None:
            from .dfm_t21_scope import _file
            try:same_bom=pane.native_bom_scope["files"][0]==_file(bom)
            except (OSError,ValueError,TypeError):same_bom=False
            if not same_bom:
                pane.native_bom_scope=None
                pane._dirty()
        if pane is not None and (pane.native_pin_maps or pane.native_smd_inventory):
            pane.native_pin_maps=[]
            pane.native_smd_inventory=None
            pane._dirty()
        source_audit_rows[:]=evidence_rows(report)
        cad_audit_button.setEnabled(True)
        update_table()
        update_summary()
        QMessageBox.information(dialog,"同版资料核对", "\n".join(row[8] for row in source_audit_rows))
    source_audit_button.clicked.connect(source_audit)
    def native_cad_audit():
        from PySide6.QtWidgets import QInputDialog
        from .dfm_source_association import evidence_rows as source_rows
        from .dfm_kicad_cad import audit_cad, evidence_rows as cad_rows
        file,_=QFileDialog.getOpenFileName(dialog,"选择当前板同版本 KiCad CAD",related_evidence_path(board,"cad"),"KiCad PCB (*.kicad_pcb)")
        if not file:return
        selected,ok=QInputDialog.getItem(dialog,"KiCad 原点","Gerber 导出时使用的实际原点：",
              ["板原点（绝对）","钻孔/贴装辅助原点"],0,False)
        if not ok:return
        standalone=source_audit_report is None
        msg=("确认 KiCad CAD 属于当前 Gerber 的同一版本，选定导出原点正确？"
             "仅核对设计铜焊盘及钻孔，不推断实装 BOM 或工艺。" if standalone else
             "确认 KiCad CAD 属于当前 Gerber 和 BOM/CPL 的同一版本，选定导出原点正确？")
        confirmed=QMessageBox.question(dialog,"核对版本和原点",
              msg+"将按 KiCad 的 Y-down 到板顶视图转换核对；不会采用未确认的偏移或镜像。")==QMessageBox.StandardButton.Yes
        # CAD-only evidence is independently useful. Never manufacture an
        # assembly source report: empty source records do not mean no parts.
        source=source_audit_report if not standalone else dict(confirmed_scope=confirmed,records=[],bom_only=[],standalone_cad=True)
        try:
            report=audit_cad(board,source,file,origin_mode="board" if selected.startswith("板原点") else "aux",confirmed=confirmed)
        except (OSError,ValueError,OverflowError,TypeError) as exc:
            QMessageBox.warning(dialog,"CAD 核对失败",str(exc));return
        if not standalone:
            source_audit_report["native_cad_explained"]=sum(report["explained"].values())
        if pane is not None:
            new_maps=report.get("design_pin_maps",[]) if confirmed else []
            inventory=report.get("design_smd_inventory") if confirmed else None
            if new_maps!=pane.native_pin_maps or inventory!=pane.native_smd_inventory:
                pane.native_pin_maps=new_maps
                pane.native_smd_inventory=inventory
                pane._dirty()
        source_audit_rows[:]=(source_rows(source_audit_report) if not standalone else [])+cad_rows(report)
        update_table()
        update_summary()
        QMessageBox.information(dialog,"CAD 同版核对","\n".join(row[8] for row in cad_rows(report)))
    cad_audit_button.clicked.connect(native_cad_audit)
    def save_evidence_requests():
        if pane is None or pane.dirty:return
        from .dfm_review_style import criterion_groups
        from .dfm_worklist import (collect_unified_requests,save_unified_requests,
                                   dependency_matrix,collect_bundle_requests,save_bundle_requests)
        entries=list(unified_rows("all"))
        criteria=criterion_groups(entries)
        requests=collect_unified_requests(entries,pane.report,groups=criteria)
        filename,selected=QFileDialog.getSaveFileName(dialog,"导出待补资料清单","DFM-待补资料.csv",
                "资料包汇总 CSV (*.csv);;逐项明细 CSV (*.csv)")
        if filename:
            try:
                if selected.startswith("资料包汇总"):
                    save_bundle_requests(filename,collect_bundle_requests(requests,dependency_matrix(criteria,pane.report)))
                else:save_unified_requests(filename,requests)
            except OSError as exc:QMessageBox.warning(dialog,"导出失败",str(exc))
    evidence_export.clicked.connect(save_evidence_requests)
    param_layout.addWidget(label)
    with_ai = QCheckBox("需要时用 AI")
    with_ai.setObjectName("dfmBatchEnabled")
    with_ai.setChecked(True)
    with_ai.setToolTip("仅发送带测量证据的风险候选，或完整核准条款与同版事实支持的定性规则。不发缺资料项或原始文件。")
    controls.addWidget(with_ai)
    stop_batch = QPushButton("停止 AI")
    stop_batch.setAutoDefault(False)
    stop_batch.hide()
    stop_batch.clicked.connect(batch.stop)
    controls.addWidget(stop_batch)
    controls.addWidget(start)
    controls.addWidget(close)
    readiness()

    def update_summary():
        if not started:
            return
        deep_button.setVisible(pane is not None and not pane.dirty)
        status = ("参数已变更，请重新评审" if pane and pane.dirty else
                  "本地初筛完成" if board_layers else "无图层 · 仅检查资料")
        if pane is not None and not pane.dirty:
            if pane.active_scope and pane.active_scope.get("curated"):
                status += f" · 精简清单：{len(pane.report)} 项"
                if pane.active_scope.get("default_pending"):
                    status += " · 波峰焊待确认"
                if pane.active_scope["unknown"]:
                    status += f" · 待确认专项：{len(pane.active_scope['unknown'])} 类"
            else:
                status += f" · 本地清单：{len(pane.report)} 项"
        if pane is not None and not pane.dirty:
            current=list(unified_rows("all"))
            from .dfm_review_style import criterion_groups
            from .dfm_worklist import collect_unified_requests,group_counts,dependency_matrix
            criteria=criterion_groups(current)
            requests=collect_unified_requests(current,pane.report,groups=criteria)
            total_rules, open_rules=len(criteria),len(requests)
            status+=f" · 未闭环规则：{open_rules}/{total_rules}"
        summary.setText(status)
        readiness()
        bom_hint.setToolTip(label.text())

        if pane is not None and not pane.dirty and pane.report:
            categories=group_counts(requests)
            matrix=dependency_matrix(criteria,pane.report)
            evidence_export.setToolTip("\n".join(f"{need.detail} → {', '.join(ids)}" for need,ids in matrix.items())
                                       or "导出全部未闭环规则和资料需求")
            evidence_export.setEnabled(bool(requests))
            plan = len(ai_candidates(pane.report))
            local_count = len(pane.report)-sum(review_route(i,r)=="evidence" for i,r in pane.report)-plan
            groups = "、".join(f"{name} {count} 项" for name,count in categories.most_common())
            from .dfm_atomic import Block
            not_implemented=sum(result.status=="算法待实现/专项确认" or
                                bool(result.atomic and any(b is Block.TODO for _,b in result.atomic.blockers))
                                for item,result in pane.report)
            scope_text=scope_note(pane.active_scope or {})
            evidence_summary.setText((scope_text+"\n" if scope_text else "")+f"本地分流 {local_count} 项 · 本轮拟送 AI {plan} 项 · 算法待实现/专项确认 {not_implemented} 项" +
                                     (f" · 全部未闭环 {len(requests)} 条，资料需求分 {len(categories)} 组（可重叠）：{groups}" if categories else ""))
        else:
            evidence_summary.clear()
            evidence_export.setEnabled(False)
        if last_batch is not None and not batch.running:
            update_ai_status()

    def refresh():
        if not started:
            return
        public = data["source"] == "IPC 刚性板预审"
        grade.setEnabled(public)
        ordinary.setEnabled(public and grade.currentIndex() in (2, 3))
        label.setText(("IPC 刚性板预审 · " + grade.currentText() if public else "本地规则 · " + data["source"])
                      + " ｜ 仅已载入 Gerber 名义几何，不作整板判定或 IPC 成品验收")
        design={}
        if pane is not None and pane.native_smd_inventory:
            design=dict(native_profile_inventory=pane.native_smd_inventory,
                        native_profile_facts=pane.confirmed_facts(),native_profile_evidence=pane.full_evidence)
        if approved_hole_gap is None and approved_mask_bridge is None and approved_copper_gap is None:
            geometry_rows[:] = analyze(window.board, data, grade=grade.currentIndex(), ordinary=ordinary.isChecked(), bom=bom_result,**design)
        else:
            geometry_rows[:] = analyze(window.board, data, grade=grade.currentIndex(), ordinary=ordinary.isChecked(), bom=bom_result,approved_hole_gap=approved_hole_gap,approved_mask_bridge=approved_mask_bridge,approved_copper_gap=approved_copper_gap,**design)
        if pane is not None and len(pane.catalog.get("rules",()))>=100:
            from .dfm_smt_geometry import stencil_rows
            thickness=pane.full_evidence.get("process",{}).get("stencil_thickness_mm")
            try:geometry_rows.extend(stencil_rows(window.board,thickness))
            except (ValueError,TypeError):geometry_rows.extend(stencil_rows(window.board))
        from .dfm_direct_geometry import direct_review, PASS, FAIL, UNKNOWN
        direct_results[:] = direct_review(window.board)
        direct_button.setText("专项判定汇总")
        direct_button.show()
        from .dfm_mark_direct import mark_review
        mark_results[:] = mark_review(window.board, pane.focus_profile if pane is not None else None,
                                      pane.full_evidence if pane is not None else None)
        mark_button.setText("Mark 专项 · "+" / ".join(f"{label} {sum(r.status==state for r in mark_results)}" for label,state in (("符合",PASS),("异常",FAIL),("待证据",UNKNOWN))))
        mark_button.show()
        from .dfm_dip_dense import dense_review, MEASURED as DIP_MEASURED
        dip_results[:]=dense_review(window.board,pane.focus_profile if pane is not None else None,
                                    pane.full_evidence if pane is not None else None,
                                    pane.native_smd_inventory if pane is not None else None,
                                    pane.confirmed_facts() if pane is not None else None)
        dip_button.setText("密脚 DIP · "+" / ".join(f"{label} {sum(r.status==state for r in dip_results)}" for label,state in (("已测",DIP_MEASURED),("符合",PASS),("异常",FAIL),("待证据",UNKNOWN))))
        dip_button.show()
        from .dfm_smt_dip_direct import smt_dip_review, MEASURED as SMT_DIP_MEASURED
        smt_dip_results[:]=smt_dip_review(window.board)
        smt_dip_button.setText("SMT/DIP 净距 · "+" / ".join(f"{label} {sum(r.status==state for r in smt_dip_results)}" for label,state in (("已测",SMT_DIP_MEASURED),("符合",PASS),("异常",FAIL),("待证据",UNKNOWN))))
        smt_dip_button.show()
        from .dfm_ict_direct import ict_review, MEASURED as ICT_MEASURED
        ict_results[:]=ict_review(window.board,pane.clause_profile if pane is not None else None,
                                  pane.native_smd_inventory if pane is not None else None,
                                  pane.full_evidence if pane is not None else None)
        ict_button.setText("ICT 测试点 · "+" / ".join(f"{label} {sum(r.status==state for r in ict_results)}" for label,state in (("已测",ICT_MEASURED),("符合",PASS),("异常",FAIL),("待证据",UNKNOWN))))
        ict_button.show()
        from .dfm_stencil_direct import stencil_review, MEASURED as STENCIL_MEASURED
        stencil_results[:]=stencil_review(window.board,approved_stencil)
        from .dfm_paste_intent import intent_review
        stencil_results.extend(intent_review(window.board,pane.native_smd_inventory if pane is not None else None,
                                             pane.full_evidence if pane is not None else None))
        stencil_button.setText("钢网专项 · "+" / ".join(f"{label} {sum(r.status==state for r in stencil_results)}" for label,state in (("已测",STENCIL_MEASURED),("符合",PASS),("异常",FAIL),("待证据",UNKNOWN))))
        stencil_button.show()
        from .dfm_specialist_ui import collect,counts
        independent=collect(specialist_groups());stat=counts(independent)
        direct_button.setText(f"专项汇总 · {len(independent)} 项 / 符合 {stat[PASS]} / 异常 {stat[FAIL]}")
        deep_button.setVisible(pane is not None and not pane.dirty)
        update_table()
        update_summary()

    def update_table():
        # Row numbers belong to one analysis snapshot only.
        index_keys.clear()
        rows[:] = geometry_rows + bom_rows + design_rows + source_audit_rows
        table.setRowCount(0)
        table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for j, value in enumerate(row):
                table.setItem(i, j, QTableWidgetItem("未配置" if j == 3 and value is None
                                                     else "—" if value is None else str(value)))
        header = table.horizontalHeader()
        header.setSectionResizeMode(8, QHeaderView.ResizeMode.Stretch)
        rebuild_results()

    def choose():
        nonlocal data
        path, _ = QFileDialog.getOpenFileName(dialog, "导入本地规则", "", "JSON (*.json)")
        if path:
            try:
                candidate = load_rules(Path(path))
                if candidate["source"] == "IPC 刚性板预审":
                    raise ValueError("请将 source 改为本地规则来源")
            except (ValueError, OverflowError, OSError) as exc:
                QMessageBox.warning(dialog, "规则无效", str(exc))
                return
            data = candidate
            readiness()
            grade.setCurrentIndex(0)
            ordinary.setChecked(False)
            refresh()

    def current_profile():
        from .main_window import _settings
        return load_profile(_settings())

    grade.currentIndexChanged.connect(refresh)
    ordinary.toggled.connect(refresh)
    canvas = window.canvas
    old = canvas.highlight_component

    def jump(i, *_):
        if 0 <= i < len(rows):
            row = rows[i]
            location = f" · X {row[5]:g} / Y {row[6]:g} mm" if None not in row[5:7] else ""
            values = "".join(f"    {title} {value:.6g} mm" for title,value in
                             (("实测",row[2]),("限值",row[3])) if isinstance(value,(int,float)))
            ipc_detail.setPlainText(f"{row[1]}    |    {row[0]}{values}    {row[4]}{location}\n{row[8]}\n"
                                    + "   ·   ".join(str(row[j]) for j in (7,9,10,11) if row[j]))
            ipc_detail.show()
        else:
            ipc_detail.hide()
        if i < 0 or i >= len(rows) or None in rows[i][5:7]:
            canvas.set_highlight(None)
            return
        x, y = rows[i][5:7]
        canvas.center_on(x, y)
        canvas.set_highlight(Component(rows[i][1], x, y, side=""))

    def save():
        path, _ = QFileDialog.getSaveFileName(dialog, "导出 CSV", "DFM.csv", "CSV (*.csv)")
        if path:
            try:
                with open(path, "w", encoding="utf-8-sig", newline="") as stream:
                    out = csv.writer(stream)
                    out.writerow(("来源", "评审项", "本地初筛", "AI 初审", "人工复核结论", "证据 / 说明", "实测 mm", "限值 mm", "图层", "X mm", "Y mm", "依据", "规则来源", "版本", "等级", "本地意见", "AI 建议", "人工依据", "问题描述", "工艺改善建议"))
                    for _, row, meta in unified_rows("all"):
                        combined = (*row, *meta, *("",) * max(0, 14 - len(meta)))
                        out.writerow("'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")) else v
                                     for v in combined)
            except OSError as exc:
                QMessageBox.warning(dialog, "导出失败", str(exc))

    table.currentCellChanged.connect(jump)
    dialog.finished.connect(lambda _: canvas.set_highlight(old))
    button = QPushButton("导出评审 CSV")
    button.setObjectName("dfmExport")
    button.setEnabled(False)
    button.clicked.connect(save)
    button.setToolTip("导出全部评审结果，包含未显示的行")
    importer = QPushButton("导入 JSON")
    importer.setToolTip("本窗口替代预审，重新打开恢复默认")

    importer.setObjectName('dfmGeometryImport')
    importer.clicked.connect(choose)
    focus_button = QPushButton("重点16项")
    from .dfm_focus import default_focus_profile
    focus_button.setVisible(default_focus_profile().is_file())
    def open_focus():
        dialog.close()
        show_dfm(window, focused=True)
    focus_button.clicked.connect(open_focus)
    add_bom = QPushButton("导入 BOM（可选）")

    remove_bom = QPushButton("移除 BOM")
    remove_bom.setEnabled(False)
    def choose_bom():
        nonlocal bom_result
        filename, _ = QFileDialog.getOpenFileName(
            dialog, "导入 BOM", "", "BOM (*.xlsx *.csv *.tsv)")
        if not filename:
            return
        try:
            result = read_bom(filename)
        except (BomError, OSError, ValueError, OverflowError) as exc:
            detail = str(exc) if isinstance(exc, BomError) else "无法读取 BOM，请检查文件格式和权限。"
            QMessageBox.warning(dialog, "BOM 导入失败", detail)
            return
        if pane is not None:
            pane.native_bom_scope=None
            # Offer same-version confirmation only when a complete measurable
            # independent X2 + BOM scope really exists.
            try:
                from .dfm_t21_bom_source import analyze
                from .dfm_t21_scope import _file
                from .dfm_focus import Snapshot
                if verified_parts_path is None or _file(verified_parts_path)==verified_parts_binding:
                    proof=analyze(Snapshot(window.board),filename,verified_parts_path)
                else:
                    proof=None
            except (OSError,ValueError,TypeError,ArithmeticError):
                proof=None
            if proof and QMessageBox.question(dialog,"确认同版BOM",
                "源Gerber X2的位号和已核验器件规格支持独立名义焊盘对称检查。请确认此BOM与当前Gerber为同一设计版本；不确认则保持待复核。")==QMessageBox.StandardButton.Yes:
                pane.native_bom_scope=dict(proof,confirmed=True)
            pane._dirty()
        bom_result = result
        bom_rows[:] = list(review_rows(result))
        readiness()
        remove_bom.setEnabled(True)
        if started:
            refresh()
        else:
            update_table()

    def clear_bom():
        nonlocal bom_result
        bom_result = None
        if pane is not None and pane.native_bom_scope is not None:
            pane.native_bom_scope=None
            pane._dirty()
        bom_rows[:] = embedded_bom_rows(reported_bom)
        readiness()
        remove_bom.setEnabled(False)
        if started:
            refresh()
        else:
            update_table()

    add_bom.clicked.connect(choose_bom)
    remove_bom.clicked.connect(clear_bom)
    toolbar.addWidget(bom_hint,1)
    for control in (options,import_local,importer,add_bom,remove_bom,focus_button,button):
        toolbar.addWidget(control)
    metrics = {}
    strip = QHBoxLayout()
    strip.setSpacing(SPACE["sm"])
    layout.insertLayout(layout.indexOf(ipc_detail),strip)
    for key,title,color in sorted(METRICS, key=lambda item: ("risks","review","unset","measured","ok","na").index(item[0])):
        metric = Metric(key,title,color)
        metric.setCheckable(True)
        metric.setEnabled(False)
        metric.setToolTip("全部分类的"+title+"，点击切换状态筛选")
        strip.addWidget(metric,1)
        metrics[key] = metric
    view_bar = QHBoxLayout()
    tabs = QTabBar()
    tabs.setObjectName("dfmCategory")
    tabs.setExpanding(False)
    tabs.setDrawBase(False)
    tabs.setUsesScrollButtons(True)
    for key,title in (("all","全部"),("pcb","PCB"),("smt","SMT"),("dip","DIP / 波峰焊"),
                      ("test","测试"),("post","后加工"),("local","工艺清单"),("other","其他")):
        tabs.setTabData(tabs.addTab(title),key)
    view_bar.addWidget(tabs,1)

    view = QComboBox()
    view.setObjectName("dfmUnifiedFilter")
    for key, title in (
        ("all","全部状态"),("measured","有实测值"),("review","待复核"),("unset","未配置"),
        ("ok","范围内通过"),("na","不适用"),("human","未闭环（含待补资料）"),("risks","风险 / 问题"),("evidence","待补资料"),
        ("clear", "AI 初判明确"), ("missing", "AI 未返回"), ("ipc", "预检 / BOM"), ("local", "本地工艺"),
    ):
        view.addItem(title, key)
    result_count = QLabel("尚未评审")
    result_count.setObjectName("filterCount")
    view_bar.addWidget(result_count)
    view_bar.addWidget(view)
    layout.insertLayout(layout.indexOf(ipc_detail),view_bar)
    empty = QFrame()
    empty.setObjectName("emptyBox")
    empty_layout = QVBoxLayout(empty)
    empty_layout.addStretch()
    empty_layout.addWidget(BoardMark(84),0,Qt.AlignmentFlag.AlignCenter)
    empty_title = QLabel("准备开始评审" if board_layers else "尚未加载板图")
    empty_title.setObjectName("emptyTitle")
    empty_hint = QLabel("点击右上角「开始评审」，先运行本地检查。BOM 与工艺清单可按需补充。"
                        if board_layers else "可先评审资料缺口。加载 Gerber 图层后可进行几何测量。")
    empty_hint.setObjectName("emptyHint")
    for item in (empty_title,empty_hint):
        item.setAlignment(Qt.AlignmentFlag.AlignCenter)
        item.setWordWrap(True)
        empty_layout.addWidget(item)
    empty_layout.addStretch()
    layout.insertWidget(layout.indexOf(ipc_detail),empty,1)
    tabs.setEnabled(False)
    view.setEnabled(False)

    results = QTableWidget(0, 7)
    results.setObjectName("dfmUnifiedResults")
    results.setHorizontalHeaderLabels(("来源", "评审项", "本地初筛", "AI 初审", "人工复核结论", "证据 / 说明", "实测 / 限值"))
    results.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    results.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
    results.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    results.setAlternatingRowColors(True)
    results.setWordWrap(False)
    results.setMinimumHeight(145)
    results.setShowGrid(False)
    results.setVerticalScrollMode(QTableWidget.ScrollMode.ScrollPerItem)
    results.verticalHeader().hide()
    results.verticalHeader().setDefaultSectionSize(max(36,dialog.fontMetrics().height()+16))
    h = results.horizontalHeader()
    h.setSectionsClickable(True)
    h.setHighlightSections(False)
    h.moveSection(6,3)
    for col,width in enumerate((104,256,136,120,136,280,236)):
        h.resizeSection(col,width)
    h.setSectionResizeMode(5,QHeaderView.ResizeMode.Stretch)
    h.setMinimumSectionSize(90)

    layout.insertWidget(layout.indexOf(ipc_detail), results, 1)
    results.hide()

    local_host = QWidget()
    local_layout = QVBoxLayout(local_host)
    local_layout.setContentsMargins(0, 0, 0, 0)
    local_hint = QLabel("要加入本地工艺规则，请点上方「导入清单」。")
    local_hint.setWordWrap(True)
    param_layout.addWidget(local_hint)
    layout.addWidget(local_host)

    local_host.hide()

    # A retained non-visible handle for old integration callers; the new UI selects the source in the filter.
    local_toggle = QPushButton(dialog)
    local_toggle.setObjectName("dfmLocalToggle")
    local_toggle.setCheckable(True)
    local_toggle.hide()
    local_toggle.toggled.connect(local_host.setVisible)

    index_keys = []
    def unified_rows(mode):
        if mode in ("all", "ipc", "human"):
            for i, row in enumerate(rows):
                status, name, measured, limit, layer, x, y, clause, detail, source, version, grade_name = row
                label_source = ("BOM" if i >= len(geometry_rows) else
                                "PCBA 本地" if source=="PCBA 本地" else
                                "IPC 预检" if data["source"] == "IPC 刚性板预审" else "几何预检")
                display = (label_source, name, status, "", "", detail)
                if mode=="human" and not unresolved(display):continue
                yield ("ipc", i), display, (
                    measured, limit, layer, x, y, clause, source, version, grade_name, "", "")
        if pane is None or mode == "ipc":
            return
        for i, (item, result) in enumerate(pane.report):
            identification = item["id"]
            ai = pane.advice.get(identification)
            manual, reason = pane.manual.get(identification, ("未评审", ""))
            decided = manual in ("人工确认符合", "人工确认不符合", "不适用")
            status_display=("本地工艺",_display_text(item["title"]),result.status,ai.state if ai else "—",manual,"")
            if mode == "human" and not unresolved(status_display):continue
            if mode == "evidence" and review_route(item,result) != "evidence":continue
            if mode == "clear" and (not ai or ai.state not in CLEAR):
                continue
            if mode == "missing" and (ai or review_route(item,result) != "ai"):
                continue
            x, y = result.xy or (None, None)
            yield ("local", i), ("本地工艺", _display_text(item["title"]), result.status,
                 ai.state if ai else "—", manual, _display_text(item["evidence"])), (
                 result.measured, result.limit, "", x, y, "", "", "", "", _display_text(result.note),
                 (ai.note if ai else ""), reason, ai.problem if ai else "", ai.improvement if ai else "")

    sort_col = None
    reverse = False
    def sort_by(col):
        nonlocal sort_col,reverse
        reverse = not reverse if sort_col==col else False
        sort_col = col
        h.setSortIndicatorShown(True)
        h.setSortIndicator(col,Qt.SortOrder.DescendingOrder if reverse else Qt.SortOrder.AscendingOrder)
        rebuild_results()

    def rebuild_results(*_):
        if not started:
            return
        mode = view.currentData()
        group = tabs.tabData(tabs.currentIndex())
        all_rows = list(unified_rows("all"))
        counts = Counter(bucket(display) for _,display,_ in all_rows)
        counts["measured"] = sum(meta[0] is not None for _,_,meta in all_rows)
        if started:
            total_rules,open_rules=rule_stats(all_rows)
            open_records=sum(unresolved(display) for _,display,_ in all_rows)
            summary.setToolTip(f"未闭环规则 {open_rules}/{total_rules}；未闭环记录 {open_records}/{len(all_rows)}。"
                               "同一几何规则可有多个孔、图层及位置记录；任一记录未闭环，规则即未闭环。"
                               "含缺资料、算法未实现、未配置和风险候选。明确不符合仍列在风险中。")
            for metric in metrics.values():
                metric.setToolTip("此卡片按定位记录计数，不是独立规则数。全部位置仍可筛选、定位和导出。")
        for key,metric in metrics.items():
            metric.setEnabled(not batch.running)
            metric.count.setText(str(counts[key]))
            metric.setChecked(mode==key)
        data = []
        entries = all_rows if mode in metrics or mode=="all" else unified_rows(mode)
        for key,display,meta in entries:
            local = key[0]=="local"
            hint = ""
            if local:
                item = pane.report[key[1]][0]
                hint = " ".join(str(item.get(field,"")) for field in ("category","check","scope"))
            if group!="all" and not (local and group=="local") and category(display[1],hint)!=group:
                continue
            if mode=="measured" and meta[0] is None:
                continue
            if mode in metrics and mode!="measured" and bucket(display)!=mode:
                continue
            data.append((key,display,meta))
        if sort_col==6:
            data.sort(key=lambda r: (r[2][0] is None, (-1 if reverse else 1)*(r[2][0] or 0)))
        elif sort_col is not None:
            data.sort(key=lambda r: str(r[1][sort_col]),reverse=reverse)
        has_local = any(key[0]=="local" for key,_,_ in data)
        for col in (3,4):
            results.setColumnHidden(col,not has_local)
        results.setVisible(bool(data))
        empty.setVisible(not data)
        empty_title.setText("没有匹配的结果" if all_rows else "本轮暂无结果")
        empty_hint.setText("切换到「全部」和「全部状态」查看其他记录。" if all_rows else "请核对已加载的图层与规则。")

        prior = results.currentRow()
        active = index_keys[prior] if 0 <= prior < len(index_keys) else None
        keep = -1
        with QSignalBlocker(results):
            index_keys[:] = [entry[0] for entry in data]
            results.clearContents()
            results.setRowCount(len(data))
            for i, (key, display, meta) in enumerate(data):
                if key == active:
                    keep = i
                measured, limit = meta[:2]
                numeric = (f"{measured:.3f} mm" if isinstance(measured,(int,float)) else str(measured or "—")) + (
                           f" / {limit:.3f} mm" if isinstance(limit,(int,float)) else f" / {limit}" if limit else "")
                for j, value in enumerate((*display,numeric)):
                    cell = QTableWidgetItem(str(value or "—"))
                    cell.setToolTip(str(value or ""))
                    if j==2:
                        colour = next(c for k,_,c in METRICS if k==bucket(display))
                        cell.setForeground(QColor(colour))
                        font = cell.font()
                        font.setBold(True)
                        cell.setFont(font)
                    if j==6:
                        cell.setTextAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter)
                    results.setItem(i,j,cell)
            results.setCurrentCell(keep,1 if keep>=0 else -1)
        result_count.setText(f"{len(data)} / {len(all_rows)} 条")

        show_result(keep)

    def show_result(i, *_):
        if not 0 <= i < len(index_keys):
            ipc_detail.hide()
            local_host.hide()
            canvas.set_highlight(old)
            return
        origin, row = index_keys[i]
        if origin == "ipc":
            local_host.hide()
            jump(row)
            return
        ipc_detail.hide()
        if pane is not None:
            local_host.show()
            # Map the immutable rule row to the editor's own row selection.
            rule = pane.report[row][0]["id"]
            match = next((j for j, (item, _) in enumerate(pane.visible_ids) if item["id"] == rule), -1)
            if match < 0:
                pane.filter.setCurrentIndex(0)
                match = next((j for j, (item, _) in enumerate(pane.visible_ids) if item["id"] == rule), -1)
            if match >= 0:
                pane.table.selectRow(match)
            pane.pick(match)

    h.sectionClicked.connect(sort_by)
    tabs.currentChanged.connect(rebuild_results)
    for key,metric in metrics.items():
        metric.clicked.connect(lambda checked,k=key: view.setCurrentIndex(view.findData(k) if checked else 0))
    view.currentIndexChanged.connect(rebuild_results)
    results.currentCellChanged.connect(show_result)
    def sync_pane():
        update_summary()
        rebuild_results()

    def install_catalog(catalog):
        nonlocal pane, last_batch
        last_batch = None
        ai_status.clear()
        if pane is not None:
            pane.restore_marker()
            param_layout.removeWidget(pane.facts_panel)
            pane.facts_panel.hide()
            pane.facts_panel.deleteLater()
            local_layout.removeWidget(pane)
            pane.hide()
            pane.deleteLater()
        index_keys.clear()
        pane = CompanyPane(local_host, window, catalog)
        readiness()
        pane.changed.connect(sync_pane)
        param_layout.addWidget(pane.facts_panel)
        pane.facts_panel.show()
        local_layout.addWidget(pane)
        pane.table.hide()
        pane.filter.hide()
        pane.info.hide()
        pane.export.hide()
        local_hint.hide()
        local_toggle.setEnabled(True)

    def choose_company():
        path, _ = QFileDialog.getOpenFileName(dialog, "导入本地工艺清单", "", "本地规则 JSON (*.json)")
        if not path:
            return
        try:
            catalog = load_catalog(Path(path))
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            QMessageBox.warning(dialog, "无法载入清单", "请检查是否选择了本地工艺清单 JSON。")
            return
        if pane is not None and pane.manual and QMessageBox.question(
                dialog, "替换工艺清单", "替换会清除本窗口里的人工记录。确定继续？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        install_catalog(catalog)
        if started:
            pane.refresh()
        sync_pane()

    def set_running(running):
        for control in (start, import_local, options, with_ai, importer, grade, ordinary, view, add_bom, remove_bom):
            control.setEnabled(not running)
        if pane is not None:
            pane.facts_panel.setEnabled(not running)
            pane.ai_running = running
            pane.pick(pane.table.currentRow())
        for metric in metrics.values():
            metric.setEnabled(not running)
        stop_batch.setVisible(running)
        ai_status.setVisible(True)
        if not running:
            remove_bom.setEnabled(bom_result is not None)
            public = data["source"] == "IPC 刚性板预审"
            grade.setEnabled(public)
            ordinary.setEnabled(public and grade.currentIndex() in (2,3))
    
    def batch_progress(done, total, advice):
        if pane is not None:
            pane.apply_advice(advice)
            if advice:
                for i, (origin, row) in enumerate(index_keys):
                    if origin != "local":
                        continue
                    item = pane.report[row][0]
                    update = advice.get(item["id"])
                    cell = results.item(i, 3)
                    if update and cell:
                        cell.setText(update.state)
                        cell.setToolTip(update.note)
        ai_status.setText(f"AI 正在逐项复核：{done} / {total} 项。")

    def update_ai_status():
        if last_batch is None or pane is None:
            return
        if pane.dirty:
            ai_status.setText("工艺参数已更新。重新评审后再使用 AI 分流结果。")
            return
        outcome, done, total = last_batch
        pending, risks, clear, left = pane.ai_summary()
        ai_status.setText(f"AI：{outcome} · 已返回 {done} / {total} 项。"
                          f" 待人工复核 {pending} · 风险提示 {risks} · 初判明确 {clear} · 未返回 {left}。")

    def batch_done(outcome, done, total):
        nonlocal last_batch
        set_running(False)
        if pane is None:
            return
        last_batch = outcome, done, total
        rebuild_results()
        pending, risks, _, _ = pane.ai_summary()
        if done:
            pane.filter.setCurrentIndex(1 if pending else 4 if risks else 5)
            view.setCurrentIndex(view.findData("human" if pending else "risks" if risks else "clear"))
        update_ai_status()

    batch.progress.connect(batch_progress)
    batch.ended.connect(batch_done)
    dialog.finished.connect(lambda _: batch.stop())

    def start_batch():
        ai_status.setVisible(pane is not None and with_ai.isChecked())
        if pane is None or not with_ai.isChecked():
            ai_status.setText("未载入本地工艺清单，或已关闭 AI 辅助。")
            return
        candidates = ai_candidates(pane.report)
        if not candidates:
            ai_status.setText("本次无需调用 AI：发送 0 项。算法结果和待补资料已分别列出。")
            return
        from .main_window import _settings
        try:
            profile = current_profile()
            batches = prepare_batches(candidates, [r for r in geometry_rows if r[9] not in ("PCBA 本地","本地批准孔间距","本地批准阻焊桥","公开工艺参考预检","本地批准铜净距","公开铜净距参考预检")], _display_text, pane.review_context(),pane.full_evidence)
            req, _ = request_parts(profile, batches[0][1])
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            ai_status.setText("已完成本地初筛。要自动逐项复核，请先在「更多 → 设置 → 模型」配置可用模型。")
            return
        target = req.url().toString()
        permission = "llm/dfm-batch-consent/" + sha256(
            (profile.protocol + "\n" + target + "\n" + profile.model + "\nrule-summary-v4-targeted-measured-limits").encode()).hexdigest()
        settings = _settings()
        if not settings.value(permission, False, type=bool):
            prompt = QMessageBox(dialog)
            prompt.setWindowTitle("确认 AI 逐项评审")
            prompt.setTextFormat(Qt.TextFormat.PlainText)
            prompt.setText(f"将把 {len(candidates)} 项候选逐条交给 {profile.label} · {profile.model}。\n"
                           f"接收地址：{target}\n\n"
                           "发送：条目标题、适用条件、专属复核目标、实测值与限值、所需证据、本地初筛说明、已确认的工艺参数、不含坐标的几何摘要、规则级核准条款和已确认事实摘录。"
                           "不发原始Gerber、BOM、板图或完整规范文件。仅对有完整核准证据的定性规则给AI初审判定，缺证据不通过。之后在此地址和模型点「开始评审」将自动发送。")
            preview = "\n\n".join(body for _, body in batches)
            prompt.setDetailedText(preview)
            allow = prompt.addButton("授权此模型并开始", QMessageBox.ButtonRole.AcceptRole)
            cancel = prompt.addButton("只做本地初筛", QMessageBox.ButtonRole.RejectRole)
            prompt.setDefaultButton(cancel)
            prompt.exec()
            if prompt.clickedButton() is not allow:
                ai_status.setText("已完成本地初筛，未发送 AI 请求。")
                return
            settings.setValue(permission, True)
        pane.filter.setCurrentIndex(0)
        view.setCurrentIndex(0)
        try:
            batch.start(profile, batches)
        except ValueError:
            ai_status.setText("无法启动 AI 复核。请检查模型配置。")
            return
        set_running(True)

    def run_review():
        nonlocal started, last_batch
        last_batch = None
        started = True
        tabs.setEnabled(True)
        view.setEnabled(True)
        tabs.setCurrentIndex(0)
        view.setCurrentIndex(0)
        button.setEnabled(True)
        refresh()
        if pane is not None:
            pane.advice.clear()
            pane.refresh()
        start.setText("重新评审")
        update_summary()
        start_batch()

    import_local.clicked.connect(choose_company)
    start.clicked.connect(run_review)
    try:
        path = default_catalog()
        if path.is_file():
            install_catalog(load_catalog(path))
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        local_hint.setText("默认本地工艺清单无法读取，请使用「导入工艺清单」。")
    dialog.showMaximized()
