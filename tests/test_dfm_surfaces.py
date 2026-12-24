"""Synthetic board surfaces, profile-independent contracts and entry point."""
import csv
import json
import random
from dataclasses import replace
from itertools import combinations

import pytest

from clearcam import dfm
from clearcam.copper import Components, build_copper
from clearcam.dfm_ui import export
from clearcam.gerber import GerberParser
from clearcam.model import Aperture, Board, Flash, Layer, Point


def pad(x, y=0, w=1, h=None, polarity="D"):
    return Flash(Point(x,y), Aperture(10,"C" if h is None else "R",w,h),polarity)


def top(*pads):
    return Layer("T","顶层线路",flashes=list(pads),copper_level=1)


def rows(key, *layers, limit=None):
    data = dict(source="synthetic",version="1",rules={
        key:dict(enabled=True,min_mm=limit,clause="test")})
    return dfm.analyze(Board(layers=list(layers)),data)


def mask(*pads):
    return Layer("M","顶层阻焊",flashes=list(pads),file_polarity="negative")


def stack(*pads):
    return [top(*pads), Layer("I","内层线路",copper_level=2,flashes=[pad(.2,w=2)]),
            Layer("B","底层线路",copper_level=3,flashes=[pad(0,w=3)]),
            Layer("D","钻孔",drill_plated=True,drill_span=(1,3),
                  drill_depth="through",flashes=[pad(0)])]


def test_chain_is_one_component_and_layers_do_not_interact():
    a = top(pad(0),pad(1),pad(1.5),pad(3))
    b = Layer("B","底层线路",flashes=[pad(.1),pad(5)])
    first, second = rows("copper_gap",a,b)
    assert first[:4] == ("未配置","同层铜净距",.5,None)
    assert second[2] == pytest.approx(3.9)
    assert "无网表" in first[8]


def test_clear_splits_surface_and_repaint_changes_gap():
    a = top(pad(0,w=8,h=2),pad(0,w=2,h=4,polarity="C"))
    assert rows("copper_gap",a)[0][2] == 2
    a.flashes.append(pad(.2,w=.4,h=.4))
    assert rows("copper_gap",a)[0][2] == pytest.approx(.6)
    a.flashes.append(pad(0,w=3,h=1))
    assert rows("copper_gap",a,limit=.1)[0][2] is None


def test_void_and_repaint_inside():
    a = top(pad(0,w=10,h=10),pad(0,w=6,h=6,polarity="C"),pad(1,w=2,h=2))
    assert rows("copper_gap",a,limit=1.1)[0][:3] == ("问题","同层铜净距",1)


@pytest.mark.parametrize("polarity",["Positive","Negative","Unknown"])
def test_file_polarity_from_real_parser(polarity):
    text = ("%FSLAX36Y36*%%MOMM*%%TF.FileFunction,Soldermask,Top*%"
            f"%TF.FilePolarity,{polarity}*%%ADD10C,1*%D10*X0Y0D03*X2000000Y0D03*M02*")
    m = GerberParser().parse(text,"test.gts")
    row, = rows("mask_bridge",m)
    assert row[2] == (1 if polarity=="Negative" else None)
    assert row[0] == ("未配置" if polarity=="Negative" else "待复核")


def test_overlap_cannot_pass_even_with_other_pair():
    m = mask(pad(0),pad(.5),pad(4))
    row, = rows("mask_bridge",m,limit=.1)
    assert row[0] == "待复核" and row[2] == 2.5
    assert rows("mask_bridge",mask(pad(0),pad(1)),limit=.1)[0][0] == "待复核"


def test_mask_clear_repaint_and_side_isolation():
    m = mask(pad(0,w=5,h=2),pad(0,w=3,h=3,polarity="C"),pad(0,w=1,h=1))
    b = replace(mask(pad(0),pad(4)),kind="底层阻焊", name="MB")
    assert [r[2] for r in rows("mask_bridge",m,b,top(pad(0)))] == [1,3]
    assert all(r[0]=="待复核" for r in rows("mask_bridge",m,replace(m)))


@pytest.mark.parametrize("bad",[pad(0,w=0),pad(0,w=-1),pad(float("nan")),pad(0,polarity="?")])
def test_invalid_feature_never_passes(bad):
    assert rows("copper_gap",top(pad(0),pad(2),bad),limit=.1)[0][0]=="待复核"


def test_curve_clipping_no_threshold_judgment():
    a = top(pad(0,w=4),pad(0,w=1,h=6,polarity="C"))
    r, = rows("copper_gap",a,limit=.99)
    assert r[0]=="待复核" and r[2]==pytest.approx(1)


def test_eccentric_and_union_ring():
    layers = stack(pad(-.5,w=2,h=2),pad(.5,w=2,h=2))
    result = rows("layer_ring",*layers)
    assert [r[2] for r in result] == pytest.approx([.5,.3,1])
    assert all(r[0]=="未配置" and r[3] is None for r in result)


@pytest.mark.parametrize("offset,expected",[(1,.25),(.6,0)])
def test_local_clear_controls_thinnest_ring(offset,expected):
    layers = stack(pad(0,w=4,h=4),pad(offset,w=.5,h=2,polarity="C"))
    r = rows("layer_ring",*layers,limit=.4)[0]
    assert r[2]==pytest.approx(expected)
    assert r[0]==("问题" if expected else "待复核")


def test_blind_span_and_nonplated():
    layers = stack(pad(0,w=2))
    d = layers.pop()
    result = rows("layer_ring",*layers,replace(d,drill_depth="blind",drill_span=(1,2)),
                  replace(d,drill_plated=False))
    assert [r[2] for r in result[:2]] == pytest.approx([.5,.3])
    assert result[-1][2] is None
    assert result[-1][0]=="不适用"


@pytest.mark.parametrize("changes",[dict(drill_plated=None),dict(drill_span=None),
                                    dict(drill_depth="buried"),dict(drill_span=(1,5))])
def test_uncertain_drilling(changes):
    layers = stack(pad(0,w=2))
    layers[-1]=replace(layers[-1],**changes)
    assert rows("layer_ring",*layers,limit=.01)[0][0]=="待复核"


def test_random_index_matches_all_pairs():
    rng = random.Random(103)
    for _ in range(6):
        layer = top(*(pad(i*2,rng.uniform(-5,5),rng.uniform(.1,1.9)) for i in range(80)))
        index = build_copper(layer)
        expected = min(a.core.distance(b.core)-a.radius-b.radius
                       for a,b in combinations(index.features,2))
        assert Components(index).minimum()[0] == pytest.approx(expected)


def test_public_entry_and_export(tmp_path):
    board = Board(layers=stack(pad(0,w=2),pad(4))+[mask(pad(0),pad(2))])
    data = dfm.load_rules()
    result = dfm.analyze(board,data)
    extra = [r for r in result if r[1] in dfm.EXTRA.values()]
    assert len(extra)==7 and sum(r[2] is not None for r in extra)==5 and all(len(r)==len(dfm.HEAD) and r[3] is None for r in extra)
    assert all(r[0]!="范围内未见异常" for r in extra)
    dest = tmp_path/"result.csv"
    export(dest,result)
    with dest.open(encoding="utf-8-sig",newline="") as stream:
        table=list(csv.reader(stream))
    assert table[0]==list(dfm.HEAD) and len(table)==len(result)+1
    data["rules"]["mask_bridge"]=dict(enabled=False,min_mm=None,clause="test")
    path=tmp_path/"rules.json"
    path.write_text(json.dumps(data))
    assert not any(r[1]=="阻焊桥" for r in dfm.analyze(board,dfm.load_rules(path)))


def test_clear_inside_drill_does_not_reduce_annulus():
    layers = stack(pad(0,w=3,h=3),pad(0,w=.2,h=.2,polarity="C"))
    assert rows("layer_ring",*layers)[0][2] == 1
    layers[0].flashes.append(pad(.5,w=.1,h=.1,polarity="C"))
    assert rows("layer_ring",*layers)[0][0] == "待复核"


def test_approximate_merged_rounded_pad_never_passes():
    layers = stack(pad(-.2,w=2),pad(.2,w=2))
    row = rows("layer_ring",*layers,limit=.01)[0]
    assert row[0] == "待复核" and row[2] == pytest.approx(.48,abs=.001)
