import csv
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock

from PySide6.QtCore import QSettings
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QMessageBox, QPushButton
import pytest

from clearcam import dfm_ui, main_window as mw
from clearcam.dfm_ai import Profile
from clearcam.dfm_batch_ai import read_advice, BatchReview
from clearcam.dfm_company_ui import CompanyPane, write_review
from test_dfm_company import board, catalog


def test_batch_validates_ids_and_preserves_pending():
    p = Profile("fixture", "https://fake.invalid/v1", "openai", "test", "invalid-fixture-key")
    keys = ((1, "private-rule-id", "待补证据"),)
    def wrap(rows):
        raw = json.dumps({"items": rows}, ensure_ascii=False)
        return json.dumps({"choices": [{"message": {"content": raw}}]}).encode()
    accepted = read_advice(wrap([{"row": 1, "state": "已有初筛证据", "note": "先补工艺文件"}]), p, keys)
    assert accepted["private-rule-id"].state == "待补证据"
    for rows in ([], [{"row": 2, "state": "待补证据", "note": "检查"}],
                 [{"row": 1, "state": "合格", "note": "检查"}]):
        with pytest.raises(ValueError):
            read_advice(wrap(rows), p, keys)


@pytest.fixture
def llm():
    received = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass
        def do_POST(self):
            size = int(self.headers["Content-Length"])
            payload = json.loads(self.rfile.read(size))
            batch = json.loads(payload["messages"][-1]["content"])
            received.append(batch)
            assert self.headers["Authorization"] == "Bearer fake-offline-key"
            result = {"items": [{"row": row["row"], "state": "待补证据", "note": "复核所需证据。"}
                                for row in batch["items"]]}
            if "/bad/" in self.path and len(received) == 2:
                result["items"].pop()
            answer = {"choices": [{"message": {"content": json.dumps(result, ensure_ascii=False)}}]}
            raw = json.dumps(answer).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield (f"http://127.0.0.1:{server.server_port}/v1", received)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)


def test_start_reviews_all_137_with_one_approval(tmp_path, monkeypatch, llm):
    app = QApplication.instance() or QApplication([])
    base, received = llm
    p = Profile("fixture", base, "openai", "test", "fake-offline-key")
    cfg = QSettings(str(tmp_path/"qa.ini"), QSettings.Format.IniFormat)
    monkeypatch.setattr(mw, "_settings", lambda: cfg)
    monkeypatch.setattr(dfm_ui, "load_profile", lambda _: p)
    # Inject an all-eligible queue only to stress the batch transport; production selects only unresolved evidence-based cases.
    from clearcam import dfm_batch_ai
    monkeypatch.setattr(dfm_ui, "ai_candidates", lambda report: report)
    monkeypatch.setattr(dfm_batch_ai, "ai_candidates", lambda report: report)
    profile = catalog()
    profile["source"] = "DO_NOT_SEND_SOURCE"
    profile["rules"] = [dict(id=f"private_rule_{i}", page=1, title=f"Synthetic {i}",
                             scope="synthetic test", evidence="engineering note", check="") for i in range(1,138)]
    rule_path = tmp_path/"profile.json"
    rule_path.write_text(json.dumps(profile), encoding="utf-8")
    monkeypatch.setattr(dfm_ui,"default_catalog",lambda:rule_path)
    approvals = []
    def approve(q):
        assert base in q.text() and not received
        assert "DO_NOT_SEND_SOURCE" not in q.detailedText()
        assert "private_rule_" not in q.detailedText()
        approvals.append(q)
    monkeypatch.setattr(QMessageBox, "exec", approve)
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda q: next(b for b in q.buttons() if "授权" in b.text()))
    w=mw.create_window(board())
    w.show()
    w.dfm_action.trigger();app.processEvents()
    d=app.activeModalWidget()
    try:
        assert not received and not any("装配图" in b.text() for b in d.findChildren(QPushButton))
        pane=d.findChild(CompanyPane)
        batch=d.findChild(BatchReview)
        d.findChild(QPushButton,"dfmStart").click()
        deadline=time.monotonic()+28
        while batch.running and time.monotonic()<deadline:
            QTest.qWait(8)
        assert not batch.running, (batch.done, len(received))
        assert len(approvals)==1 and len(received)==14
        assert [x["row"] for req in received for x in req["items"]]==list(range(1,138))
        assert len(pane.advice)==137 and pane.table.rowCount()==137
        assert "137 / 137" in next(lbl.text() for lbl in d.findChildren(QLabel) if lbl.text().startswith("AI："))
        assert not pane.manual
        path = tmp_path/"out.csv"
        write_review(path, pane.report, pane.manual, advice=pane.advice)
        with path.open(encoding="utf-8-sig") as stream:
            rows=list(csv.reader(stream))
        assert len(rows)==138 and rows[1][-2:]==["待补证据","复核所需证据。"]
    finally:
        d.reject(); w.close();app.processEvents()

def test_batch_stops_without_claiming_missing_rows(llm):
    app = QApplication.instance() or QApplication([])
    from clearcam.dfm_batch_ai import prepare_batches
    from clearcam.dfm_company import Result
    base, received = llm
    profile = Profile("fixture", base + "/bad", "openai", "test", "fake-offline-key")
    report = [(dict(id=f"private-{i}", title="Synthetic", scope="Synthetic", evidence="None"),
               Result("待补证据", "No source")) for i in range(20)]
    batch = BatchReview()
    ended, rows = [], {}
    batch.progress.connect(lambda _, __, updates: rows.update(updates))
    batch.ended.connect(lambda *args: ended.append(args))
    batch.start(profile, prepare_batches(report, [], lambda x: x))
    limit = time.monotonic() + 8
    while batch.running and time.monotonic() < limit:
        QTest.qWait(8)
    assert len(received) == 2 and len(rows) == 10
    assert ended == [("返回缺项或格式无法核验", 10, 20)]

def test_ai_first_queues_only_uncertain_rows(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from clearcam.dfm_batch_ai import Advice
    app = QApplication.instance() or QApplication([])
    w = SimpleNamespace(board=board(), canvas=Mock())
    data = catalog()
    pane = CompanyPane(None, w, data)
    pane.refresh()
    pane.ai_running = True
    pane.filter.setCurrentIndex(0)
    pane.pick(0)
    assert not pane.record.isEnabled()
    pane.ai_running = False
    ids = [i["id"] for i, _ in pane.report]
    pane.apply_advice({
        ids[0]: Advice("待补证据", "缺少资料"),
        ids[1]: Advice("已有初筛证据", "有实测依据"),
        ids[2]: Advice("风险提示", "存在净距风险"),
        ids[3]: Advice("建议人工复核", "资料相互冲突"),
    })
    assert pane.ai_summary() == (2, 1, 1, 0)
    for mode, expected in [(1,[ids[0],ids[3]]), (4,[ids[2]]), (5,[ids[1]]), (6,[ids[4]])]:
        pane.filter.setCurrentIndex(mode)
        assert [i["id"] for i, _ in pane.visible_ids] == expected
    pane.manual[ids[0]] = ("人工确认符合", "已人工核对")
    pane.filter.setCurrentIndex(1)
    assert [i["id"] for i, _ in pane.visible_ids] == [ids[3]]
    assert pane.ai_summary() == (1, 1, 1, 0)
    pane.close()


def test_risk_only_with_row_level_evidence():
    p = Profile("fixture", "https://fake.invalid/v1", "openai", "test", "invalid-fixture-key")
    variants = [(1,"risk","风险候选"), (2,"unknown","待补证据"), (3,"clear","初筛未发现")]
    payload = {"items":[{"row":1,"state":"风险提示","note":"尺寸低于目标"},
                        {"row":2,"state":"风险提示","note":"没有尺寸"},
                        {"row":3,"state":"已有初筛证据","note":"有初筛证据"}]}
    raw = json.dumps({"choices":[{"message":{"content":json.dumps(payload)}}]}).encode()
    result = read_advice(raw,p,variants)
    assert [result[k].state for k in ("risk","unknown","clear")] == ["风险提示","待补证据","已有初筛证据"]

def test_issue_and_improvement_only_for_resolved_ai_rows():
    p = Profile("fixture", "https://fake.invalid/v1", "openai", "test", "fixture-key")
    expected = ((1,"r","风险候选"), (2,"p","待补证据"), (3,"c","初筛未发现"))
    rows = [{"row":i,"state":state,"note":"见本地初筛","problem":"丝印与开窗间距偏小",
             "improvement":"在设计中移动丝印，重新运行净距检查。"}
            for i,state in ((1,"风险提示"),(2,"风险提示"),(3,"已有初筛证据"))]
    raw=json.dumps({"choices":[{"message":{"content":json.dumps({"items":rows})}}]}).encode()
    result=read_advice(raw,p,expected)
    assert result["r"].problem=="丝印与开窗间距偏小" and result["r"].improvement
    assert not result["p"].problem and not result["p"].improvement
    assert result["c"].problem=="本次初筛范围内未发现异常。"
