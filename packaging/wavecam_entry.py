"""Frozen entry and offline smoke check using a synthetic acceptance board."""
from pathlib import Path
import sys,tempfile,traceback
def smoke(sample,report):
    try:
        import shapely,openpyxl
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication,QCheckBox,QPushButton,QTableWidget
        from unittest.mock import patch
        from clearcam import __version__,main_window as mw,dfm_ui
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
            with patch.object(mw,"_settings",return_value=cfg),patch.object(dfm_ui,"default_catalog",return_value=Path(tmp)/"absent.json"),patch.object(dfm_ui,"request_parts",side_effect=AssertionError("Offline smoke")),patch("socket.socket.connect",side_effect=AssertionError("Offline smoke")):
                board=load_directory(Path(sample)); assert len(board.layers)==8
                w=mw.MainWindow(); w.set_board(board); w.show()
                next(a for a in w.analysis_btn.menu().actions() if a.text()=="DFM \u8bc4\u5ba1").trigger()
                app.processEvents(); d=app.activeModalWidget()
                assert d and d.objectName()=="dfmReview" and d.isMaximized()
                d.findChild(QCheckBox,"dfmBatchEnabled").setChecked(False)
                d.findChild(QPushButton,"dfmStart").click(); app.processEvents()
                table=d.findChild(QTableWidget,"dfmUnifiedResults"); assert table.rowCount()>0
                count=table.rowCount(); d.reject(); w.close(); app.processEvents()
        Path(report).write_text(f"PASS: version={__version__}; GEOS={shapely.geos_version_string}; DFM rows={count}",encoding="utf-8"); return 0
    except BaseException:
        Path(report).write_text(traceback.format_exc(),encoding="utf-8"); return 1
if __name__=="__main__":
    if len(sys.argv)==4 and sys.argv[1]=="--smoke-test": sys.exit(smoke(*sys.argv[2:]))
    from clearcam.app import main
    sys.exit(main())
