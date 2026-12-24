import csv
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QFrame, QTabBar, QPlainTextEdit, QSizePolicy
from .dfm_review_style import BoardMark, Metric, METRICS, STYLE, bucket, category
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

def show_dfm(window):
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
    board_layers = getattr(board, "layers", ()) or ()
    board_name = getattr(board, "name", "") or "未命名板"
    banner = QFrame()
    banner.setObjectName("banner")
    controls = QHBoxLayout(banner)
    controls.setContentsMargins(18,12,18,12)
    controls.setSpacing(12)
    controls.addWidget(BoardMark(42))
    titles = QVBoxLayout()
    titles.setSpacing(1)
    headline = QLabel("DFM 评审")
    headline.setObjectName("headline")
    titles.addWidget(headline)
    board_text = QLabel()
    board_text.setTextFormat(Qt.TextFormat.PlainText)
    board_text.setText(f"{Path(board_name).name}   ·   {len(board_layers)} 个图层")
    board_text.setToolTip(board_text.text())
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
    layout.setContentsMargins(16,12,16,12)
    layout.setSpacing(10)
    tools = QFrame()
    tools.setObjectName("tools")
    toolbar = QHBoxLayout(tools)
    toolbar.setContentsMargins(10,7,10,7)
    toolbar.setSpacing(7)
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
        bom = f"BOM {bom_result.lines} 行" if bom_result else "BOM 可选"
        components = getattr(board, "components", ()) or ()
        coords = f"坐标 {len(components)} 项" if components else "无坐标"
        source = "IPC 预检" if data["source"]=="IPC 刚性板预审" else "本地 JSON"
        bom_hint.setText(f"{source}    ·    {coords}    ·    {bom}")
        bom_hint.setToolTip(bom_hint.text()+"\n"+data["source"])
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
    evidence_summary = QLabel("")
    evidence_summary.setTextFormat(Qt.TextFormat.PlainText)
    evidence_summary.setWordWrap(True)
    param_layout.addWidget(evidence_summary)
    param_layout.addWidget(label)
    with_ai = QCheckBox("需要时用 AI")
    with_ai.setObjectName("dfmBatchEnabled")
    with_ai.setChecked(True)
    with_ai.setToolTip("只有带测量证据、仍需解释的候选才发送。不发确定项、缺资料项或原始文件。")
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
        status = ("参数已变更，请重新评审" if pane and pane.dirty else
                  "本地初筛完成" if board_layers else "无图层 · 仅检查资料")
        if pane is not None and not pane.dirty:
            status += f" · 本地清单：{len(pane.report)} 项"
        summary.setText(status)
        readiness()
        bom_hint.setToolTip(label.text())

        if pane is not None and not pane.dirty and pane.report:
            categories = Counter(grouped_evidence(item,result) for item,result in pane.report
                                 if review_route(item,result)=="evidence")
            plan = len(ai_candidates(pane.report))
            local_count = len(pane.report)-sum(categories.values())-plan
            groups = "、".join(f"{name} {count} 项" for name,count in categories.most_common())
            evidence_summary.setText(f"算法或规则处理 {local_count} 项 · 本轮拟送 AI {plan} 项" +
                                     (f" · 待补资料分为 {len(categories)} 组：{groups}" if categories else ""))
        else:
            evidence_summary.clear()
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
        geometry_rows[:] = analyze(window.board, data, grade=grade.currentIndex(), ordinary=ordinary.isChecked(), bom=bom_result)
        update_table()
        update_summary()

    def update_table():
        # Row numbers belong to one analysis snapshot only.
        index_keys.clear()
        rows[:] = geometry_rows + bom_rows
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
        bom_rows.clear()
        readiness()
        remove_bom.setEnabled(False)
        if started:
            refresh()
        else:
            update_table()

    add_bom.clicked.connect(choose_bom)
    remove_bom.clicked.connect(clear_bom)
    toolbar.addWidget(bom_hint,1)
    for control in (options,import_local,importer,add_bom,remove_bom,button):
        toolbar.addWidget(control)
    metrics = {}
    strip = QHBoxLayout()
    strip.setSpacing(9)
    layout.insertLayout(layout.indexOf(ipc_detail),strip)
    for key,title,color in METRICS:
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
        ("ok","范围内通过"),("na","不适用"),("human","待人工复核"),("risks","风险 / 问题"),("evidence","待补资料"),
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
    results.verticalHeader().hide()
    results.verticalHeader().setDefaultSectionSize(max(36,dialog.fontMetrics().height()+17))
    h = results.horizontalHeader()
    h.setSectionsClickable(True)
    h.setHighlightSections(False)
    h.moveSection(6,3)
    for col,width in enumerate((116,216,148,128,145,300,236)):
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
        if mode in ("all", "ipc"):
            for i, row in enumerate(rows):
                status, name, measured, limit, layer, x, y, clause, detail, source, version, grade_name = row
                label_source = ("BOM" if i >= len(geometry_rows) else
                                "PCBA 本地" if source=="PCBA 本地" else
                                "IPC 预检" if data["source"] == "IPC 刚性板预审" else "几何预检")
                yield ("ipc", i), (label_source, name, status, "", "", detail), (
                    measured, limit, layer, x, y, clause, source, version, grade_name, "", "")
        if pane is None or mode == "ipc":
            return
        for i, (item, result) in enumerate(pane.report):
            identification = item["id"]
            ai = pane.advice.get(identification)
            manual, reason = pane.manual.get(identification, ("未评审", ""))
            decided = manual in ("人工确认符合", "人工确认不符合", "不适用")
            if mode == "human" and (decided or not ai or ai.state not in NEEDS_HUMAN):
                continue
            if mode == "evidence" and review_route(item,result) != "evidence":continue
            if mode == "clear" and (not ai or ai.state not in CLEAR):
                continue
            if mode == "missing" and (ai or review_route(item,result) != "ai"):
                continue
            x, y = result.xy or (None, None)
            yield ("local", i), ("本地工艺", _display_text(item["title"]), result.status,
                 ai.state if ai else "—", manual, _display_text(item["evidence"])), (
                 None, None, "", x, y, "", "", "", "", _display_text(result.note),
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
                numeric = (f"{measured:.3f} mm" if isinstance(measured,(int,float)) else "—") + (
                           f" / {limit:.3f} mm" if isinstance(limit,(int,float)) else "")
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
            batches = prepare_batches(candidates, [r for r in geometry_rows if r[9] != "PCBA 本地"], _display_text, pane.review_context())
            req, _ = request_parts(profile, batches[0][1])
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            ai_status.setText("已完成本地初筛。要自动逐项复核，请先在「更多 → 设置 → 模型」配置可用模型。")
            return
        target = req.url().toString()
        permission = "llm/dfm-batch-consent/" + sha256(
            (profile.protocol + "\n" + target + "\n" + profile.model + "\nrule-summary-v2").encode()).hexdigest()
        settings = _settings()
        if not settings.value(permission, False, type=bool):
            prompt = QMessageBox(dialog)
            prompt.setWindowTitle("确认 AI 逐项评审")
            prompt.setTextFormat(Qt.TextFormat.PlainText)
            prompt.setText(f"将把 {len(candidates)} 项候选逐条交给 {profile.label} · {profile.model}。\n"
                           f"接收地址：{target}\n\n"
                           "发送：条目标题、适用条件、所需证据、本地初筛说明、已确认的工艺参数和不含坐标的几何摘要。"
                           "不发原始 Gerber、BOM、板图或完整规范文件。之后在此地址和模型点「开始评审」将自动发送。")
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
