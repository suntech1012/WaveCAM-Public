"""Operator review for the optional, offline three-source SOP integration."""
from html import escape

from PySide6.QtCore import QSettings, Qt, QThread
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QFileDialog,
    QGridLayout, QHeaderView, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .direct_models import analyze_sources

CACHE_KEY = "direct/sop_model_cache"
LABELS = {"gerber": "Gerber ZIP", "bom": "BOM", "cpl": "坐标 CPL", "cache": "模型缓存"}
REASONS = {
    "board_feature": "板上特征", "missing_bom": "缺 BOM", "missing_cpl": "缺坐标",
    "no_bom_identity": "缺 BOM 身份", "no_usable_local_asset": "缓存缺件或校验失败",
    "no_supported_identity_or_mechanics": "缺封装或机械证据",
    "pitch_or_layout_conflict": "焊盘节距或布局不符",
    "cpl_rotation_conflict": "旋转角冲突", "not_fitted": "不装配",
    "dnp_or_not_fitted": "明确不装", "cpl_origin_conflict": "原点不符", "source_conflict": "三源冲突",
    "physical_site_count_conflict": "焊盘数不符", "pin_label_or_multiplicity_conflict": "引脚标识不符",
}


class _Analysis(QThread):
    review = None
    error = ""

    def __init__(self, owner, options):
        super().__init__(owner)
        self.options = options

    def run(self):
        try:
            self.review = analyze_sources(**self.options)
        except ImportError as exc:
            self.error = "未安装匹配组件，请检查 SOP 运行包及 STEP 依赖。" + str(exc)
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__


class DirectDialog(QDialog):
    def __init__(self, parent, source, payload):
        super().__init__(parent)
        self.setWindowTitle("WaveCAM · 三源匹配")
        self.resize(860, 620)
        self.source, self.payload = source, payload
        self.review = self.loaded = self.worker = None
        self.settings = QSettings("ClearCAM", "ClearCAM")
        main = QVBoxLayout(self)
        main.setContentsMargins(18,16,18,16)
        main.setSpacing(10)
        self.inputs = QWidget()
        grid = QGridLayout(self.inputs)
        grid.setContentsMargins(0,0,0,0)
        grid.setColumnStretch(1,1)
        self.paths, self.pickers = {}, {}
        for i, (key,label) in enumerate(LABELS.items()):
            field = self.paths[key] = QLineEdit()
            field.setObjectName("path_" + key)
            btn = self.pickers[key] = QPushButton("选择…")
            btn.setAutoDefault(False)
            btn.clicked.connect(lambda _, k=key: self._pick(k))
            grid.addWidget(QLabel(label), i, 0)
            grid.addWidget(field, i, 1)
            grid.addWidget(btn, i, 2)
        self.paths["gerber"].setText(str(source.archive_source or ""))
        self.paths["gerber"].setPlaceholderText("与当前单板完全一致的原始 ZIP")
        self.paths["cache"].setText(self.settings.value(CACHE_KEY, "E:/PCBA-SOP-ModelCache", type=str))
        self.paths["cache"].setToolTip("SOP 模型缓存根目录，或包含 footprints 和 3dmodels 的 KiCad 10.0.4 目录")
        for k in ("bom","cpl"):
            self.paths[k].setPlaceholderText("CSV / XLSX")
        self.consent = QCheckBox("已确认同版单板、同原点，按俯视逆时针角度和封装原点导出")
        self.consent.setToolTip("底面按局部 Y 翻转后绕 Z 轴旋转。仅用于静态工程核对。")
        grid.addWidget(QLabel("坐标单位"),4,0)
        line = QHBoxLayout()
        line.addWidget(QLabel("mm"))
        line.addWidget(self.consent,1)
        grid.addLayout(line,4,1,1,2)
        main.addWidget(self.inputs)
        row = QHBoxLayout()
        self.check = QPushButton("核验三源")
        self.check.clicked.connect(self._check)
        row.addWidget(self.check)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        row.addWidget(self.status,1)
        self.scope = QComboBox()
        self.scope.addItems(["全部位号","可查看","未显示"])
        self.scope.currentIndexChanged.connect(self._filter)
        row.addWidget(self.scope)
        main.addLayout(row)
        self.table = QTableWidget(0,4)
        self.table.setHorizontalHeaderLabels(["位号","板面","封装候选 / 完整料号","核验结果"])
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(27)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(0, 90)
        self.table.setColumnWidth(1, 72)
        self.table.setColumnWidth(3, 308)
        main.addWidget(self.table,1)
        self.rc_hint = QLabel("仅勾选已确认本版装配的位号。R/C 仅示意端子落铜，封装节距不同。")
        self.rc_hint.setWordWrap(True)
        self._rc_hint_text = self.rc_hint.text()
        main.addWidget(self.rc_hint)
        footer = QHBoxLayout()
        footer.addWidget(QLabel("仅静态工程参考 · 未核实实装 · 禁用于装配动画或生产"),1)
        self.cancel = QPushButton("取消")
        self.cancel.clicked.connect(self.reject)
        self.display = QPushButton("查看静态参考")
        self.display.clicked.connect(self._display)
        for button in (self.check,self.cancel,self.display):
            button.setAutoDefault(False)
        footer.addWidget(self.cancel)
        footer.addWidget(self.display)
        main.addLayout(footer)
        for field in self.paths.values():
            field.textChanged.connect(self._changed)
        self.consent.toggled.connect(self._reset)
        self._reset()

    def _pick(self, key):
        start = self.paths[key].text() or self.paths["gerber"].text()
        if key == "cache":
            path = QFileDialog.getExistingDirectory(self, "选择本机模型缓存", start)
        else:
            fmt = "Gerber ZIP (*.zip)" if key == "gerber" else "表格 (*.csv *.tsv *.xlsx)"
            path, _ = QFileDialog.getOpenFileName(self,"选择 " + LABELS[key],start,fmt)
        if path:
            self.paths[key].setText(path)

    def _changed(self):
        self.consent.setChecked(False)
        self._reset()

    def _reset(self):
        self.review = self.loaded = None
        self.rc_checks = {}
        self.named_checks = {}
        self.rc_scope_index = self.named_scope_index = -1
        while self.scope.count() > 3:
            self.scope.removeItem(3)
        self.rc_hint.hide()
        self.table.setRowCount(0)
        self.display.setEnabled(False)
        self.scope.setCurrentIndex(0)
        self.scope.setEnabled(False)
        self.check.setEnabled(all(x.text().strip() for x in self.paths.values()) and self.consent.isChecked())
        self.status.setText("仅读取本机文件。核验后可逐项查看。")

    def _check(self):
        self._reset()
        opts = {k:v.text() for k,v in self.paths.items()}
        opts.update(source=self.source,payload=self.payload,unit="mm",
                    confirmed=self.consent.isChecked())
        self.inputs.setEnabled(False)
        self.cancel.setEnabled(False)
        self.check.setEnabled(False)
        self.status.setText("正在核对来源、焊盘和 STEP 接触面…")
        self.worker = _Analysis(self,opts)
        self.worker.finished.connect(self._complete)
        self.worker.start()

    def _complete(self):
        worker, self.worker = self.worker, None
        worker.wait()
        worker.deleteLater()
        self.inputs.setEnabled(True)
        self.cancel.setEnabled(True)
        self.check.setEnabled(True)
        if worker.error:
            self.status.setText("未载入 · " + worker.error)
            return
        self.review = worker.review
        self.settings.setValue(CACHE_KEY,self.paths["cache"].text())
        e = self.review.evidence
        ok, blocked = e["accepted"], e["rejected"]
        rows = e["diagnostic"]["analysis"]["rows"]
        pending = e["rc_pending"]
        named = e.get("named_pending",{})
        self.rc_hint.setVisible(bool(pending or named))
        self.rc_hint.setText(self._rc_hint_text if not named else
            "只勾选已确认装配的位号。R/C 与封装候选均仅用于静态参考。" if pending else
            "只勾选已确认装配的封装位号，模型仅用于静态参考。")
        if pending:
            self.rc_scope_index = self.scope.count()
            self.scope.addItem("R/C 静态示意")
        if named:
            self.named_scope_index = self.scope.count()
            self.scope.addItem("封装静态参考")
        self.table.setRowCount(len(rows))
        order = [*ok, *pending, *named, *(ref for ref in blocked if ref not in pending and ref not in named)]
        for i, ref in enumerate(order):
            r = rows[ref]
            package = (r["ranked"][0]["footprint"] if r["ranked"] else
                       r["identity"].get("cpl_footprint") or r["identity"].get("footprint") or "—")
            side = {"top":"顶面","bottom":"底面"}.get(r["position"]["side"], "—")
            if ref in ok:
                a = ok[ref]
                label = "近似示意" if a["tier"] in {"NOMINAL_STANDARD","SIMILAR_STATIC"} else "静态参考"
                contact = "根贯穿引脚" if "sweep" in a else "个接触面"
                result = f"{label} · {a['angle']:g}° · {a['contacts']} {contact}"
            elif ref in pending:
                a = pending[ref]
                spec = a["specification"]
                note = " · BOM 未列电压" if spec["volts"] and a["bom_volts"] is None else ""
                result = f"本版装配 · R/C 示意 · {a['angle']:g}°{note}"
                box = self.rc_checks[ref] = QCheckBox(result)
                box.setObjectName("confirm_rc_" + ref)
                box.setAccessibleName(f"确认本版装配 {ref} · 仅静态示意")
                size = " × ".join(f"{x:.2f}" for x in spec["lwh_mm"])
                desc = (f"{package} · {spec['manufacturer']} · {size} mm\n"
                        f"中心差 {a['center_error_mm']:.4f} mm · 两端均落铜 · 仅静态参考")
                box.setToolTip("<qt>" + escape(desc).replace("\n","<br>") + "</qt>")
                box.toggled.connect(self._selection)
                self.table.setCellWidget(i,3,box)
                package = f"{a['mpn']}  ·  {a['bom_value']}"
            elif ref in named:
                a = named[ref]
                result = f"确认装配 · 封装参考 · {a['angle']:g}°"
                box = self.named_checks[ref] = QCheckBox(result)
                box.setObjectName("confirm_named_" + ref)
                box.setAccessibleName(f"确认本板装配 {ref} 的封装静态参考")
                size = " × ".join(f"{x:.2f}" for x in a["step_envelope_mm"])
                desc = (f"{a['manufacturer']} · {a['mpn']} · {size} mm\n"
                        f"{len(a['contacts'])} 个完整接触面对照实际编号焊盘，仅静态参考")
                box.setToolTip("<qt>" + escape(desc).replace("\n","<br>") + "</qt>")
                box.toggled.connect(self._selection)
                self.table.setCellWidget(i,3,box)
                package = a["mpn"] + " · USON"
            else:
                result = e.get("named_blocked",{}).get(ref) or e["rc_blocked"].get(ref) or " / ".join(
                    REASONS.get(s,s) for s in blocked[ref].split(" / "))
            for j, text in enumerate([ref,side,package,result]):
                if j == 3 and (ref in pending or ref in named):
                    continue
                item = QTableWidgetItem(text)
                item.setToolTip("<qt>" + escape(text) + "</qt>")
                self.table.setItem(i,j,item)
        self.scope.setEnabled(True)
        self._selection()

    def _confirmed_rc(self):
        return tuple(r for r, box in self.rc_checks.items() if box.isChecked())

    def _confirmed_named(self):
        return tuple(r for r, box in self.named_checks.items() if box.isChecked())

    def _selection(self):
        if not self.review:
            return
        selected = len(self._confirmed_rc())
        named = len(self._confirmed_named())
        count = len(self.review.evidence["accepted"]) + selected + named
        total = self.table.rowCount()
        extra = f"  ·  含 R/C 示意 {selected}/{len(self.rc_checks)}" if self.rc_checks else ""
        if self.named_checks:
            extra += f"  ·  封装参考 {named}/{len(self.named_checks)}"
        self.status.setText(f"可查看 {count}{extra}  ·  未显示 {total-count}  ·  共 {total} 个位号")
        self.display.setEnabled(bool(count))
        self._filter()

    def _filter(self):
        if self.review:
            index = self.scope.currentIndex()
            for i in range(self.table.rowCount()):
                ref = self.table.item(i,0).text()
                pending = ref in self.rc_checks
                named = ref in self.named_checks
                ok = (ref in self.review.evidence["accepted"] or (pending and self.rc_checks[ref].isChecked())
                      or (named and self.named_checks[ref].isChecked()))
                self.table.setRowHidden(i, (index == 1 and not ok) or (index == 2 and ok)
                                        or (index == self.rc_scope_index and not pending)
                                        or (index == self.named_scope_index and not named))

    def _display(self):
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            selected = dict(confirmed_rc=self._confirmed_rc())
            if self._confirmed_named():
                selected["confirmed_named"] = self._confirmed_named()
            self.loaded = self.review.bind(self.source,self.payload,**selected)
        except Exception as exc:
            self._reset()
            self.status.setText("读回失败，请重新核验 · " + str(exc))
            return
        finally:
            QApplication.restoreOverrideCursor()
        self.accept()

    def reject(self):
        if self.worker is None:
            super().reject()

    def closeEvent(self,event):
        if self.worker is not None:
            event.ignore()
        else:
            super().closeEvent(event)
