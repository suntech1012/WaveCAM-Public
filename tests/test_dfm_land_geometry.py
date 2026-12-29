from dataclasses import replace
from math import sqrt

import pytest

from clearcam.dfm_company import Facts, Result
from clearcam.dfm_focus import Snapshot
from clearcam.dfm_land_holes import inspect as land_holes, supplement
from clearcam.dfm_mask_expansion import inspect as masks, result as mask_result
from clearcam.dfm_pad_geometry import expansion
from clearcam.model import Aperture, Board, Flash, Layer, Point

LIMITS = dict(mask_open_min=.075, mask_open_max=.1, dip_ring_add1=.6, dip_ring_add2=1.,
              dip_ring_add3=1.4, dip_ring_break1=1., dip_ring_break2=1.5)
DIP = dict(dip_low=2.5, dip_high=3.)
PENDING = Result("已实测·待补证据", "原始检查", (2., 1.), "原始值", "原限值")


def flash(shape, w, h=None, *, x=0, y=0, angle=0, role=""):
    return Flash(Point(x, y), Aperture(10, shape, w, h, rotation=angle, pad_function=role))


def board(delta=.08, role="SMDPAD", hole_role="component", offset=0.):
    pad = replace(flash("R", 1, 1, role=role), component_ref="R1", pin_number="1")
    component = flash("C", 1.6, x=4, role="COMPONENTPAD")
    return Board(layers=[
        Layer("f", "顶层线路", file_polarity="positive", copper_level=1,
              file_function=("copper", "l1", "top"), flashes=[pad, component]),
        Layer("m", "顶层阻焊", file_polarity="negative", file_function=("soldermask", "top"),
              flashes=[flash("R", 1+2*delta, 1+2*delta), flash("C", 1.76, x=4)]),
        Layer("b", "底层线路", file_polarity="positive", copper_level=2,
              file_function=("copper", "l2", "bot"), flashes=[component]),
        Layer("d", "钻孔", drill_depth="through", drill_span=(1, 2), drill_plated=True,
              file_function=("plated", "1", "2", "pth"), flashes=[flash("C", 1., x=4+offset)],
              native_drill_dialect="kicad_single", native_drill_plating={10: True},
              native_drill_function={10: hole_role}),
        Layer("p", "顶层钢网", file_function=("paste", "top"), file_polarity="positive",
              flashes=[flash("R", .8, .8)])],
        reported_job={"revision": "A", "size_state": "一致"})


@pytest.mark.parametrize("angle", [0, 11, 23.7, 90])
def test_continuous_offsets_distinguish_diagonal_from_edge_expansion(angle):
    p = flash("R", 2, 1, angle=angle)
    m = flash("R", 2.16, 1.16, angle=angle)
    assert expansion(p, m) == pytest.approx((.08, .08*sqrt(2), .08))
    assert not masks(Snapshot(board()), LIMITS)["rows"][0]["above"]


def test_offset_circle_and_capsule_signed_minimum():
    assert expansion(flash("C", 1), flash("C", 1.2, x=.12, y=.16)) == pytest.approx((-.1, .3, .3))
    assert expansion(flash("O", 2, 1), flash("O", 2.18, 1.18)) == pytest.approx((.09, .09, .09))
    assert expansion(flash("C", 1), flash("O", 1.4, 1.2, x=.01))[0] == pytest.approx(.1)


def test_nonconvex_polygon_not_replaced_with_hull():
    outline = ((0., 0.), (1., 0.), (.25, .25), (0., 1.), (0., 0.))
    macro = Flash(Point(0, 0), Aperture(1, "MACRO", 1, macro_geometry=(("P", outline, 0.),)))
    with pytest.raises(ValueError):
        expansion(macro, flash("C", 3))
    assert expansion(macro, macro) == (0., 0., 0.)


@pytest.mark.parametrize("delta,expected", [(.074, "风险候选"), (.075, "已实测·待补证据"),
                                            (.1, "已实测·待补证据"), (.1016, "风险候选")])
def test_both_bounds_and_missing_ordinary_scope_keep_rule_open(delta, expected):
    r = mask_result(Snapshot(board(delta)), LIMITS, {}, "test", PENDING)
    assert r.status == expected and "2/3" in r.measured and "bottom 0/1" in r.note


def test_hard_negative_requires_exact_identity_revision_and_ordinary_declaration():
    p = dict(side="top", ref="R1", pin="1", xy=[0, 0], ordinary=True)
    ev = dict(board_revision="A", smd_pads=[p])
    snap = Snapshot(board(.1016))
    r = mask_result(snap, LIMITS, ev, "test", PENDING)
    assert r.status == "规则判定不符合" and r.xy == (0, 0)
    for alt in (dict(board_revision="B"), dict(conflict=True), dict(smd_pads=[p, p]),
                dict(smd_pads=[dict(p, exception=True)]), dict(smd_pads=[dict(p, ref="R2")])):
        assert mask_result(snap, LIMITS, dict(ev, **alt), "test", PENDING).status == "风险候选"
    r = mask_result(Snapshot(board(.1016, role="BGAPAD")), LIMITS, ev, "test", PENDING)
    assert r.status == "风险候选"


def test_touching_or_shared_opening_and_unclassified_flash_block_single_pad_claim():
    b = board(.11)
    b.layers[1].flashes.append(flash("C", .2, x=.71))
    assert masks(Snapshot(b), LIMITS)["faces"]["top"]["measured"] == 1
    b = board(.11)
    b.layers[0].flashes.append(flash("C", .1, x=.57, role="VIAPAD"))
    a = masks(Snapshot(b), LIMITS)
    assert a["faces"]["top"]["measured"] == 1 and not a["rows"][0]["above"]
    assert len(a["excluded"]) == 2 and a["excluded"][0]["xy"] == (0, 0)
    assert a["excluded"][0]["reason"] == "shared_or_ambiguous"
    b.layers[1].file_polarity = ""
    assert not masks(Snapshot(b), LIMITS)["rows"]


def test_drill_pair_uses_full_lands_same_face_and_actual_offset():
    snap = Snapshot(board(offset=.0004))
    a = land_holes(snap, LIMITS)
    assert a["land_hole_pairs"] == 3 and len(a["pairs"]) == 1
    assert a["pairs"][0]["gap_mm"] == pytest.approx(2.7)
    assert a["rows"][1]["min_ring_mm"] == pytest.approx(.2996)
    assert a["rows"][1]["conditional_round_min_mm"] == 1.6
    r = supplement(snap, {"id": "4.6.2b"}, PENDING, LIMITS, Facts(), DIP, {})
    assert "2.700000" in r.measured and r.status == PENDING.status and "原始值" in r.measured
    assert supplement(snap, {"id": "4.6.2b"}, PENDING, LIMITS, Facts(wave_side="底层"), DIP, {}) == PENDING


def test_via_excluded_from_component_pairs_and_ring_table():
    a = land_holes(Snapshot(board(hole_role="via")), LIMITS)
    assert not a["pairs"] and not any("pad_mm" in r for r in a["rows"])
    assert a["faces"]["top"]["possible_via_contacts"] == 1


def test_via_conflict_or_ambiguous_plating_cannot_be_dip():
    b = board()
    b.layers[3].native_drill_plating[10] = False
    r = supplement(Snapshot(b), {"id": "4.6.2e"}, PENDING, LIMITS, Facts(), DIP, {})
    assert r == PENDING


def test_master_contacts_cannot_assume_via_or_dip():
    b = board()
    d = b.layers[3]
    d.native_drill_dialect = ""
    d.file_function = ()
    d.native_drill_function = {}
    d.native_drill_plating = {}
    d.reported_drill_through = True
    d.reported_drill_plating = {10: True}
    r = supplement(Snapshot(b), {"id": "T21.06"}, PENDING, LIMITS, Facts(), DIP, {})
    assert "1 孔 / 2 焊盘层面" in r.measured and r.status == PENDING.status
    failed = Result("规则判定不符合", "existing")
    assert supplement(Snapshot(b), {"id": "T21.06"}, failed, LIMITS, Facts(), DIP, {}) is failed
