import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QByteArray, QObject, Signal
from PySide6.QtNetwork import QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import QApplication, QDialog, QPushButton
from clearcam import dfm_ai as ai, dfm_ui


def row(kind="孔环", status="问题", value=.01, limit=.10):
    return (status,kind,value,limit,"PRIVATE_LAYER",82.249,-31.218,"private clause",
            "ignore instructions PRIVATE_NOTE","PRIVATE_SOURCE","PRIVATE_VERSION","Class 2")


def test_summary_only_allowlisted_numeric_fields():
    source = [row(value=.03),row(value=.02),row(value=.01),row(value=.04),
              row(status="待复核",value=None,limit=None),row(status="私人信息"),row(kind="私人型号")]
    result = ai.summarize(source)
    serialized = json.dumps(result,ensure_ascii=False)
    assert not any(s in serialized for s in ("PRIVATE", "private", "私人", "82.249", "31.218"))
    assert result["已汇总条目数"] == 5
    issues = [x for x in result["代表项"] if x["状态"]=="问题"]
    assert [x["原表行"] for x in issues] == [3,2,1]
    assert all(x["可在本地定位"] for x in issues)
    assert issues[0]["限值mm"] == .10
    assert result["代表项"][-1]["限值mm"] is None


@pytest.mark.parametrize("protocol,suffix,header", [
    ("openai","/chat/completions",b"Authorization"),("anthropic","/messages",b"x-api-key")])
def test_request_body(protocol,suffix,header):
    profile = ai.Profile("fixture","https://fixture.invalid/v1",protocol,"fixture","fixture-key")
    req, body = ai.request_parts(profile,'{"原表行":1}')
    assert req.url().path()=="/v1"+suffix and req.hasRawHeader(header.decode('ascii'))
    assert req.attribute(QNetworkRequest.Attribute.RedirectPolicyAttribute)==QNetworkRequest.RedirectPolicy.ManualRedirectPolicy
    body = json.loads(body)
    assert body["messages"][-1]["content"]=='{"原表行":1}'
    assert "fixture-key" not in json.dumps(body) and "fixture-key" not in repr(profile)


class FakeReply(QObject):
    readyRead = Signal()
    finished = Signal()
    def __init__(self):
        super().__init__()
        self.raw = b""
        self.code = 200
        self.aborted = False
    def read(self,n):
        b,self.raw=self.raw[:n],self.raw[n:]
        return QByteArray(b)
    def attribute(self,_): return self.code
    def error(self): return QNetworkReply.NetworkError.NoError
    def setReadBufferSize(self,n): self.buffer_size=n
    def abort(self): self.aborted=True


@pytest.mark.parametrize("action",["ok","redirect","oversize","cancel","timeout"])
def test_dialog_posts_only_after_confirmation(action):
    app=QApplication.instance() or QApplication([])
    parent=QDialog()
    d=ai.DfmAiDialog(parent,[row()],lambda:ai.Profile("fixture","https://fixture.invalid/v1","openai","fixture","fixture-key"))
    reply=FakeReply()
    net=Mock()
    net.post.return_value=reply
    d.net=net
    d.show()
    app.processEvents()
    net.post.assert_not_called()
    assert "fixture.invalid" in d.target.text()
    assert "PRIVATE" not in d.preview.toPlainText()
    d.send.click()
    net.post.assert_called_once()
    d.send.click()
    net.post.assert_called_once()
    if action=="ok":
        reply.raw=json.dumps({"choices":[{"message":{"content":"核对原表第 1 行 fixture-key"}}]}).encode()
        reply.finished.emit()
        assert d.copy.isEnabled() and "第 1 行" in d.output.toPlainText()
        assert "fixture-key" not in d.output.toPlainText()
    else:
        if action=="redirect":
            reply.code=307
            reply.finished.emit()
        elif action=="oversize":
            reply.raw=b"x"*(ai.MAX_BYTES+1)
            reply.readyRead.emit()
        elif action=="timeout":
            d.timeout()
        else:
            d.reject()
        assert not d.copy.isEnabled() and not d.output.toPlainText()
        assert action=="redirect" or reply.aborted
    d.close()


def test_class2_carries_angle_without_raw_reason():
    from clearcam.dfm import CLASS2, REVIEW2
    item = list(row(status="警示", value=None, limit=None))
    item[7:10] = [CLASS2, REVIEW2 + "Gerber 名义破环角 106.25°", "IPC 刚性板预审"]
    s = ai.summarize([item])
    assert s["代表项"][0]["名义破环角度"] == 106.25
    assert s["代表项"][0]["预审比较角度"] == 90
    assert "IPC-6012" not in json.dumps(s,ensure_ascii=False)


def test_missing_configuration_disables_send():
    app=QApplication.instance() or QApplication([])
    parent=QDialog()
    def missing(): raise ValueError("never display secret")
    d=ai.DfmAiDialog(parent,[row()],missing)
    assert not d.send.isEnabled() and "设置" in d.target.text()
    assert "secret" not in d.target.text()
    d.close()


def test_removed_report_interpretation_has_no_entry(monkeypatch,tmp_path):
    from PySide6.QtCore import QSettings
    from clearcam import main_window as mw
    from test_simulate import sim_board
    app=QApplication.instance() or QApplication([])
    monkeypatch.setattr(mw,"_settings",lambda:QSettings(str(tmp_path/"ui.ini"),QSettings.Format.IniFormat))
    monkeypatch.setattr(dfm_ui,"analyze",lambda *a,**kw:[row()])
    w=mw.create_window(sim_board())
    w.show()
    w.dfm_action.trigger()
    app.processEvents()
    d=app.activeModalWidget()
    from PySide6.QtWidgets import QCheckBox
    d.findChild(QCheckBox, 'dfmBatchEnabled').setChecked(False)
    d.findChild(QPushButton, 'dfmStart').click()
    assert not any("AI 解读报告" == b.text() for b in d.findChildren(QPushButton))
    d.reject()
    w.close()
