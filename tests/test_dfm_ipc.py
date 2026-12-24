import unittest
from clearcam import dfm
from clearcam.model import Board, Layer, Aperture, Flash, Point


class XP(unittest.TestCase):
    def test_screen(self):
        def layer(name, kind, size, **kw):
            return Layer(name, kind, flashes=[Flash(Point(3,3), Aperture(1,"C",size))], **kw)
        drill = layer("D","钻孔",1,drill_plated=True, drill_depth="through",
                      drill_span=(1,3),file_function=("plated","1","3","pth"))
        top = layer("T","顶层线路",1.098,copper_level=1)
        board = Board(layers=[drill,top,layer("B","底层线路",1.1,copper_level=3),
                              layer("I","内层线路",1.2,copper_level=2)])
        def rings(grade=3, ordinary=True):
            rows = dfm.analyze(board,dfm.load_rules(),grade=grade,ordinary=ordinary)
            self.assertTrue(all(r[3] is None for r in rows if r[1]=="孔间净距"))
            return {r[4]:r for r in rows if r[1]=="孔环"}
        for args in [(None,True),(2,False),(3,False)]:
            self.assertIsNone(rings(*args)[""][3])
        result = rings()
        self.assertEqual(result["T"][0],"警示")
        self.assertAlmostEqual(result["T"][2],.049)
        self.assertEqual(result["B"][0],"达到名义阈值")
        self.assertEqual(result["B"][3],.05)
        self.assertIsNone(result["I"][3])
        top.negative=True
        self.assertIsNone(rings()["T"][3])
        for plated in (False,None):
            drill.drill_plated=plated
            self.assertEqual(rings()[""][0],"待复核")
        drill.drill_plated=True
        drill.file_function=()
        self.assertIsNone(rings()[""][3])

    def test_class2(self):
        import math
        drill = Layer("D","钻孔", flashes=[Flash(Point(0,0), Aperture(1,"C",2))],
                      drill_plated=True, drill_depth="through", drill_span=(1,2),
                      file_function=("plated","1","2","pth"))
        top = Layer("T","顶层线路",copper_level=1)
        board = Board(layers=[drill,top])
        def ring(d, radius):
            top.flashes = [Flash(Point(d,0), Aperture(1,"C",2*radius))]
            return next(r for r in dfm.analyze(board,dfm.load_rules(),ordinary=True)
                        if r[1]=="孔环")
        for angle in (89,90,91):
            row = ring(1, math.sqrt(2+2*math.cos(math.radians(angle/2))))
            self.assertEqual(row[0], "警示" if angle>90 else "待复核")
            self.assertIn(f"{angle}°",row[8])
            self.assertEqual(row[2:4], (None,None))
        self.assertIn("破环角 0°", ring(0,2)[8])
        for d,r in [(1,2),(0,.5),(4,2)]:
            self.assertNotIn("名义破环角",ring(d,r)[8])

    def test_dialog(self):
        import csv, json, tempfile
        from pathlib import Path
        from unittest.mock import patch
        from PySide6.QtWidgets import QApplication,QDialog,QComboBox,QTableWidget,QPushButton,QFileDialog
        from clearcam.main_window import MainWindow
        app = QApplication.instance() or QApplication([])
        window = MainWindow()
        window.dfm_action.trigger()
        app.processEvents()
        dialog = app.activeModalWidget()
        from PySide6.QtWidgets import QCheckBox
        dialog.findChild(QCheckBox, 'dfmBatchEnabled').setChecked(False)
        dialog.findChild(QPushButton, 'dfmStart').click()
        grade = dialog.findChild(QComboBox, "dfmGrade")
        table = dialog.findChild(QTableWidget)
        self.assertEqual(grade.currentIndex(),2)
        self.assertTrue(table.rowCount())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"rules.json"
            target = Path(tmp)/"out.csv"
            data = dfm.load_rules()
            data["source"]="采购"
            path.write_text(json.dumps(data),"utf8")
            for title in ("Class 2","本地采购规则"):
                if title != "Class 2":
                    with patch.object(QFileDialog,"getOpenFileName",return_value=(str(path),"")):
                        dialog.findChild(QPushButton, 'dfmGeometryImport').click()
                    self.assertFalse(grade.isEnabled())
                with patch.object(QFileDialog,"getSaveFileName",return_value=(str(target),"")):
                    dialog.findChild(QPushButton, 'dfmExport').click()
                with target.open(encoding="utf-8-sig") as stream:
                    self.assertEqual({r[14] for r in list(csv.reader(stream))[1:] if r[0] in ("IPC 预检", "几何预检")},{title})
        dialog.reject()
        window.deleteLater()
