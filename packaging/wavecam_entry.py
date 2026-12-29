"""Frozen entry and offline smoke check using a synthetic acceptance board."""
from pathlib import Path
import sys,tempfile,traceback
def smoke(sample,report,focused=False,full=False):
    try:
        import shapely,openpyxl
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication,QCheckBox,QPushButton,QTableWidget
        from unittest.mock import patch
        from clearcam import __version__,main_window as mw,dfm_ui,dfm_focus
        from clearcam.dfm import load_rules
        from clearcam.project import load_directory
        from shapely import box
        assert __version__=="1.5.0"
        assert box(0,0,1,1).distance(box(2,0,3,1))==1
        assert openpyxl.Workbook() is not None
        assert load_rules()["unit"]=="mm"
        app=QApplication([sys.argv[0]])
        with tempfile.TemporaryDirectory() as tmp:
            cfg=QSettings(str(Path(tmp)/"test.ini"),QSettings.Format.IniFormat)
            with patch.object(dfm_focus,"default_focus_profile",return_value=(Path(sys.executable).parent/"focus-rules.json" if focused or full else Path(tmp)/"focus-absent.json")),patch.object(mw,"_settings",return_value=cfg),patch.object(dfm_ui,"default_catalog",return_value=(Path(sys.executable).parent/"company-pcb-review.json" if full else Path(tmp)/"absent.json")),patch.object(dfm_ui,"request_parts",side_effect=AssertionError("Offline smoke")),patch("socket.socket.connect",side_effect=AssertionError("Offline smoke")):
                board=load_directory(Path(sample)); assert len(board.layers)==8
                w=mw.MainWindow(); w.set_board(board); w.show()
                if focused: dfm_ui.show_dfm(w,focused=True)
                else: next(a for a in w.analysis_btn.menu().actions() if a.text()=="DFM \u8bc4\u5ba1").trigger()
                app.processEvents(); d=app.activeModalWidget()
                assert d and d.objectName()=="dfmReview" and d.isMaximized()
                if not focused: d.findChild(QCheckBox,"dfmBatchEnabled").setChecked(False)
                d.findChild(QPushButton,"dfmStart").click(); app.processEvents()
                table=d.findChild(QTableWidget,"dfmUnifiedResults"); assert table.rowCount()>0
                count=table.rowCount(); assert not focused or count==16
                if full:
                    from clearcam.dfm_company_ui import CompanyPane
                    pane=d.findChild(CompanyPane); assert pane
                    expected=len(pane.active_scope["rules"]) if pane.active_scope else len(pane.catalog["rules"])
                    assert len(pane.report)==expected
                    if pane.active_scope and pane.active_scope.get("curated"):
                        assert 38<=expected<=100
                    assert count>=expected and sum(table.item(i,0).text()=="本地工艺" for i in range(count))==expected
                d.reject(); w.close(); app.processEvents()
        Path(report).write_text(f"PASS: version={__version__}; GEOS={shapely.geos_version_string}; DFM rows={count}",encoding="utf-8"); return 0
    except BaseException:
        Path(report).write_text(traceback.format_exc(),encoding="utf-8"); return 1
def direct_smoke(gerber,bom,cpl,cache,report):
    """Exercise the frozen three-source pipeline with explicitly provided public test inputs."""
    try:
        import json
        import OCP
        from PySide6.QtWebEngineWidgets import QWebEngineView
        from clearcam.archive import load_archive
        from clearcam.direct_models import analyze_sources
        from clearcam.viewer3d_geometry import board_geometry,job_thickness
        from clearcam import __version__
        board=load_archive(Path(gerber))
        payload=dict(board=board_geometry(board,job_thickness(board)))
        review=analyze_sources(board,payload,gerber,bom,cpl,cache,confirmed=True)
        loaded=review.bind(board,payload)
        assert not loaded.get("production_approved",False)
        detail=dict(status="PASS",version=__version__,ocp=OCP.__version__,
                    accepted=loaded["reference_count"],rejected=len(review.evidence["rejected"]),
                    holes=payload["board"]["through_count"],production_approved=False)
        Path(report).write_text(json.dumps(detail),encoding="utf8")
        return 0
    except BaseException:
        Path(report).write_text(traceback.format_exc(),encoding="utf8")
        return 1


def frozen_gui_smoke(gerber, exchange, report):
    """Verify actual native GUI using only pinned public fixtures."""
    try:
        from clearcam.frozen_gui_smoke import run_public_viewer_smoke
        return run_public_viewer_smoke(gerber, exchange, report, require_frozen=True)
    except Exception as exc:
        # Never overwrite a report and do not expose file paths or input bytes.
        import json
        target=Path(report)
        if target.suffix==".json" and not target.exists():
            try:
                with target.open("x", encoding="utf8") as fh:
                    json.dump({"test_passed":False, "error_type":type(exc).__name__,
                               "production_approved":False}, fh)
            except OSError:
                pass
        return 1


def direct_rc_smoke(gerber,bom,cpl,cache,report,*,require_frozen=True):
    """Explicit local QA only. Never auto-confirm any product reference."""
    import json
    from hashlib import sha256
    target=Path(report)
    if target.suffix!=".json" or target.exists():
        return 1
    try:
        if require_frozen and (sys.platform!="win32" or not getattr(sys,"frozen",False)):
            raise ValueError("Native Windows frozen executable required")
        pins={
            "gerber":"8398075117e11f2b3f7c47fb624205e9c7748aba4ee601295072674b8d224463",
            "bom":"883091c20c90fc30cd4d08f2e20344f4a1ccbdc8ddc016b09378afedfdcd20d7",
            "cpl":"ea36a2f733a47ab1db674e7a9c7c5d6ee333fdd38978aa8f80a93149a25b006c",
        }
        for k,path in zip(pins,(gerber,bom,cpl)):
            f=Path(path)
            if (not f.is_file() or not 0<f.stat().st_size<=32<<20
                    or sha256(f.read_bytes()).hexdigest()!=pins[k]):
                raise ValueError("Public fixture mismatch")
        from clearcam.archive import load_archive
        from clearcam.direct_models import analyze_sources
        from clearcam.viewer3d_geometry import board_geometry,job_thickness
        board=load_archive(Path(gerber))
        payload=dict(board=board_geometry(board,job_thickness(board)))
        review=analyze_sources(board,payload,gerber,bom,cpl,cache,confirmed=True)
        default=review.bind(board,payload)
        refs="C1 C4 C7 C8 R1 R2 R3 R5 R9 R10 R11 R12".split()
        assert set(review.evidence["rc_pending"])==set(refs)
        assert default["reference_count"]==2 and not default.get("rc_static_refs")
        one=review.bind(board,payload,confirmed_rc=("C1",))
        assert one["rc_static_refs"]==["C1"] and one["reference_count"]==3
        loaded=review.bind(board,payload,confirmed_rc=refs)
        assert loaded["reference_count"]==14 and set(loaded["rc_static_refs"])==set(refs)
        assert review.evidence["rc_blocked"]["C2"].endswith("50 V")
        assert "LED1" not in review.evidence["rc_pending"]
        blocked=[]
        for bad in ("C2","LED1"):
            try: review.bind(board,payload,confirmed_rc=[bad])
            except (ValueError,KeyError): blocked.append(bad)
        assert blocked==["C2","LED1"]
        flagged=[m for m in loaded["smt_models"] if m.get("category")]
        assert {m["ref"] for m in flagged}==set(refs)
        assert all(m["category"]=="RC_CONTACT_STATIC" and m["operator_confirmed_fitted"] is True
                   and all(m[k] is False for k in ("production_approved","physical_fit_verified",
                           "animation_allowed","assembly_approved","substitutable"))
                   for m in flagged)
        assert loaded["production_approved"] is False and payload["board"]["through_count"]==84
        detail=dict(test_passed=True,default=2,one_confirmed=3,all_confirmed=14,
                    forbidden_refs=blocked,static_refs=refs,holes=84,
                    frozen=bool(getattr(sys,"frozen",False)),production_approved=False)
        with target.open("x",encoding="utf8") as fh:json.dump(detail,fh)
        return 0
    except Exception as exc:
        with target.open("x",encoding="utf8") as fh:
            json.dump(dict(test_passed=False,error_type=type(exc).__name__,production_approved=False),fh)
        return 1


if __name__=="__main__":
    if len(sys.argv)>1 and sys.argv[1]=="--cpl-format-smoke":
        if len(sys.argv)!=6: sys.exit(2)
        from clearcam.public_cpl_smoke import release_smoke
        sys.exit(release_smoke(*sys.argv[2:]))
    if len(sys.argv)==7 and sys.argv[1]=="--direct-rc-smoke": sys.exit(direct_rc_smoke(*sys.argv[2:]))
    if len(sys.argv)==5 and sys.argv[1]=="--frozen-gui-smoke": sys.exit(frozen_gui_smoke(*sys.argv[2:]))
    if len(sys.argv)==7 and sys.argv[1]=="--direct-smoke": sys.exit(direct_smoke(*sys.argv[2:]))
    if len(sys.argv)==4 and sys.argv[1] in ("--smoke-test","--focus-smoke","--full-smoke"): sys.exit(smoke(*sys.argv[2:],focused=sys.argv[1]=="--focus-smoke",full=sys.argv[1]=="--full-smoke"))
    from clearcam.app import main
    sys.exit(main())
