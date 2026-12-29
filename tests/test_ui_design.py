"""Visual navigation acceptance for the Fluent-inspired chrome."""
from unittest.mock import patch
from PySide6.QtWidgets import QApplication, QCheckBox, QPushButton, QTableWidget
from PySide6.QtGui import QFontDatabase, QFont
from clearcam import main_window, dfm_ui
from clearcam.ui_theme import CYBER, PORCELAIN
from test_post import board

def test_main_navigation(tmp_path):
    app=QApplication.instance() or QApplication([])
    for font in ("msyh.ttc","msyhbd.ttc","segoeui.ttf"):
        QFontDatabase.addApplicationFont("C:/Windows/Fonts/"+font)
    app.setFont(QFont("Microsoft YaHei UI",10))
    with patch.object(main_window, "_settings") as settings, patch.object(dfm_ui, "default_catalog", return_value=tmp_path/"absent"):
        settings.return_value.value.side_effect=lambda key, default, **kw: default
        w=main_window.MainWindow()
        sample=board()
        w.set_board(sample)
        w.show()
        try:
            for width in (1440, 960):
                w.resize(width,700); app.processEvents()
                assert w.dfm_btn.isVisible()
                assert w.dfm_btn.geometry().right() < w.analysis_btn.geometry().left()
                assert w.analysis_btn.geometry().right() < w.width()
            w.resize(800,600); app.processEvents()
            assert not w.dfm_btn.isVisible()
            assert w.dfm_action in w.analysis_btn.menu().actions()
            assert w.analysis_btn.isVisible()
            w.resize(1440,900); app.processEvents()
            w.dfm_btn.click(); app.processEvents()
            d=app.activeModalWidget()
            assert d and d.isMaximized()
            d.findChild(QCheckBox,"dfmBatchEnabled").setChecked(False)
            d.findChild(QPushButton,"dfmStart").click(); app.processEvents()
            assert d.findChild(QTableWidget,"dfmUnifiedResults").rowCount()>0
            d.reject(); app.processEvents()
            w.set_appearance(CYBER); app.processEvents()
            assert w.appearance==CYBER and w.board is sample
            w.set_appearance(PORCELAIN); app.processEvents()
            assert w.appearance==PORCELAIN and w.board is sample
        finally:
            if app.activeModalWidget():
                app.activeModalWidget().reject()
            w.close(); app.processEvents()
