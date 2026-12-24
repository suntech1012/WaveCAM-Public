"""Synthetic geometry only; no production sample paths."""
from clearcam.model import Aperture,Board,Draw,Flash,Layer,Point

def outline_layer() -> Layer:
    layer = Layer(name="board.gm1", kind="板框")
    pts = [Point(0, 0), Point(20, 0), Point(20, 10), Point(0, 10), Point(0, 0)]
    for a, b in zip(pts, pts[1:]):
        layer.draws.append(Draw(a, b, Aperture(code=1, shape="C", size_x=0.1)))
    return layer

def sim_board() -> Board:
    copper = Layer(name="top.gtl", kind="顶层线路")
    copper.draws.append(Draw(Point(2, 2), Point(18, 2), Aperture(code=10, shape="C", size_x=0.5)))
    mask = Layer(name="top.gts", kind="顶层阻焊")
    mask.flashes.append(Flash(Point(5, 7), Aperture(code=11, shape="R", size_x=2.0, size_y=2.0)))
    silk = Layer(name="top.gto", kind="顶层丝印")
    silk.flashes.append(Flash(Point(15, 7), Aperture(code=12, shape="R", size_x=1.0, size_y=1.0)))
    drill = Layer(name="top.drl", kind="钻孔")
    drill.flashes.append(Flash(Point(10, 5), Aperture(code=13, shape="C", size_x=1.0)))
    return Board(layers=[outline_layer(), copper, mask, silk, drill])
