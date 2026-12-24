"""Offscreen Qt entry, consent and mock exchanges. Never use a configured provider."""
from base64 import b64decode
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtNetwork import QNetworkProxy, QNetworkRequest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QMessageBox, QPushButton, QTableWidget, QWidget,
)

from clearcam import dfm_ai as ai, dfm_assembly as assembly, dfm_ui, main_window
from clearcam.dfm_assembly_ui import AssemblyReviewDialog, AssemblySelection
from test_dfm_ai import FakeReply, row


TITLE = "BOM＋装配图 AI 辅助评审"
BASE = "https://fixture.invalid:8888/tenant/test/v1"
MODEL = "synthetic-vision"
KEY = "fixture-private-secret"


def profile(protocol="openai"):
    return ai.Profile("fixture", BASE, protocol, MODEL, KEY)


def table_content(table):
    return [[table.item(i, j).text() for j in range(table.columnCount())]
            for i in range(table.rowCount())]


@pytest.fixture
def review(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = QWidget()
    window.canvas = Mock()
    window.board = object()
    bom = tmp_path / "PRIVATE_LIST.csv"
    bom.write_text("RefDes,Qty,Fitted,Value,Direction\nD9,1,yes,PRIVATE_PART,right\nU987,0,no,SECRET,top\n",
                   encoding="utf-8")
    picture = tmp_path / "PRIVATE_PICTURE.png"
    image = QImage(320, 200, QImage.Format.Format_RGB32)
    image.fill(QColor("#ffeecc"))
    image.setPixelColor(10, 20, QColor("blue"))
    image.setText("Description", "PRIVATE_METADATA")
    assert image.save(str(picture))

    files = Mock(return_value=(str(bom), ""))
    warning = Mock()
    loader = Mock(return_value=profile())
    settings = Mock(return_value=object())
    reply = FakeReply()
    post = Mock(return_value=reply)
    monkeypatch.setattr(main_window, "_settings", settings)
    monkeypatch.setattr(dfm_ui, "load_profile", loader)
    monkeypatch.setattr(ai.QNetworkAccessManager, "post", post)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", files)
    monkeypatch.setattr(QMessageBox, "warning", warning)
    monkeypatch.setattr(dfm_ui, "analyze", Mock(return_value=[row()]))
    digest = Mock(side_effect=AssertionError("Assembly review must not build the geometry digest"))
    monkeypatch.setattr(ai, "summarize", digest)

    monkeypatch.setattr(dfm_ui, "default_catalog", lambda: tmp_path/"no-local-rules.json")
    dfm_ui.show_dfm(window)
    app.processEvents()
    dialog = app.activeModalWidget()
    from PySide6.QtWidgets import QCheckBox
    dialog.findChild(QCheckBox, "dfmBatchEnabled").setChecked(False)
    dialog.findChild(QPushButton, 'dfmStart').click()
    assert dialog.windowTitle() == "DFM 评审"
    buttons = {b.text(): b for b in dialog.findChildren(QPushButton)}
    # The feature has no shipped entry; still verify the retained standalone component.
    from clearcam.dfm_assembly_ui import show_assembly
    from clearcam.dfm_bom import read_bom
    assert TITLE not in buttons
    launch = QPushButton(TITLE)
    launch.setEnabled(False)
    launch.clicked.connect(lambda: show_assembly(dialog, read_bom(bom).index, lambda: loader(settings())))
    next(b for b in buttons.values() if b.text().startswith("导入 BOM")).clicked.connect(
        lambda: launch.setEnabled(bool(read_bom(files.return_value[0]).index)) if files.return_value[0] else None)
    next(b for b in buttons.values() if b.text().startswith("移除 BOM")).clicked.connect(
        lambda: launch.setEnabled(False))
    ui = SimpleNamespace(
        app=app, dialog=dialog, buttons=buttons, launch=launch, table=dialog.findChild(QTableWidget),
        files=files, warning=warning, loader=loader, settings=settings, reply=reply, post=post,
        bom=bom, picture=picture,
    )
    try:
        yield ui
        digest.assert_not_called()
    finally:
        if app.activeModalWidget() and app.activeModalWidget() != dialog:
            app.activeModalWidget().reject()
        dialog.reject()
        window.close()
        app.processEvents()


def select(ui):
    assert not ui.launch.isEnabled()
    ui.launch.click()
    assert ui.app.activeModalWidget() == ui.dialog
    ui.buttons["导入 BOM（可选）"].click()
    assert ui.launch.isEnabled()
    assert ui.table.rowCount() == 2
    ui.before = table_content(ui.table)
    ui.launch.click()
    ui.app.processEvents()
    selection = ui.app.activeModalWidget()
    assert isinstance(selection, AssemblySelection)
    ui.files.return_value = str(ui.picture), ""
    selection.choose.click()
    selection.side.setCurrentIndex(selection.side.findData("bottom"))
    selection.refs.setText("d9")
    selection.marker.setCurrentIndex(selection.marker.findData("left"))
    QTest.keyClick(selection.refs, Qt.Key.Key_Return)
    assert ui.app.activeModalWidget() == selection
    ui.loader.assert_not_called()
    ui.settings.assert_not_called()
    ui.post.assert_not_called()
    return selection


def preview(ui):
    selection = select(ui)
    selection.go.click()
    ui.app.processEvents()
    dialog = ui.app.activeModalWidget()
    assert isinstance(dialog, AssemblyReviewDialog)
    ui.warning.assert_not_called()
    ui.loader.assert_called_once_with(ui.settings.return_value)
    ui.post.assert_not_called()
    assert not dialog.send.isDefault() and not dialog.send.autoDefault()
    assert dialog.image.isVisible() and dialog.preview.isVisible() and dialog.preview.isReadOnly()
    assert dialog.evidence.expected == "left"
    for widget in (dialog, dialog.preview, dialog.send):
        widget.setFocus()
        for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            QTest.keyClick(widget, key)
    ui.app.processEvents()
    ui.post.assert_not_called()
    return dialog


def wrap(protocol, text):
    if protocol == "anthropic":
        payload = {"content": [{"type": "text", "text": text}]}
    else:
        payload = {"choices": [{"message": {"content": text}}]}
    return json.dumps(payload, ensure_ascii=False).encode()


@pytest.mark.parametrize("protocol,suffix", [("openai", "/chat/completions"), ("anthropic", "/messages")])
def test_show_dfm_exact_preview_one_click_exchange_and_local_only_result(review, protocol, suffix, tmp_path, monkeypatch):
    ui = review
    ui.loader.return_value = profile(protocol)
    dialog = preview(ui)
    expected_url = BASE + suffix
    assert expected_url in dialog.target.text() and MODEL in dialog.target.text()
    preview_text = dialog.preview.toPlainText()
    assert assembly.GUIDANCE in preview_text and dialog.evidence.summary() in preview_text
    assert KEY not in preview_text + dialog.target.text()
    assert dialog.send.isEnabled()
    assert dialog.net.proxy().type() == QNetworkProxy.ProxyType.NoProxy
    dialog.zoom.click()
    ui.app.processEvents()
    clean = dialog.image.label.pixmap().toImage()
    assert clean.size() == dialog.image.original.size()
    assert clean.pixelColor(10, 20) == QColor("blue")
    # Even a configuration change cannot change the destination after preview.
    ui.loader.return_value = ai.Profile("changed", "https://changed.invalid", "openai", "other", "other")
    QTest.mouseClick(dialog.send, Qt.MouseButton.LeftButton)
    dialog.send.click()
    ui.post.assert_called_once()
    assert not dialog.send.isEnabled() and dialog.deadline.isActive()
    assert ui.reply.buffer_size == ai.MAX_BYTES + 1
    ui.loader.assert_called_once()
    req, body = ui.post.call_args.args
    assert req.url().toString() == expected_url and req.transferTimeout() == ai.TIMEOUT
    attr = QNetworkRequest.Attribute
    assert req.attribute(attr.RedirectPolicyAttribute) == QNetworkRequest.RedirectPolicy.ManualRedirectPolicy
    for option in (attr.CookieLoadControlAttribute, attr.CookieSaveControlAttribute, attr.AuthenticationReuseAttribute):
        assert req.attribute(option) == QNetworkRequest.LoadControl.Manual
    assert bytes(req.rawHeader("Accept-Encoding")) == b"identity"
    payload = json.loads(body)
    blocks = payload["messages"][-1]["content"]
    assert len(blocks) == 2 and blocks[1] == {"type": "text", "text": dialog.evidence.summary()}
    assert json.loads(blocks[1]["text"]) == {"side": "bottom", "references": ["D9"]}
    expected = {"model": MODEL, "max_tokens": 2200, "messages": [{"role": "user", "content": blocks}]}
    if protocol == "anthropic":
        assert bytes(req.rawHeader("x-api-key")).decode() == KEY
        assert not req.hasRawHeader("Authorization")
        assert bytes(req.rawHeader("anthropic-version")) == b"2023-06-01"
        expected["system"] = assembly.GUIDANCE
        data = blocks[0]["source"]["data"]
        assert blocks[0] == {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}}
    else:
        assert bytes(req.rawHeader("Authorization")).decode() == "Bearer " + KEY
        assert not req.hasRawHeader("x-api-key")
        expected["messages"].insert(0, {"role": "system", "content": assembly.GUIDANCE})
        data = blocks[0]["image_url"]["url"].removeprefix("data:image/png;base64,")
        assert blocks[0] == {"type": "image_url", "image_url": {"url": "data:image/png;base64," + data}}
    assert payload == expected
    png = b64decode(data, validate=True)
    assert png == dialog.evidence.photo.data
    assert QImage.fromData(png).convertToFormat(clean.format()) == clean
    assert b"PRIVATE" not in png
    for forbidden in (KEY, "PRIVATE", "SECRET", "U987", "原表行", "期望", "82.249", "31.218", "private clause"):
        assert forbidden not in body.decode()

    text = json.dumps({"observations": [{"ref": "D9", "state": "dnp", "marker": "right",
                                         "bbox": [100, 100, 500, 500]}]})
    raw = wrap(protocol, text)
    ui.reply.raw = raw[:18]
    ui.reply.readyRead.emit()
    assert not dialog.output.toPlainText()
    ui.reply.raw = raw[18:]
    ui.reply.finished.emit()
    ui.app.processEvents()
    assert not dialog.deadline.isActive() and not dialog.buffer and dialog.profile is None
    assert dialog.output.isVisible() and dialog.output.isReadOnly()
    result = dialog.output.toPlainText()
    assert "D9" in result and "装配标注与 BOM 疑似不一致" in result
    assert "本地期望方向左" in result and "方向标记与人工核实" in result and "行 2" in result
    assert "通过" not in result and "U987" not in result
    assert dialog.boxes.isChecked()
    marked = dialog.image.label.pixmap().toImage()
    assert marked.pixelColor(32, 60) != clean.pixelColor(32, 60)
    dialog.boxes.click()
    assert dialog.image.label.pixmap().toImage() == clean
    dialog.close_btn.click()
    ui.app.processEvents()
    assert table_content(ui.table) == ui.before
    out = tmp_path / "dfm.csv"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(out), ""))
    ui.buttons["导出评审 CSV"].click()
    assert "疑似不一致" not in out.read_text(encoding="utf-8-sig")
    ui.buttons["移除 BOM"].click()
    assert not ui.launch.isEnabled() and ui.table.rowCount() == 1
    ui.post.assert_called_once()


def test_cancel_selection_invalid_refs_new_bom_and_no_geometry(review, tmp_path):
    ui = review
    dialog = select(ui)
    assert dialog.marker.isEnabled()
    dialog.refs.setText("D9 U987")
    assert not dialog.marker.isEnabled() and not dialog.marker.currentData()
    dialog.refs.setText("D9")
    dialog.marker.setCurrentIndex(2)
    dialog.side.setCurrentIndex(1)
    assert not dialog.marker.currentData()
    dialog.refs.setText("D7")
    dialog.go.click()
    assert ui.warning.called and ui.app.activeModalWidget() == dialog
    dialog.refs.setText("D9")
    dialog.side.setCurrentIndex(0)
    dialog.go.click()
    assert ui.warning.call_count == 2
    ui.files.return_value = str(ui.bom), ""
    dialog.choose.click()
    assert dialog.photo is None and ui.warning.call_count == 3
    dialog.reject()
    ui.app.processEvents()
    assert table_content(ui.table) == ui.before
    # A successful import replaces the old index, even if there are no usable refs.
    empty = tmp_path / "no-refs.csv"
    empty.write_text("RefDes,Qty\n?,1\n")
    ui.files.return_value = str(empty), ""
    ui.buttons["导入 BOM（可选）"].click()
    assert not ui.launch.isEnabled()
    dfm_ui.analyze.return_value = []
    from PySide6.QtWidgets import QComboBox
    ui.dialog.findChild(QComboBox).setCurrentIndex(0)
    ui.files.return_value = str(ui.bom), ""
    ui.buttons["导入 BOM（可选）"].click()
    assert ui.launch.isEnabled() and "AI 解读报告" not in ui.buttons
    ui.loader.assert_not_called()
    ui.post.assert_not_called()


@pytest.mark.parametrize("action", ["escape", "close", "missing_config"])
def test_preview_can_be_abandoned_without_sending(review, action):
    ui = review
    if action == "missing_config":
        ui.loader.side_effect = ValueError(KEY)
    dialog = preview(ui)
    if action == "missing_config":
        assert not dialog.send.isEnabled() and KEY not in dialog.target.text()
        dialog.send.click()
    if action == "escape":
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
    else:
        dialog.close_btn.click()
    ui.app.processEvents()
    assert ui.app.activeModalWidget() == ui.dialog and table_content(ui.table) == ui.before
    ui.post.assert_not_called()


@pytest.mark.parametrize("action", ["cancel", "oversize", "timeout", "redirect", "bad_box", "too_long",
                                    "invalid_envelope", "duplicate_key", "missing_evidence"])
def test_exchange_failures_do_not_leak_or_write_findings(review, action):
    ui = review
    dialog = preview(ui)
    dialog.send.click()
    reply = ui.reply
    if action == "cancel":
        dialog.reject()
    elif action == "oversize":
        reply.raw = b"x" * (ai.MAX_BYTES + 1)
        reply.readyRead.emit()
    elif action == "timeout":
        dialog.deadline.timeout.emit()
    else:
        text = '{"observations":[]}'
        if action == "redirect":
            reply.code = 307
        elif action == "bad_box":
            text = '{"observations":[{"ref":"D9","state":"dnp","marker":"right","bbox":null}]}'
        elif action == "too_long":
            text = text.ljust(14_000) + "trailing content"
        elif action == "duplicate_key":
            text = '{"observations":[],"observations":[]}'
        reply.raw = KEY.encode() if action == "invalid_envelope" else wrap("openai", text)
        reply.finished.emit()
    assert not dialog.deadline.isActive() and dialog.reply is None and not dialog.buffer
    assert reply.aborted == (action in ("cancel", "timeout", "oversize"))
    if action == "missing_evidence":
        assert "D9" in dialog.output.toPlainText() and "待补证据" in dialog.output.toPlainText()
        assert "不能据此判断缺件" in dialog.output.toPlainText()
    else:
        assert not dialog.output.toPlainText() and not dialog.tabs.isTabEnabled(1)
    assert not dialog.boxes.isChecked() and KEY not in dialog.status.text()
    assert table_content(ui.table) == ui.before
    dialog.send.click()
    ui.post.assert_called_once()
