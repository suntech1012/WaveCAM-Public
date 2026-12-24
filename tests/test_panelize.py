"""Panelization (拼板) regression tests: array geometry, rails, separation,
mouse bites, alternate (倒扣) side-swap, and Gerber/Excellon export roundtrip.

The physical unit is the 20x10 outline centreline, not the 20.2x10.2 ink envelope.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from clearcam.excellon import parse_excellon_text
from clearcam.gerber import parse_gerber
from clearcam.model import Aperture, Board, Draw, Flash, Layer, Point, Region
from clearcam.panelize import PanelParams, _safe_name, build_panel, export_panel, plan_panel, write_gerber

UW, UH = 20.0, 10.0  # outline centreline
PEN = Aperture(10, "C", 0.2)


def _unit_board() -> Board:
    top = Layer("top.gtl", "顶层线路", draws=[Draw(Point(0, 5), Point(20, 5), PEN)])
    bot = Layer("bot.gbl", "底层线路", flashes=[Flash(Point(10, 5), Aperture(11, "C", 1.0))])
    drill = Layer("unit.drl", "钻孔", flashes=[Flash(Point(10, 5), Aperture(12, "C", 0.8))])
    corners = (Point(0, 0), Point(20, 0), Point(20, 10), Point(0, 10))
    outline = Layer("unit.gko", "板框", draws=[Draw(corners[i], corners[(i + 1) % 4], PEN) for i in range(4)])
    return Board("unit", [top, bot, drill, outline])


def test_array_copies_every_layer_per_cell() -> None:
    res = build_panel(_unit_board(), PanelParams(cols=3, rows=2, gap_x=1.0, gap_y=2.0, router_bit_diameter=1.0,
                                                 rail_top=False, rail_bottom=False))
    top = next(l for l in res.board.layers if l.name == "top.gtl")
    assert len(top.draws) == 6  # 3 cols x 2 rows
    xs = sorted({round(d.start.x, 3) for d in top.draws})
    assert xs == pytest.approx([10.0, 10.0 + UW + 1.0, 10.0 + 2 * (UW + 1.0)])  # pitch = unit_w + gap
    ys = sorted({round(d.start.y, 3) for d in top.draws})
    # trace sits at y=5 => 5 above unit.bottom(0); row pitch = unit_h + gap
    assert ys == pytest.approx([15.0, 15.0 + UH + 2.0])


def test_rails_are_laminate_only_and_extend_bounds() -> None:
    board = _unit_board()
    board.layers.append(Layer("top.gts", "顶层阻焊", flashes=[Flash(Point(1, 1), Aperture(13, "C", 0.5))]))
    res = build_panel(board, PanelParams(cols=1, rows=1, rail_top=True, rail_bottom=True, rail_width=5.0))
    l, b, r, t = res.panel_bounds
    assert (round(l, 3), round(b, 3), round(r, 3), round(t, 3)) == (10.0, 5.0, round(10.0 + UW, 3), round(10.0 + UH + 5.0, 3))
    rails = next(l for l in res.board.layers if l.name == "panel_rails")
    assert rails.kind == "其他" and len(rails.regions) == 2
    for layer in res.board.layers:
        if layer.kind in {"顶层线路", "顶层阻焊", "顶层钢网"}:
            assert not layer.regions  # no accidental full-rail copper/opening/paste


@pytest.mark.parametrize("separation,expect_inner", [("vcut", True), ("route", True), ("none", False)])
def test_separation_mode_controls_outline(separation: str, expect_inner: bool) -> None:
    res = build_panel(_unit_board(), PanelParams(cols=2, rows=1, gap_x=2.0, separation=separation, mouse_bite=False,
                                                 rail_top=False, rail_bottom=False))
    outline_name = "panel_reference_envelope" if separation == "none" else "panel_outline"
    outline = next(l for l in res.board.layers if l.name == outline_name)
    assert outline.kind == ("其他" if separation == "none" else "板框")
    assert len(outline.draws) == 4
    slot = next((l for l in res.board.layers if l.name=="panel_"+separation),None)
    assert bool(slot) is expect_inner
    if slot:
        assert len(slot.draws) == (2 if separation == "route" else 1)
        assert all(abs(d.aperture.size_x - (1.6 if separation=="route" else 0.1))<1e-9
                   for d in slot.draws)
    assert res.panel_bounds[2]-res.panel_bounds[0] == (40 if separation=="vcut" else 42)


def test_mouse_bites_and_tooling_holes_are_drilled() -> None:
    res = build_panel(_unit_board(), PanelParams(cols=2, rows=1, gap_x=2.0, separation="route", mouse_bite=True,
                                                 mouse_bite_count=8, mouse_bite_diameter=0.55,
                                                 rail_top=True, rail_bottom=False, tooling_hole_diameter=2.0))
    drill = next(l for l in res.board.layers if l.name == "panel_drill")
    bites = [f for f in drill.flashes if abs(f.aperture.size_x - 0.55) < 1e-9]
    tooling = [f for f in drill.flashes if abs(f.aperture.size_x - 2.0) < 1e-9]
    assert len(bites) == 16  # two rows along the two break edges
    assert len(tooling) == 2
    gap_x = 10.0 + UW + 1.0  # mid-gap between the two columns
    assert all(abs(abs(f.center.x - gap_x)-0.725)<1e-9 for f in bites)
    ys = sorted(f.center.y for f in bites)
    assert abs((ys[-1] - ys[0]) - 7 * 0.85) < 1e-9
    assert abs((ys[-1] + ys[0]) / 2 - (10.0 + UH / 2)) < 1e-9  # centred on the row


def test_alternate_column_swaps_sides_and_rotates() -> None:
    res = build_panel(_unit_board(), PanelParams(cols=2, rows=1, alternate="column", rail_top=False, rail_bottom=False))
    top = next(l for l in res.board.layers if l.name == "top.gtl" and l.kind == "顶层线路")
    rotated = next(l for l in res.board.layers if l.name == "bot.gbl" and l.kind == "底层线路")
    assert len(top.draws) == 1 and len(rotated.draws) == 1
    d = rotated.draws[0]
    # Cell 2 spans [32,52]; rotation MUST NOT apply the 32 mm translation twice.
    assert d.start == Point(52,15)
    assert d.end == Point(32,15)


def test_export_roundtrip_preserves_counts(tmp_path: Path) -> None:
    board = _unit_board()
    board.layers.append(Layer("top.gts", "顶层阻焊", regions=[Region(contours=((Point(0, 0), Point(20, 0), Point(20, 10), Point(0, 10)),))]))
    res = build_panel(board, PanelParams(cols=2, rows=2))
    written = export_panel(res, tmp_path)
    assert len(written) == len(res.board.layers)
    for src,path in zip(res.board.layers,written):
        back = (parse_excellon_text(path.read_text(encoding="ascii"), path.name, path) if path.suffix == ".drl"
                else parse_gerber(path))
        assert not back.warnings
        assert (len(src.draws), len(src.flashes), len(src.regions)) == \
               (len(back.draws), len(back.flashes), len(back.regions)), path.name


def test_gerber_writer_maps_generated_aperture_codes(tmp_path: Path) -> None:
    """Regression: generated apertures (code >= 1000) must be renumbered and the
    SAME mapped code must be emitted for every later use (not the raw 1000+)."""
    layer = Layer("outline", "板框", draws=[
        Draw(Point(0, 0), Point(1, 0), Aperture(1000, "C", 0.1)),
        Draw(Point(1, 0), Point(1, 1), Aperture(1001, "C", 1.6)),
        Draw(Point(1, 1), Point(0, 1), Aperture(1000, "C", 0.1)),
    ])
    path = tmp_path / "o.gbr"
    write_gerber(layer, path)
    text = path.read_text(encoding="ascii")
    selects = {line[1:-1] for line in text.splitlines()
               if line.startswith("D") and line.endswith("*") and "D02" not in line and "D03" not in line and "D01" not in line}
    assert selects <= {"10", "11"}, selects
    assert parse_gerber(path).draws.__len__() == 3


# ---------------------------------------------------------------------------
# plan_panel: the geometry shared by the real build and the live schematic
# ---------------------------------------------------------------------------

def test_plan_panel_matches_build():
    """plan_panel (microseconds, no primitive copy) must agree with build_panel."""
    board = _unit_board()
    params = PanelParams(cols=3, rows=2, rail_left=True, rail_right=True, gap_x=2.0, gap_y=1.6)
    plan = plan_panel(board, params)
    result = build_panel(board, params)
    assert plan.panel == result.panel_bounds
    assert len(plan.cells) == 6
    assert len(plan.rails) == 4                       # top, bottom, left, right
    copper_rails = next(l for l in result.board.layers if l.name == "panel_rails")
    assert len(copper_rails.regions) == len(plan.rails)
    for region, (l, b, r, t) in zip(copper_rails.regions, plan.rails):
        xs = [p.x for p in region.contours[0]]; ys = [p.y for p in region.contours[0]]
        assert (min(xs), min(ys), max(xs), max(ys)) == pytest.approx((l, b, r, t))
    drill = next(l for l in result.board.layers if l.name == "panel_drill")
    assert len(drill.flashes) == len(plan.bites) + len(plan.tooling)
    assert {round(f.center.x, 6) for f in drill.flashes} == {round(p.x, 6) for p in plan.bites + plan.tooling}
    assert sum(k=="route" for _,_,k in plan.cuts)==16  # 2 vertical seams x 2 passes x 3 + 1 horizontal x 4
    assert sum(k=="vcut" for _,_,k in plan.cuts)==4  # flush process edges
    assert len(plan.tabs)==7


def test_plan_panel_follows_separation_and_rails():
    board = _unit_board()
    vcut = plan_panel(board, PanelParams(cols=2, rows=2, separation="vcut"))
    assert {kind for _, _, kind in vcut.cuts} == {"vcut"} and vcut.bites == []
    none = plan_panel(board, PanelParams(cols=2, rows=2, separation="none"))
    assert none.cuts == [] and len(none.rails) == 2  # default rails: top + bottom only
    no_rails = plan_panel(board, PanelParams(cols=1, rows=1, rail_top=False, rail_bottom=False))
    assert no_rails.rails == [] and no_rails.tooling == [] and no_rails.fiducials == []
    alt = plan_panel(board, PanelParams(cols=3, rows=1, alternate="column"))
    assert [rot for _, _, rot in alt.cells] == [False, True, False]
    with pytest.raises(ValueError):
        plan_panel(board, PanelParams(cols=0, rows=1))



def test_requested_rail_and_mark_defaults_round_trip_as_copper_and_mask_not_holes(tmp_path):
    from clearcam.panelize import AP_FIDUCIAL_COPPER, AP_FIDUCIAL_MASK
    from clearcam.project import load_directory
    board = _unit_board()
    p = PanelParams(cols=2, rows=1)
    plan = plan_panel(board, p)
    assert p.rail_width == 8 and len(plan.rails) == 2
    assert all(r[3]-r[1] == 8 for r in plan.rails)
    assert (plan.fiducial_diameter, plan.fiducial_mask_diameter) == (1, 3)
    assert len(plan.fiducials) == 3
    result = build_panel(board, p)
    marks = set(plan.fiducials)
    for code, want in ((AP_FIDUCIAL_COPPER, 1), (AP_FIDUCIAL_MASK, 3)):
        flashes = [f for layer in result.board.layers for f in layer.flashes if f.aperture.code == code]
        assert {f.center for f in flashes} == marks and all(f.aperture.size_x == want for f in flashes)
    export_panel(result, tmp_path)
    restored = load_directory(tmp_path)

    def at_mark(f):
        return any(abs(f.center.x-m.x)<.001 and abs(f.center.y-m.y)<.001 for m in marks)

    for function, want in (("soldermask", 3), ("copper", 1)):
        found = [f for l in restored.layers if l.file_function and l.file_function[0].lower()==function
                 for f in l.flashes if at_mark(f)]
        assert len(found) == 3 and all(f.aperture.size_x == pytest.approx(want) for f in found)
    assert not any(at_mark(f) for l in restored.layers if l.kind == "\u94bb\u5b54" for f in l.flashes)
