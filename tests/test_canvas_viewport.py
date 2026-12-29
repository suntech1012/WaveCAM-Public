"""Regression: fitting before a real widget layout must not shrink/shift Gerber."""
import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from clearcam.canvas import GerberCanvas
from clearcam.main_window import create_window
from test_simulate import sim_board


def center(canvas):
    b = canvas.board.bounds
    return canvas.to_screen((b.left+b.right)/2, (b.bottom+b.top)/2)


def assert_fitted(canvas):
    p = center(canvas)
    assert p.x() == pytest.approx(canvas.width()/2, abs=1e-7)
    assert p.y() == pytest.approx(canvas.height()/2, abs=1e-7)
    old = (canvas.scale, QPointF(canvas.offset))
    canvas.fit()
    assert canvas.scale == pytest.approx(old[0], abs=1e-10)
    assert canvas.offset == old[1]


@pytest.mark.parametrize("before_show", [True, False])
def test_main_window_initial_board_and_new_project(before_show):
    app = QApplication.instance() or QApplication([])
    w = create_window(sim_board() if before_show else None)
    try:
        w.resize(1280, 800); w.show(); app.processEvents()
        if not before_show:
            w.set_board(sim_board()); app.processEvents()
        assert_fitted(w.canvas)
        for size in [(960, 700), (1420, 860)]:
            w.resize(*size); app.processEvents(); assert_fitted(w.canvas)
    finally:
        w.close(); app.processEvents()


@pytest.mark.parametrize("rotation", range(4))
@pytest.mark.parametrize("mirrored", [False, True])
def test_resize_preserves_user_view_and_restore_fit(rotation, mirrored):
    app = QApplication.instance() or QApplication([])
    c = GerberCanvas(); c.resize(640,480); c.set_board(sim_board()); c.show(); app.processEvents()
    try:
        c.set_rotation(rotation); c.set_mirrored(mirrored); assert_fitted(c)
        c.center_on(2.0, 3.0, 35.0)
        c.zoom_at(QPointF(115, 125), 1.5)
        old_scale = c.scale; anchor = c.to_board(c._screen_centre())
        c.resize(960,720); app.processEvents()
        actual = c.to_board(c._screen_centre())
        assert c.scale == old_scale
        assert actual.x() == pytest.approx(anchor.x(), abs=1e-7)
        assert actual.y() == pytest.approx(anchor.y(), abs=1e-7)
        c.fit(); c.resize(810,620); app.processEvents(); assert_fitted(c)
    finally:
        c.close(); app.processEvents()
