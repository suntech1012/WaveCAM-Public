"""WaveCAM preferences. Only explicit saves change application state."""
from PySide6.QtCore import QSignalBlocker, QSize, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QDialog, QFormLayout, QHBoxLayout,
    QKeySequenceEdit, QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem, QPushButton, QScrollArea, QTabWidget,
    QVBoxLayout, QWidget,
)

from .ui_theme import APPEARANCES, ICE, PORCELAIN, PORCELAIN_TINT
from .llm_probe import ModelProbe, TOKEN, MODEL
from .llm_config import CredentialStore, PROVIDERS, STYLES, canonical_base, credential_target

PORTABLE = QKeySequence.SequenceFormat.PortableText
RESERVED = {QKeySequence(key)[0].toCombined() for key in (
    "Home", "Space", "Left", "Right", "Up", "Down", "Esc", "Tab", "Backtab",
    "Ctrl+W", "Ctrl+Q", "Alt+F4", "Ctrl+F4", "Ctrl+Shift+W")}


def binding_error(bindings):
    seen = []
    for seq in bindings.values():
        if seq.isEmpty() or any(seq[i].key() == Qt.Key.Key_unknown for i in range(seq.count())):
            return "每个命令都需要有效的快捷键。"
        if any(seq[i].toCombined() in RESERVED for i in range(seq.count())):
            return f"{seq.toString()} 包含导航、关闭或退出保留键。"
        for other in seen:
            if any(a.matches(b) != QKeySequence.SequenceMatch.NoMatch
                   for a, b in ((seq, other), (other, seq))):
                return f"{seq.toString()} 与 {other.toString()} 重复或存在前缀冲突。"
        seen.append(seq)
    return ""


def load_bindings(settings, defaults):
    bindings = {}
    for name, default in defaults.items():
        raw = settings.value("shortcuts/" + name, default.toString(PORTABLE), type=str)
        seq = QKeySequence.fromString(raw, PORTABLE)
        if seq.toString(PORTABLE) != raw:
            return defaults
        bindings[name] = seq
    return defaults if binding_error(bindings) else bindings


def note(text):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


class SettingsDialog(QDialog):
    def __init__(self, window, settings):
        super().__init__(window)
        self.window = window
        self.settings = settings
        self.setWindowTitle("WaveCAM 设置")
        area = window.screen().availableGeometry()
        self.resize(min(580, area.width() - 40), min(610, area.height() - 80))
        tint = PORCELAIN_TINT if window.appearance == PORCELAIN else ICE
        self.setStyleSheet(
            "QTabWidget::pane, QScrollArea { border: none; }"
            "QTabBar::tab { padding: 8px 18px; border-bottom: 2px solid transparent; }"
            f"QTabBar::tab:selected {{ border-bottom-color: {tint}; font-weight: bold; }}"
        )
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        self._display()
        self._shortcuts()
        self._models()
        self.error = note("")
        self.error.hide()
        layout.addWidget(self.error)
        buttons = QHBoxLayout()
        buttons.addStretch()
        self.cancel = QPushButton("取消")
        self.cancel.clicked.connect(self.reject)
        buttons.addWidget(self.cancel)
        self.save = QPushButton("保存")
        self.save.setProperty("accent", True)
        self.save.clicked.connect(self._save)
        buttons.addWidget(self.save)
        layout.addLayout(buttons)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)

    def _page(self, title):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        page = QWidget()
        scroll.setWidget(page)
        self.tabs.addTab(scroll, title)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)
        return layout

    def _display(self):
        layout = self._page("显示")
        form = QFormLayout()
        self.background = QComboBox()
        self.background.addItems(["黑色", "白色"])
        self.background.setCurrentIndex(int(not self.window.canvas.dark_background))
        form.addRow("画布背景", self.background)
        self.theme = QComboBox()
        for key, title in APPEARANCES.items():
            self.theme.addItem(title, key)
        self.theme.setCurrentIndex(self.theme.findData(self.window.appearance))
        form.addRow("界面外观", self.theme)
        layout.addLayout(form)
        layout.addWidget(note("背景仅影响当前窗口。界面外观会同步到所有窗口，并在下次启动时保留。"))
        layout.addStretch()

    def _shortcuts(self):
        layout = self._page("快捷键")
        layout.addWidget(note("选中输入框后按键，连续按键可录入组合序列。保存后在 WaveCAM 内生效。"))
        form = QFormLayout()
        self.editors = {}
        for name, action in self.window.editable_actions.items():
            editor = QKeySequenceEdit(action.shortcut())
            editor.setAccessibleName(action.text())
            form.addRow(action.text(), editor)
            self.editors[name] = editor
        layout.addLayout(form)
        self.reset = QPushButton("恢复默认快捷键")
        self.reset.clicked.connect(self._reset)
        layout.addWidget(self.reset)
        layout.addWidget(note("画布    Home 适配，滚轮缩放，左键或中键拖动平移\n"
                              "图层    方向键选择，空格切换显隐，右键打开菜单\n"
                              "工程    右键「打开」选择文件，Ctrl+W 关闭工程，Ctrl+Q 退出"))
        layout.addStretch()

    def _reset(self):
        for name, seq in self.window.shortcut_defaults.items():
            self.editors[name].setKeySequence(seq)
        self.error.hide()

    def _models(self):
        layout = self._page("模型")
        self.store = CredentialStore()
        self.provider = QComboBox()
        self.provider.addItem("未配置", "")
        for code, preset in PROVIDERS.items():
            self.provider.addItem(preset.name, code)
        self.style = QComboBox()
        for code, title in STYLES.items():
            self.style.addItem(title, code)
        self.endpoint = QLineEdit()
        self.endpoint.setPlaceholderText("HTTPS 或本机回环 HTTP 地址")
        self.model = QLineEdit()
        self.model.setPlaceholderText("手动填写服务商提供的模型 ID")
        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.clear = QPushButton("清除密钥")
        self.clear.setCheckable(True)
        self.clear.toggled.connect(self._toggle_clear)
        row = QHBoxLayout()
        row.addWidget(self.api_key)
        row.addWidget(self.clear)
        form = QFormLayout()
        form.addRow("服务商", self.provider)
        form.addRow("请求格式", self.style)
        form.addRow("基础地址", self.endpoint)
        form.addRow("模型 ID", self.model)
        self.api_key.setAccessibleName("API 密钥")
        form.addRow("API 密钥", row)
        layout.addLayout(form)
        self.status = note("")
        layout.addWidget(self.status)
        controls = QHBoxLayout()
        self.fetch_models = QPushButton("获取模型")
        self.test_model = QPushButton("测试模型")
        for button in (self.fetch_models, self.test_model):
            controls.addWidget(button)
        layout.addLayout(controls)
        self.model_results = QWidget()
        result_layout = QVBoxLayout(self.model_results)
        result_layout.setContentsMargins(0, 0, 0, 0)
        result_head = QHBoxLayout()
        self.pick_status = note("请选择一个模型")
        result_head.addWidget(self.pick_status)
        result_head.addStretch()
        self.add_model = QPushButton("添加")
        self.add_model.setAccessibleName("添加所选模型")
        self.add_model.setEnabled(False)
        self.add_model.clicked.connect(self._add_model_choice)
        result_head.addWidget(self.add_model)
        result_layout.addLayout(result_head)
        self.model_choices = QListWidget()
        self.model_choices.setAccessibleName("服务器返回的模型，单选后点添加")
        self.model_choices.setViewMode(QListView.ViewMode.IconMode)
        self.model_choices.setFlow(QListView.Flow.LeftToRight)
        self.model_choices.setWrapping(True)
        self.model_choices.setResizeMode(QListView.ResizeMode.Adjust)
        self.model_choices.setMovement(QListView.Movement.Static)
        self.model_choices.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.model_choices.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.model_choices.setSpacing(4)
        self.model_choices.setFixedHeight(142)
        self.model_choices.setStyleSheet(
            "QListWidget { border: none; background: transparent; }"
            "QListWidget::item { border: 1px solid palette(mid); border-radius: 13px; padding: 2px 9px; }"
            "QListWidget::item:selected { background: palette(highlight); color: palette(highlighted-text); }"
        )
        self.model_choices.itemSelectionChanged.connect(self._choice_changed)
        result_layout.addWidget(self.model_choices)
        self.model_results.hide()
        layout.addWidget(self.model_results)
        self.probe_status = note("")
        layout.addWidget(self.probe_status)
        self.probe = ModelProbe(self)
        self.probe.finished.connect(self._probe_done)
        self.probe.failed.connect(self._probe_failed)
        self.fetch_models.clicked.connect(lambda: self._run_probe(False))
        self.test_model.clicked.connect(lambda: self._run_probe(True))
        self.has_key = False
        self._testing = False
        self.api_key.textChanged.connect(self._invalidate_probe)
        self.model.textChanged.connect(self._model_changed)
        layout.addWidget(note("获取或测试只发送到当前 API 地址，可用未保存的密钥。测试会发送一条短文本，可能产生少量用量，不发送工程资料。"))
        layout.addWidget(note("仅保存当前服务商。切换会放弃未保存的修改。更换地址或格式后，原密钥仍留在原地址和格式下。"))
        layout.addWidget(note("OpenAI 兼容格式使用 Bearer，Anthropic 使用 x-api-key。"))
        layout.addWidget(note("区域工作区或其他地址请选择自定义。仅配置，不联网、不上传工程。"))
        layout.addStretch()
        self.active = self.settings.value("llm/active", "", type=str)
        self.provider.setCurrentIndex(max(0, self.provider.findData(self.active)))
        self.provider.currentIndexChanged.connect(self._load_provider)
        self.endpoint.textChanged.connect(self._scope_changed)
        self.style.currentIndexChanged.connect(self._scope_changed)
        self.api_key.textChanged.connect(self._key_status)
        self.tabs.currentChanged.connect(self._refresh_key)
        self._load_provider()

    def _load_provider(self):
        code = self.provider.currentData()
        preset = PROVIDERS.get(code)
        root = f"llm/{code}/"
        custom = code == "custom"
        self.endpoint.setReadOnly(not custom)
        self.endpoint.setEnabled(bool(code))
        self.style.setEnabled(custom)
        self.model.setEnabled(bool(code))
        base = preset.base if preset else ""
        style = preset.style if preset else ""
        if custom:
            base = self.settings.value(root + "base", "", type=str)
            style = self.settings.value(root + "style", style, type=str)
        # Never probe a temporary combination of the old style and new URL.
        with QSignalBlocker(self.endpoint), QSignalBlocker(self.style):
            self.endpoint.setText(base)
            self.endpoint.setCursorPosition(0)
            self.style.setCurrentIndex(self.style.findData(style))
        self.model.setText(self.settings.value(root + "model", "", type=str) if code else "")
        self._scope_changed()
        self.original_profile = self._profile()

    def _profile(self):
        return (self.provider.currentData(), self.endpoint.text(),
                self.style.currentData(), self.model.text().strip())

    def _scope_changed(self):
        self._invalidate_probe()
        self.api_key.setText("")
        self.clear.setChecked(False)
        self._refresh_key()

    def _refresh_key(self):
        if self.tabs.currentIndex() != 2:
            return
        code, base, style, _ = self._profile()
        self.has_key = False
        self.api_key.setEnabled(False)
        self.clear.setEnabled(False)
        self.api_key.setPlaceholderText("")
        if not code:
            self.status.setText("未启用服务商。已保存的配置将保留。")
            return
        try:
            target = credential_target(code, base, style)
        except ValueError:
            self.status.setText("请选择请求格式并填写有效的 HTTPS 地址。仅回环地址可用 HTTP。")
            return
        if self.store.api is None:
            self.status.setText("当前系统不支持 Windows 凭据管理器，仅可保存非密钥配置。")
            return
        try:
            self.has_key = self.store.exists(target)
        except OSError:
            self.status.setText("无法读取 Windows 凭据状态，请检查凭据管理器。")
            return
        self.api_key.setEnabled(True)
        self.clear.setEnabled(self.has_key)
        self.api_key.setPlaceholderText("••••••••  留空保留" if self.has_key else "输入新密钥")
        self._key_status()

    def _toggle_clear(self, checked):
        self._invalidate_probe()
        self.api_key.setText("")
        self.api_key.setReadOnly(checked)
        self.clear.setText("撤销清除" if checked else "清除密钥")
        self._key_status()

    def _key_status(self):
        if not self.api_key.isEnabled():
            return
        if self.clear.isChecked():
            text = "保存后将清除此地址的密钥。"
        elif self.api_key.text():
            text = "保存后将更新此地址的密钥。"
        else:
            text = "此地址已保存密钥，留空保留。" if self.has_key else "此地址尚未保存密钥。"
        self.status.setText(text)

    def _probe_buttons(self):
        can_start = bool(self.provider.currentData()) and not self.probe.running
        self.fetch_models.setEnabled(can_start)
        self.test_model.setEnabled(can_start)
        self._choice_changed()

    def _invalidate_probe(self, *_):
        self.probe.cancel()
        self._testing = False
        self.model_choices.clear()
        self.model_results.hide()
        self.probe_status.clear()
        self._probe_buttons()

    def _model_changed(self, *_):
        if self._testing:
            self.probe.cancel()
            self._testing = False
            self.probe_status.clear()
            self._probe_buttons()

    def _choice_changed(self):
        selected = self.model_choices.selectedItems()
        total = self.model_choices.count()
        self.pick_status.setText(f"已选 {int(bool(selected))} / {total}，请选择一个模型")
        self.add_model.setEnabled(len(selected) == 1 and not self.probe.running)

    def _add_model_choice(self):
        selected = self.model_choices.selectedItems()
        if len(selected) != 1 or self.probe.running:
            return
        self.model.setText(selected[0].data(Qt.ItemDataRole.UserRole))
        self.probe_status.setText("已填入所选模型 ID。可先测试，再保存设置。")

    def _run_probe(self, test):
        if self.probe.running:
            return
        if not test:
            self._invalidate_probe()
        self._testing = test
        code, base, style, model = self._profile()
        if test and not MODEL.fullmatch(model):
            self._probe_failed("请先选取或填写有效的模型 ID。")
            return
        try:
            target = credential_target(code, base, style)
        except (ValueError, KeyError, TypeError):
            self._probe_failed("请先填写有效的服务地址，并选择正确的接口格式。")
            return
        try:
            key = "" if self.clear.isChecked() else (self.api_key.text() or
                  (self.store.read(target) if self.has_key else "")) or ""
        except (OSError, ValueError):
            self._probe_failed("无法读取已保存的密钥，请重新输入。")
            return
        if not TOKEN.fullmatch(key):
            self._probe_failed("请填写有效的 API Key，不要包含空格。")
            return
        try:
            self.probe.start(base, style, key, model if test else None)
        except ValueError:
            self._probe_failed("请核对服务地址、接口格式及模型 ID。")
            return
        self.probe_status.setText("正在测试模型…" if test else "正在获取模型列表…")
        self._probe_buttons()

    def _probe_done(self, kind, value):
        if kind == "test":
            self.probe_status.setText("连接成功：模型已响应文本请求。未测试图片能力。")
        else:
            models, partial = value
            self.model_choices.clear()
            if models:
                metrics = self.model_choices.fontMetrics()
                for model in models:
                    item = QListWidgetItem(metrics.elidedText(model, Qt.TextElideMode.ElideRight, 260))
                    item.setData(Qt.ItemDataRole.UserRole, model)
                    item.setToolTip(model)
                    item.setSizeHint(QSize(min(284, metrics.horizontalAdvance(model) + 26), 28))
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    self.model_choices.addItem(item)
                self.model_choices.setCurrentRow(-1)
                self.model_choices.clearSelection()
                self.model_results.show()
                scope = "（仅显示部分）" if partial else ""
                self.probe_status.setText(f"返回 {len(models)} 个模型{scope}。选中后点「添加」，再点「测试模型」确认可调用。")
            else:
                self.probe_status.setText("服务未返回模型。已知模型 ID 时，可手填后测试。")
        self._probe_buttons()

    def _probe_failed(self, message):
        self.probe_status.setText(message)
        self._probe_buttons()

    def _save_models(self):
        code, base, style, model = self._profile()
        key = self.api_key.text()
        clear = self.clear.isChecked()
        if code == self.active and self._profile() == self.original_profile and not (key or clear):
            return ""
        if code:
            try:
                base = canonical_base(base)
                target = credential_target(code, base, style)
            except ValueError:
                return "请检查请求格式和基础地址，不能包含账号、查询参数或片段。"
            if not model and not clear:
                return "请填写模型 ID。"
            if key and (not key.isprintable() or any(c.isspace() for c in key)):
                return "密钥不能包含空白或控制字符。"
            if clear or key:
                try:
                    self.store.update(target, None if clear else key)
                except ValueError:
                    return "密钥长度超出 Windows 凭据限制。"
                except OSError:
                    return "无法更新 Windows 凭据，请检查凭据管理器。"
            root = f"llm/{code}/"
            for name, value in (("base", base), ("style", style), ("model", model)):
                self.settings.setValue(root + name, value)
        self.settings.setValue("llm/active", code)
        self.settings.sync()
        if self.settings.status() != self.settings.Status.NoError:
            return "配置写入失败。凭据若已更新，请重新核对。"
        return ""

    def done(self, result):
        self.probe.cancel()
        self.api_key.setText("")
        super().done(result)

    def _save(self):
        bindings = {k: editor.keySequence() for k, editor in self.editors.items()}
        error = binding_error(bindings)
        page = 1
        if not error:
            error = self._save_models()
            page = 2
        if error:
            self.tabs.setCurrentIndex(page)
            self.error.setText(error)
            self.error.show()
            return
        if any(seq != self.window.editable_actions[k].shortcut() for k, seq in bindings.items()):
            for name, seq in bindings.items():
                key = "shortcuts/" + name
                if seq == self.window.shortcut_defaults[name]:
                    self.settings.remove(key)
                else:
                    self.settings.setValue(key, seq.toString(PORTABLE))
            for window in QApplication.topLevelWidgets():
                if isinstance(window, type(self.window)):
                    window.apply_bindings(bindings)
        if self.theme.currentData() != self.window.appearance:
            self.window.set_appearance(self.theme.currentData())
        self.window.canvas.set_dark_background(self.background.currentIndex() == 0)
        self.accept()
