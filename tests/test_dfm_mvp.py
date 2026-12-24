import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtWidgets import QApplication, QDialog, QTableWidget, QPushButton
from clearcam import dfm, main_window
from clearcam.model import Board, Layer, Aperture, Draw, Flash, Point


class Checklist(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        p = [Point(0, 0), Point(10, 0), Point(10, 10), Point(0, 10)]
        frame = Layer("frame", "板框", file_function=("profile",),
                      draws=[Draw(a, b, Aperture(1, "C", .1))
                             for a, b in zip(p, p[1:]+p[:1])])
        points = [Point(.25, 3), Point(1.375, 3)]
        holes = Layer("holes", "钻孔", drill_plated=True, drill_span=(1, 2),
                      drill_depth="through", flashes=[Flash(x, Aperture(2, "C", 1)) for x in points])
        pads = Layer("pads", "顶层线路", copper_level=1,
                     flashes=[Flash(x, Aperture(3, "C", 1.25)) for x in points])
        self.board = Board(layers=[frame, holes, pads])
        self.data = dfm.load_rules()
        self.data.update(source="synthetic", version="test")
        for rule in self.data["rules"].values():
            rule.update(min_mm=.25, clause="test")

    def test_geometry(self):
        rows = dfm.analyze(self.board, self.data)
        self.assertEqual({r[1]: r[2] for r in rows if r[0]=="问题"},
                         {"孔间净距": .125, "孔环": .125, "板外孔": -.25, "铜到板框": -.375})
        self.assertTrue(any(r[0]=="范围内未见异常" for r in rows))
        self.board.layers[0].draws.pop()
        self.assertEqual(sum(r[0]=="待复核" for r in dfm.analyze(self.board, self.data)), 2)
        self.board.layers[1].flashes.pop()
        self.board.layers[1].drill_plated = False
        self.assertEqual(sum(r[0]=="不适用" for r in dfm.analyze(self.board, self.data)), 2)
        self.board.layers *= 22
        self.assertEqual({r[0] for r in dfm.analyze(self.board, self.data)}, {"待复核"})

    def test_normal(self):
        for layer in self.board.layers[1:]:
            layer.flashes = [Flash(p, layer.flashes[0].aperture)
                             for p in (Point(3, 3), Point(7, 7))]
        self.data["rules"]["ring"]["min_mm"] = .125
        rows = dfm.analyze(self.board, self.data)
        self.assertEqual({r[0] for r in rows}, {"范围内未见异常"})
        self.data["rules"]["ring"]["enabled"] = False
        self.assertFalse(any(r[1]=="孔环" for r in dfm.analyze(self.board, self.data)))
        self.board.layers[0].file_function = ()
        self.assertEqual(sum(r[0]=="待复核" for r in dfm.analyze(self.board, self.data)), 2)

    def test_public_geometry(self):
        rows = dfm.analyze(self.board, dfm.load_rules())
        self.assertTrue(all(r[3] is None for r in rows))
        self.assertEqual(next(r[2] for r in rows if r[0]=="几何异常"), -.25)
        self.assertEqual(next(r[2] for r in rows if r[1]=="孔间净距" and r[2] is not None), .125)

    def test_config(self):
        self.assertEqual({r[0] for r in dfm.analyze(self.board, dfm.load_rules())}, {"未配置", "几何异常", "待复核"})
        path = self.path / "rules.json"
        for value in [-1, True, float("inf"), float("nan"), 0]:
            rule = self.data["rules"]["ring"]
            rule["min_mm"] = value
            if value == 0:
                rule["unknown"] = True
            path.write_text(json.dumps(self.data))
            with self.assertRaises(ValueError):
                dfm.load_rules(path)

    @patch.object(main_window, "_settings")
    def test_menu(self, settings):
        settings.return_value.value.side_effect = lambda key, default, **kw: default
        app = QApplication.instance() or QApplication([])
        w = main_window.MainWindow()
        w.set_board(self.board)
        w.show()
        app.processEvents()
        action = next(a for a in w.analysis_btn.menu().actions() if a.text()=="DFM 评审")
        action.trigger()
        app.processEvents()
        default = app.activeModalWidget()
        from PySide6.QtWidgets import QCheckBox
        default.findChild(QCheckBox, 'dfmBatchEnabled').setChecked(False)
        default.findChild(QPushButton, 'dfmStart').click()
        self.assertEqual(default.findChild(QTableWidget).item(0, 0).text(), "未配置")
        from PySide6.QtWidgets import QComboBox, QCheckBox
        grade = default.findChild(QComboBox,"dfmGrade")
        confirm = default.findChild(QCheckBox)
        self.assertEqual(grade.currentIndex(), 2)
        grade.setCurrentIndex(3)
        confirm.click()
        self.assertTrue(confirm.isChecked())
        path = self.path / "local.json"
        path.write_text(json.dumps(self.data))
        with patch("clearcam.dfm_ui.QFileDialog.getOpenFileName", return_value=(str(path), "")):
            next(b for b in default.findChildren(QPushButton) if "JSON" in b.text()).click()
        self.assertFalse(grade.isEnabled())
        self.assertEqual(default.findChild(QTableWidget).item(2, 0).text(), "问题")
        default.reject()
        with patch("clearcam.dfm_ui.load_rules", return_value=self.data):
            action.trigger()
        app.processEvents()
        dialog = app.activeModalWidget()
        self.assertIsInstance(dialog, QDialog)
        from PySide6.QtWidgets import QCheckBox
        dialog.findChild(QCheckBox, 'dfmBatchEnabled').setChecked(False)
        dialog.findChild(QPushButton, 'dfmStart').click()
        table = dialog.findChild(QTableWidget)
        self.assertEqual(table.item(2, 0).text(), "问题")
        table.selectRow(2)
        app.processEvents()
        self.assertEqual(w.canvas.highlight_component.x, .25)
        pos = w.canvas.to_screen(.25, 3)
        self.assertAlmostEqual(pos.x(), w.canvas.width()/2, delta=1)
        self.assertAlmostEqual(pos.y(), w.canvas.height()/2, delta=1)
        out = self.path / "test.csv"
        with patch("clearcam.dfm_ui.QFileDialog.getSaveFileName", return_value=(str(out), "")):
            dialog.findChild(QPushButton,'dfmExport').click()
        with out.open(encoding="utf-8-sig") as stream:
            self.assertEqual(len([r for r in list(csv.reader(stream))[1:] if r[0] in ("IPC 预检","几何预检")]), table.rowCount())
        dialog.reject()
        w.hide()




    def test_stress(self):
        from time import process_time
        frame, first, pads = self.board.layers
        frame.draws = [Draw(Point(d.start.x*11, d.start.y*11),
                            Point(d.end.x*11, d.end.y*11), d.aperture)
                       for d in frame.draws]
        tool = Aperture(5, "C", .8)
        second = Layer("NPTH", "钻孔", drill_depth="through", drill_plated=False)
        first.flashes = []
        for y in range(50):
            for x in range(60):
                (first, second)[x%2].flashes.append(Flash(Point(x+1, 2*y+1), tool))
        self.board.layers.extend([second, Layer("silk", "底层丝印", flashes=first.flashes*4),
                                  Layer("bottom", "底层线路", flashes=second.flashes*4)])
        start = process_time()
        rows = dfm.analyze(self.board, self.data)
        print("3000 CPU seconds", process_time()-start)
        edges = [r for r in rows if r[1]=="板外孔"]
        self.assertEqual(len(edges), 3000)
        self.assertTrue(all(r[0]=="范围内未见异常" for r in edges))
        pairs = [r for r in rows if r[1]=="孔间净距"]
        self.assertEqual(len(pairs), 2950)
        self.assertTrue(all(r[0]=="问题" and abs(r[2]-.2)<1e-10 for r in pairs))
        import ast
        actual = set()
        for row in pairs:
            x,y = row[5:7]
            u,v = ast.literal_eval(row[8][row[8].index("("):])
            self.assertEqual((abs(x-u),y), (1,v))
            actual.add((min(x,u),y))
        self.assertEqual(actual,
                         {(x+1,2*y+1) for x in range(59) for y in range(50)})
        self.data["rules"]["hole_gap"]["min_mm"] = 1.3
        rows = dfm.analyze(self.board, self.data)
        self.assertEqual(sum(r[:2]==("问题","孔间净距") for r in rows), 5000)
        self.assertTrue(any(r[:2]==("待复核","孔间净距") for r in rows))

    def test_slots(self):
        frame, drill, _ = self.board.layers
        tool = Aperture(1,"C",1)
        drill.draws = [Draw(Point(2,2),Point(4,4),tool)]
        drill.flashes = [Flash(Point(3.8,2.2),tool),
                         Flash(Point(9,7),Aperture(2,"O",3,1,rotation=45))]
        rows = dfm.analyze(self.board,self.data)
        self.assertAlmostEqual(next(r[2] for r in rows if r[1]=="孔间净距"), .8*2**.5-1)
        self.assertAlmostEqual(next(r[2] for r in rows if r[5]==9 and r[1]=="板外孔"),
                               .5-2**-.5)
        self.assertEqual({r[0] for r in dfm.analyze(self.board,dfm.load_rules())
                          if r[1] in ("孔间净距","板外孔")}, {"未配置", "几何异常"})
        frame.draws.pop()
        self.assertEqual({r[0] for r in dfm.analyze(self.board,self.data)
                          if r[1]=="板外孔"}, {"待复核"})
        drill.draws.append(Draw(Point(4,4),Point(6,4),tool))
        self.assertEqual({r[0] for r in dfm.analyze(self.board,self.data)
                          if r[1]=="孔间净距"}, {"待复核"})

    def test_uncertain(self):
        drill = self.board.layers[1]
        for depth in ("blind","buried","","through"):
            drill.drill_depth = depth
            if depth=="through":
                drill.flashes.append(drill.flashes[0])
            self.assertEqual({r[0] for r in dfm.analyze(self.board,self.data)
                              if r[1]!="铜到板框"}, {"待复核"})
