from dataclasses import replace
from collections import Counter
import pytest
from clearcam.model import Layer,Board,Point,Flash,Draw,Aperture
from clearcam.panel_drills import split_native_through_drills
from clearcam.panelize import write_excellon
from clearcam.excellon import parse_excellon
from clearcam.dfm_drill_report import plating

def fixture():
    top=Layer("top.gtl","顶层线路",copper_level=1,file_function=("copper","l1","top"))
    bot=Layer("bot.gbl","底层线路",copper_level=2,file_function=("copper","l2","bot"))
    ap=lambda k:Aperture(k,"C",.8)
    d=Layer("mixed.drl","钻孔",drill_depth="through",drill_span=(1,2),
        file_function=("mixedplating","1","2"),native_drill_dialect="kicad_mixed",
        native_drill_plating={1:True,2:True,3:False},
        native_drill_function={1:"via",2:"component",3:"component"},
        flashes=[Flash(Point(1,1),ap(1)),Flash(Point(2,1),ap(2)),Flash(Point(3,1),ap(3))],
        draws=[Draw(Point(3,2),Point(4,2),ap(3))])
    return Board("unit",[top,bot,d]),d

def sig(layers):
    return Counter((o.center if isinstance(o,Flash) else (o.start,o.end),
                    o.aperture.size_x,plating(l,o),l.native_drill_function.get(o.aperture.code),l.drill_span)
                   for l in layers for o in l.flashes+l.draws)

def test_split_and_reimport_same_diameter_different_roles(tmp_path):
    b,d=fixture()
    out=split_native_through_drills(b,d)
    assert out and len(out)==3
    assert len(d.flashes)==3 and len(d.draws)==1
    restored=[]
    for l in out:
        p=tmp_path/l.name
        write_excellon(l,p)
        restored.append(parse_excellon(p))
    assert sig(restored)==sig([d])
    assert all(l.native_drill_dialect=="wavecam_single" for l in restored)

@pytest.mark.parametrize("change",[
    {"native_drill_plating":{1:True,2:None,3:False}},
    {"native_drill_function":{1:"via",2:"component",3:"via"}},
    {"native_drill_function":{1:"via",3:"component"}},
    {"drill_span":(1,3)},
    {"drill_depth":"blind"},
    {"negative":True},
])
def test_invalid_source_cannot_split(change):
    b,d=fixture()
    assert split_native_through_drills(b,replace(d,**change)) is None

def test_mixed_direct_writer_still_refuses(tmp_path):
    _,d=fixture()
    with pytest.raises(ValueError):
        write_excellon(d,tmp_path/"unqualified.drl")


def test_unverified_empty_file_summary_never_excuses_drill_guard():
    b,d=fixture()
    ok=replace(d,warnings=["已忽略 1 个无图元文件：test-B_Silkscreen.gbr"])
    assert split_native_through_drills(b,ok) is None
    for note in ("已忽略 1 个无图元文件：test-F_Cu.gbr",
                 "已忽略 2 个无图元文件：test-B_Silkscreen.gbr",
                 "已忽略 1 个无图元文件：test-PTH.drl"):
        assert split_native_through_drills(b,replace(d,warnings=[note])) is None
