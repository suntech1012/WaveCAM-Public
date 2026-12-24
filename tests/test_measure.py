"""Measurement regressions: point-to-point, edge-to-edge, hole pitch (Ctrl+M)."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from clearcam.canvas import GerberCanvas
from clearcam.main_window import MainWindow
from clearcam.measure import MeasuredHole, hole_pitch, item_distance, pick_hole, segment_segment_closest
from clearcam.model import Aperture, Board, Draw, Flash, Layer, Point


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(scope="module")
def canvas(qapp):
    widget = GerberCanvas()
    widget.resize(800, 600)
    widget.show()
    qapp.processEvents()
    yield widget


def rect_board() -> Board:
    layer = Layer(name="top.gtl", kind="顶层线路")
    layer.flashes.append(Flash(Point(2, 5), Aperture(code=10, shape="R", size_x=2.0, size_y=2.0)))
    layer.flashes.append(Flash(Point(18, 5), Aperture(code=11, shape="R", size_x=2.0, size_y=2.0)))
    return Board(layers=[layer])


def line_board() -> Board:
    layer = Layer(name="top.gtl", kind="顶层线路")
    aperture = Aperture(code=10, shape="C", size_x=0.2)
    layer.draws.append(Draw(Point(0, 5), Point(10, 5), aperture))
    layer.draws.append(Draw(Point(0, 6), Point(10, 6), aperture))
    return Board(layers=[layer])


def setup_canvas(canvas: GerberCanvas, board: Board, kind: str = "point") -> GerberCanvas:
    canvas.set_measure_mode(False)
    canvas.set_board(board)
    canvas.fit()
    canvas.set_measure_kind(kind)
    canvas.set_measure_mode(True)
    return canvas


def click(canvas: GerberCanvas, board_x: float, board_y: float) -> None:
    sp = canvas.to_screen(board_x, board_y)
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     QPoint(round(sp.x()), round(sp.y())))


def test_segment_distance_math():
    c1, c2 = segment_segment_closest((0, 0), (10, 0), (0, 1), (10, 1))
    assert c1[1] == pytest.approx(0) and c2[1] == pytest.approx(1)
    c1, c2 = segment_segment_closest((0, 0), (10, 10), (0, 10), (10, 0))
    assert c1 == pytest.approx(c2, abs=1e-9)  # crossing segments touch


def test_edge_to_edge_rects(canvas):
    setup_canvas(canvas, rect_board())
    geom = canvas.renderer.geometry(canvas.board.layers[0])
    dist, _, _ = item_distance(geom.items[0], geom.items[1])
    assert dist == pytest.approx(14.0, abs=1e-6)  # 16 centre - 1 - 1


def test_edge_to_edge_lines_width_compensation(canvas):
    setup_canvas(canvas, line_board())
    geom = canvas.renderer.geometry(canvas.board.layers[0])
    dist, _, _ = item_distance(geom.items[0], geom.items[1])
    assert dist == pytest.approx(0.8, abs=1e-6)  # 1.0 centreline - 0.2 copper


def test_edge_to_edge_overlap_reports_zero(canvas):
    layer = Layer(name="top.gtl", kind="顶层线路")
    layer.flashes.append(Flash(Point(2, 5), Aperture(code=10, shape="R", size_x=2.0, size_y=2.0)))
    layer.flashes.append(Flash(Point(3, 5), Aperture(code=11, shape="R", size_x=2.0, size_y=2.0)))
    setup_canvas(canvas, Board(layers=[layer]))
    geom = canvas.renderer.geometry(canvas.board.layers[0])
    dist, _, _ = item_distance(geom.items[0], geom.items[1])
    assert dist == pytest.approx(0.0, abs=1e-6)  # boundaries intersect -> zero gap


def test_point_to_point_snap_and_distance(canvas, qapp):
    setup_canvas(canvas, rect_board())
    click(canvas, 2.1, 5.1)  # near centre -> snaps exactly
    click(canvas, 17.9, 4.9)
    qapp.processEvents()
    result = canvas._measure_result
    assert result is not None
    assert result["a"] == pytest.approx((2.0, 5.0), abs=1e-9)
    assert result["b"] == pytest.approx((18.0, 5.0), abs=1e-9)
    ax, ay = result["a"]
    bx, by = result["b"]
    assert ((bx - ax) ** 2 + (by - ay) ** 2) ** 0.5 == pytest.approx(16.0, abs=1e-9)
    canvas.grab()  # overlay paint must not crash


def test_edge_to_edge_via_clicks(canvas, qapp):
    setup_canvas(canvas, rect_board(), kind="edge")
    click(canvas, 2, 5)
    click(canvas, 18, 5)
    qapp.processEvents()
    assert canvas._measure_result is not None
    assert canvas._measure_result["dist"] == pytest.approx(14.0, abs=1e-6)
    canvas.grab()


def test_measure_distance_mirror_invariant(canvas, qapp):
    setup_canvas(canvas, rect_board(), kind="edge")
    click(canvas, 2, 5)
    click(canvas, 18, 5)
    qapp.processEvents()
    normal = canvas._measure_result["dist"]
    canvas.set_mirrored(True)
    canvas._measure_sel = []
    canvas._measure_result = None
    click(canvas, 2, 5)
    click(canvas, 18, 5)
    qapp.processEvents()
    assert canvas._measure_result["dist"] == pytest.approx(normal, abs=1e-9)
    canvas.set_mirrored(False)


def test_escape_clears_selection(canvas, qapp):
    setup_canvas(canvas, rect_board())
    click(canvas, 2, 5)
    qapp.processEvents()
    assert len(canvas._measure_sel) == 1
    QTest.keyClick(canvas, Qt.Key.Key_Escape)
    assert canvas._measure_sel == []
    assert canvas._measure_result is None


def test_ctrl_m_shortcut(qapp):
    win = MainWindow()
    win.set_board(rect_board())
    win.show()
    win.activateWindow()
    qapp.processEvents()
    assert not win.canvas.measure_mode
    QTest.keyClick(win, Qt.Key.Key_M, Qt.KeyboardModifier.ControlModifier)
    qapp.processEvents()
    assert win.canvas.measure_mode
    assert win.measure_btn.isChecked()
    assert win.point_action.isChecked()
    QTest.keyClick(win, Qt.Key.Key_M, Qt.KeyboardModifier.ControlModifier)
    qapp.processEvents()
    assert not win.canvas.measure_mode
    win.close()


def test_measure_dropdown_menu(qapp):
    win = MainWindow()
    win.set_board(rect_board())
    win.show()
    qapp.processEvents()
    assert win.measure_btn.menu() is win.measure_menu
    assert [a.text() for a in win.measure_menu.actions()] == ["点对点测量", "边对边测量", "最短净距", "最小孔环", "孔径", "孔距"]
    win.point_action.trigger()
    assert win.canvas.measure_mode and win.canvas.measure_kind == "point"
    assert win.point_action.isChecked() and not win.edge_action.isChecked()
    win.edge_action.trigger()
    assert win.canvas.measure_mode and win.canvas.measure_kind == "edge"
    win.edge_action.trigger()  # selecting the active kind again turns it off
    assert not win.canvas.measure_mode
    assert not win.edge_action.isChecked()
    win.hole_size_action.trigger()
    assert win.canvas.measure_mode and win.canvas.measure_kind == "hole_size"
    assert win.hole_size_action.isChecked() and not win.hole_pitch_action.isChecked()
    win.hole_pitch_action.trigger()
    assert win.canvas.measure_mode and win.canvas.measure_kind == "hole_pitch"
    assert win.hole_pitch_action.isChecked() and not win.hole_size_action.isChecked()
    assert not win.point_action.isChecked()
    assert win.measure_btn.isChecked()
    assert win.hole_size_action.icon().isNull()
    assert win.hole_pitch_action.icon().isNull()
    assert not hasattr(win, "hole_size_btn") and not hasattr(win, "hole_pitch_btn")
    win.hole_pitch_action.trigger()
    assert not win.canvas.measure_mode and not win.measure_btn.isChecked()
    win.close()


def drill_board() -> Board:
    drill = Layer(name="board.drl", kind="钻孔")
    drill.flashes.append(Flash(Point(10, 10), Aperture(code=1, shape="C", size_x=1.0)))
    drill.flashes.append(Flash(Point(12.54, 10), Aperture(code=2, shape="C", size_x=0.8)))
    drill.flashes.append(Flash(Point(10, 15), Aperture(code=3, shape="C", size_x=3.2)))
    copper = Layer(name="top.gtl", kind="顶层线路")
    copper.flashes.append(Flash(Point(30, 30), Aperture(code=10, shape="C", size_x=2.0)))
    return Board(layers=[copper, drill])


def test_hole_diameter_single_click(canvas, qapp):
    setup_canvas(canvas, drill_board(), kind="hole_size")
    click(canvas, 10.1, 9.9)
    qapp.processEvents()
    assert canvas._measure_sel == [MeasuredHole(10.0, 10.0, 1.0, 1.0)]  # the tool's own C value
    assert canvas._measure_result is None
    canvas.grab()  # diameter tag must paint


def test_hole_pitch_two_clicks(canvas, qapp):
    setup_canvas(canvas, drill_board(), kind="hole_pitch")
    click(canvas, 10, 10)
    click(canvas, 12.54, 10)
    qapp.processEvents()
    result = canvas._measure_result
    assert result["pitch"] == pytest.approx(2.54, abs=1e-9)
    assert result["dx"] == pytest.approx(2.54, abs=1e-9)
    assert result["dy"] == pytest.approx(0.0, abs=1e-9)
    assert result["gap"] == pytest.approx(2.54 - (1.0 + 0.8) / 2, abs=1e-9)  # edge to edge
    assert result["dia_a"] == 1.0 and result["dia_b"] == 0.8
    click(canvas, 10, 15)  # third pick restarts from the new hole
    qapp.processEvents()
    assert canvas._measure_sel == [MeasuredHole(10.0, 15.0, 3.2, 3.2)]
    canvas.grab()


def test_hole_pick_rules():
    board = drill_board()
    assert pick_hole(board, (10.9, 14.2), 0.3) == MeasuredHole(10.0, 15.0, 3.2, 3.2)  # inside the big hole
    assert pick_hole(board, (13.2, 10), 0.3) == MeasuredHole(12.54, 10.0, 0.8, 0.8)  # nearest edge
    assert pick_hole(board, (20, 20), 0.3) is None  # nothing in range
    assert pick_hole(board, (30, 30), 0.3) is None  # a copper pad is not a hole
    board.layers[1].visible = False
    assert pick_hole(board, (10, 10), 0.3) == MeasuredHole(10.0, 10.0, 1.0, 1.0)  # eye state is irrelevant


def test_hole_measure_mirror_invariant(canvas, qapp):
    setup_canvas(canvas, drill_board(), kind="hole_pitch")
    canvas.set_mirrored(True)
    click(canvas, 10, 10)
    click(canvas, 12.54, 10)
    qapp.processEvents()
    assert canvas._measure_result["pitch"] == pytest.approx(2.54, abs=1e-9)
    canvas._measure_hover = MeasuredHole(10.0, 15.0, 3.2, 3.2)  # hover preview of the next pick
    canvas.grab()
    canvas.set_mirrored(False)
def test_slot_and_rotated_ellipse_size_and_pitch(canvas, qapp):
    from math import pi, sqrt
    drill=Layer("measured.drl","钻孔",draws=[Draw(Point(1,2),Point(5,6),Aperture(1,"C",1.2))],
                flashes=[Flash(Point(11,4),Aperture(2,"ELLIPSE",4,2,rotation=90)),
                         Flash(Point(3,12),Aperture(3,"O",1,4))])
    b=Board(layers=[drill])
    slot=pick_hole(b,(5.3,6.25),.01)
    assert slot.center==(3,4) and slot.angle==pytest.approx(pi/4)
    assert slot.major==pytest.approx(4*sqrt(2)+1.2) and slot.minor==1.2
    ell=pick_hole(b,(11,5.85),.01)
    assert (ell.major,ell.minor,ell.shape)==(4,2,"ellipse")
    assert pick_hole(b,(12.16,4),.01) is None
    assert pick_hole(b,(12.16,4),.17)==ell
    oval=pick_hole(b,(3,13.9),.01)
    assert (oval.center,oval.major,oval.minor)==((3,12),4,1)
    assert hole_pitch(slot,ell)["pitch"]==8
    assert hole_pitch(ell,oval)["dx"]==8
    assert hole_pitch(ell,oval)["dy"]==8
    setup_canvas(canvas,b,kind="hole_pitch")
    canvas.set_mirrored(True)
    canvas.set_rotation(1)
    click(canvas,5.3,6.25)
    click(canvas,2,3)  # a second click on the same slot cannot yield zero pitch
    assert len(canvas._measure_sel)==1
    click(canvas,11,5.85)
    assert canvas._measure_result["pitch"]==pytest.approx(8)
    canvas.grab()


def test_compound_routing_is_not_split_into_fictitious_slots():
    drill=Layer("compound.drl","钻孔",draws=[Draw(Point(0,0),Point(2,0),Aperture(1,"C",1)),
                Draw(Point(2,0),Point(2,2),Aperture(1,"C",1))])
    assert pick_hole(Board(layers=[drill]),(1,0),.05) is None


def test_excellon_g85_creates_slots_not_extra_circle_hits():
    from clearcam.excellon import parse_excellon_text
    from clearcam.measure import board_holes
    data="""M48
METRIC,LZ
T01C1.0
%
T01
X10.0Y20.0G85X14.0Y20.0
G00X20.0Y20.0
G85Y24.0
X30.0Y30.0
M30
"""
    l=parse_excellon_text(data,"fixture.drl")
    holes=list(board_holes(Board(layers=[l])))
    assert len(l.flashes)==1 and len(l.draws)==2
    assert {(h.center,h.major,h.minor) for h in holes}=={((30,30),1.,1.),((12,20),5.,1.),((20,22),5.,1.)}
