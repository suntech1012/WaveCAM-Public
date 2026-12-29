"""Opt-in, public-only native WaveCAM viewer acceptance smoke.

This is a QA entry point, not a production workflow. The frozen executable must
run this module itself. It never reads company sources or modifies saved user
preferences. Call before normal QApplication/startup:
    run_public_viewer_smoke(gerber, exchange, report)

Both inputs must be the already audited public RP2040 fixtures, exact SHA256.
"""
from hashlib import sha256
from pathlib import Path
import json
import os
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

PINS = {
    "gerber": "6847d5c8802927f0e754ef376bbbfe004603f4f3de82d9d9d7e95412c60085af",
    "exchange": "ba8fe6db1c30bfb274094767f42cdfcbb800562a592a94888c37a62a7680bb58",
}
MAX_BYTES = 32 * 1024 * 1024
EXPECTED_MODELS = 44

def require(condition, diagnostic):
    if not condition:
        raise ValueError(diagnostic)

def public_file(value, kind):
    p = Path(value).absolute()
    require(p.is_file() and not any(q.is_symlink() or getattr(q, "is_junction", lambda:False)() for q in (p, *p.parents)), "redirected or missing public fixture")
    size = p.stat().st_size
    require(0 < size <= MAX_BYTES, "fixture size out of bounds")
    with p.open("rb") as fh:
        raw = fh.read(MAX_BYTES + 1)
    require(len(raw) == size and sha256(raw).hexdigest() == PINS[kind], "public fixture hash mismatch")
    return p

def run_public_viewer_smoke(gerber, exchange, report, *, require_frozen=True):
    """Return 0 on verified pass; failures raise, never write a false pass."""
    report = Path(report).absolute()
    require(not report.exists() and report.suffix == ".json", "new JSON report required")
    if require_frozen:
        require(sys.platform == "win32" and bool(getattr(sys, "frozen", False)), "native Windows frozen executable required")
    gerber = public_file(gerber, "gerber")
    exchange = public_file(exchange, "exchange")
    with TemporaryDirectory(prefix="wavecam-frozen-gui-") as tmp:
        # No original user settings or company rule/board paths read by the test.
        for key in ("LOCALAPPDATA", "APPDATA", "XDG_CONFIG_HOME", "XDG_DATA_HOME"):
            os.environ[key] = tmp
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu --disable-background-networking")
        from PySide6.QtCore import QSettings, QTimer, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QPushButton, QMessageBox
        from PySide6.QtWebEngineWidgets import QWebEngineView
        from clearcam.main_window import MainWindow
        from clearcam.viewer3d import show_viewer
        from clearcam.panelize import build_panel
        from clearcam.panelplan import PanelParams
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, tmp)
        app = QApplication.instance() or QApplication([])
        failures = []
        results = {}
        def click(button):
            require(button.isVisible() and button.isEnabled(), "native viewer button not accessible")
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)

        def wait_for(fn, seconds=90):
            end = monotonic() + seconds
            while monotonic() < end:
                if fn():
                    return
                QTest.qWait(80)
            raise ValueError("Qt operation timed out")

        def js(page, expression):
            answers = []
            page.runJavaScript(expression, answers.append)
            wait_for(lambda: bool(answers), 45)
            return answers[0]

        snapshot = """typeof DATA==='undefined'||!textureAudit||!smtRenderAudit?null:JSON.stringify({
            side,mode,holes:holeAudit?.through||0,texture:textureAudit.points,
            maxError:textureAudit.maxErrorPx, approved:DATA.production_approved,
            models:DATA.models.length+SMT.length, dip:DATA.models.length,
            smt:SMT.length, smtVisible:smtRenderAudit.visible,
            faces:hitFaces.length, assets:Object.keys(DATA.smt_assets).length,
            nativeColorFaces:DATA.models.flatMap(m=>m.triangles).filter(f=>/^rgb_[0-9a-f]{6}$/i.test(f[0])).length,
            cache:window.viewCacheAudit||null })"""
        def state(page, count, side_name=None):
            result = None
            def ready():
                nonlocal result
                raw = js(page, snapshot)
                result = json.loads(raw) if raw else None
                return result is not None and result["models"] == count and (side_name is None or result["side"] == side_name)
            wait_for(ready)
            require(result["mode"] == "3d" and result["approved"] is False and result["holes"] == result["texture"] and result["maxError"] < 1e-6, "viewer geometry audit failed")
            return result

        def dialog_probe(name, count, expected_holes=None):
            dialog = app.activeModalWidget()
            require(isinstance(dialog, QDialog), "3D modal did not open")
            web = dialog.findChild(QWebEngineView)
            require(web is not None, "native WebEngine missing")
            page = web.page()
            def button(label):
                found = [b for b in dialog.findChildren(QPushButton) if b.text() == label]
                require(len(found) == 1, "expected native control missing")
                return found[0]
            bare = state(page, 0, "top")
            if expected_holes is not None:
                require(bare["holes"] == expected_holes, "public hole count mismatch")
            require(not button("仅裸板").isEnabled(), "bare state not initialized")
            with patch.object(QFileDialog, "getOpenFileName", return_value=(str(exchange), "")):
                click(button("载入 SOP 装配参考"))
            front = state(page, count, "top")
            require(front["holes"] == bare["holes"] and front["faces"] > 0 and front["assets"] > 0 and front["smtVisible"] > 0, "population did not render")
            require(front["cache"] is not None, "new renderer cache code missing from frozen resources")
            cache_equal = js(page, """(()=>{const a=canvas.toDataURL(),before=window.viewCacheAudit.hits;draw();return a===canvas.toDataURL()&&window.viewCacheAudit.hits>before&&window.viewCacheAudit.lastHit===true})()""")
            require(cache_equal is True, "same-view cache changed pixels or did not hit")
            require(js(page, """(()=>{yaw+=13;draw();return window.viewCacheAudit.lastHit===false})()""") is True, "rotation did not invalidate view cache")
            require(js(page, """(()=>{yaw-=13;draw();return true})()""") is True, "camera restoration failed")
            # The real page button, not an invented separate demonstration.
            js(page, 'document.getElementById("bottom").click();true')
            back = state(page, count, "bottom")
            require(back["holes"] == bare["holes"], "back hole count changed")
            require(js(page, """(()=>{const a=canvas.toDataURL();draw();return a===canvas.toDataURL()&&window.viewCacheAudit.lastHit===true})()""") is True, "back cache pixel mismatch")
            click(button("仅裸板"))
            cleared = state(page, 0, "top")
            require(cleared["holes"] == bare["holes"] and cleared["assets"] == 0 and not button("仅裸板").isEnabled(), "clear failed")
            results[name] = {"bare": bare, "front": front, "back": back, "cleared": cleared, "same_view_pixels_equal": True, "rotation_invalidates_cache": True, "native_controls": True}
            dialog.reject()

        def guard(fn):
            def wrapped():
                try:
                    fn()
                except Exception as exc:
                    failures.append(type(exc).__name__ + ": " + str(exc))
                    modal = app.activeModalWidget()
                    if isinstance(modal, QDialog):
                        modal.reject()
            return wrapped

        win = MainWindow()
        win.resize(1280, 800)
        win.show()
        app.processEvents()
        try:
            with patch.object(QFileDialog, "getOpenFileNames", return_value=([str(gerber)], "")), patch.object(QMessageBox, "warning", side_effect=lambda *args: failures.append("unexpected warning")):
                win.open_action.trigger()
                require(win.board.layers and win.board.archive_source == gerber, "main window public import failed")
                QTimer.singleShot(700, guard(lambda: dialog_probe("single", EXPECTED_MODELS, 141)))
                click(win.view3d_btn)
                require(not failures and "single" in results, "single modal test failed")
                # The actual native viewer is exercised with the real panel
                # geometry and the same audited public reference, not a mock HTML.
                panel = build_panel(win.board, PanelParams(cols=2, rows=2, contour_route=True, mouse_bite_count=4))
                require(not panel.plan.export_block_reason, "panel reference blocked")
                QTimer.singleShot(700, guard(lambda: dialog_probe("panel", EXPECTED_MODELS*4)))
                show_viewer(win, win.board, panel)
                require(not failures and "panel" in results, "panel native modal test failed")
        finally:
            win.close()
            app.processEvents()
        outcome = {
            "test_passed":True, "frozen":bool(getattr(sys,"frozen",False)),
            "windows":sys.platform=="win32", "native_main_window_import":True,
            "views":results, "public_fixtures":PINS, "production_approved":False,
            "physical_manufacturing_verified":False,
        }
        with report.open("x", encoding="utf8") as fh:
            json.dump(outcome, fh, ensure_ascii=False, indent=2)
    return 0
