"""Exercise the desktop review and worklist export with synthetic inputs only."""
import csv
import json
from unittest.mock import Mock

from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QPushButton

from clearcam import dfm_copper_gap_limit, dfm_mask_bridge, dfm_ui, main_window
from clearcam.dfm_scope_profile import MARKER
from clearcam.model import Board
from test_dfm_company import catalog


def test_desktop_exports_distinct_cad_requests_for_identical_labels(tmp_path, monkeypatch):
    expected = {
        "4.16.10a": "cad_locating_holes",
        "4.16.10d": "cad_test_points",
        "4.16.10e": "cad_smd_pads",
    }
    fixture = catalog()
    fixture["source"] = MARKER
    fixture["rules"] = [
        dict(id=key, page=1, title="同名项目", scope="fixture", evidence="同一说明", check="")
        for key in expected
    ]
    path = tmp_path / "synthetic.json"
    path.write_text(json.dumps(fixture), encoding="utf-8")
    monkeypatch.setattr(dfm_ui, "default_catalog", lambda: path)
    monkeypatch.setattr(dfm_ui, "load_rules", lambda: dict(source="fixture", version="1", rules={}))
    for module in (dfm_mask_bridge, dfm_copper_gap_limit):
        monkeypatch.setattr(module, "load_saved", lambda board: None)
    settings = Mock()
    settings.value.side_effect = lambda key, default, **kwargs: default
    monkeypatch.setattr(main_window, "_settings", lambda: settings)
    output = tmp_path / "requests.csv"
    monkeypatch.setattr(dfm_ui.QFileDialog, "getSaveFileName", lambda *args: (str(output), ""))

    app = QApplication.instance() or QApplication([])
    window = main_window.MainWindow()
    dialog = None
    try:
        window.show()
        window.set_board(Board())
        window.dfm_action.trigger()
        app.processEvents()
        dialog = app.activeModalWidget()
        dialog.findChild(QCheckBox, "dfmBatchEnabled").setChecked(False)
        dialog.findChild(QPushButton, "dfmStart").click()
        app.processEvents()
        assert "未闭环规则：3/3" in dialog.findChild(QLabel, "dfmSummary").text()
        dialog.findChild(QPushButton, "dfmEvidenceExport").click()
        with output.open(encoding="utf-8-sig", newline="") as stream:
            header, *rows = csv.reader(stream)
        assert header[4] == "原要求/建议证据"
        assert len(rows) == len(expected)
        assert {row[0] for row in rows} == expected.keys()
        for row in rows:
            assert expected[row[0]] in row[4]
            assert row[9:11] == ["1", "1"]
        grouped_path = tmp_path / "groups.csv"
        monkeypatch.setattr(dfm_ui.QFileDialog, "getSaveFileName", lambda *args: (str(grouped_path), "资料包汇总 CSV (*.csv)"))
        dialog.findChild(QPushButton, "dfmEvidenceExport").click()
        with grouped_path.open(encoding="utf-8-sig", newline="") as stream:
            header, *grouped = csv.reader(stream)
        assert header[0] == "资料包（一次提交）"
        assert set("\n".join(row[2] for row in grouped).splitlines()) == expected.keys()
        assert all(not row[6] for row in grouped)
        assert any("cad_locating_holes" in row[4] and "cad_smd_pads" in row[4] for row in grouped)
    finally:
        if dialog is not None:
            dialog.reject()
        window.close()
        app.processEvents()
