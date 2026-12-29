from pathlib import Path

import pytest

from clearcam.gerber import GerberParser
from clearcam.project import load_files


def make_x3(*, side="Top", comment=False, component=True, ref="R1",
            attrs=("TO.CFtp,RES\\u002C0603", "TO.CVal,10K", "TO.CMnt,SMD", "TO.CRot,-90"),
            after="", draw="X010000Y020000D03*"):
    def at(value):
        return f"G04 #@! {value}*" if comment else f"%{value}*%"
    role=f"Component,L1,{side}" if component else "Copper,L1,Top"
    return "\n".join([
        "%FSLAX24Y24*%", "%MOMM*%", at("TF.FileFunction,"+role),
        at("TA.AperFunction,ComponentMain"), "%ADD10C,0.2*%", at("TD"),
        at("TA.AperFunction,ComponentPin"), "%ADD11C,0.1*%", at("TD"),
        "D10*",at("TO.C,"+ref),*(at(x) for x in attrs),draw,
        "D11*",at("TO.P,"+ref+",1"),"X011000Y020000D03*",at("TD"),
        after,"M02*",
    ])


@pytest.mark.parametrize("comment",[False,True])
def test_x3_component_attributes_and_position(comment):
    layer=GerberParser().parse(make_x3(comment=comment))
    assert len(layer.x3_components)==1
    c=layer.x3_components[0]
    assert (c.refdes,c.x,c.y,c.side)==("R1",1.,2.,"top")
    assert c.rotation_known and c.rotation==270.
    assert c.mount_type=="SMD" and c.footprint=="RES,0603" and c.comment=="10K"
    assert c.body is None
    assert len(layer.flashes)==2


def test_declared_bottom_missing_rotation_is_not_a_measurement():
    c=GerberParser().parse(make_x3(side="Bot",attrs=())).x3_components[0]
    assert c.side=="bottom" and not c.rotation_known
    assert not c.mount_type and not c.footprint and c.body is None


def test_dont_inherit_attributes_after_td():
    s=make_x3(after="D10*%TO.C,R2*%X030000Y040000D03*%TD*%")
    a,b=GerberParser().parse(s).x3_components
    assert a.mount_type=="SMD" and a.rotation_known
    assert b.refdes=="R2" and not b.rotation_known and not b.footprint


@pytest.mark.parametrize("draw",["X010000Y020000D01*","X010000Y020000D02*"])
def test_non_flash_is_not_a_component(draw):
    assert not GerberParser().parse(make_x3(draw=draw)).x3_components


def test_non_x3_layer_cannot_populate_component_records():
    assert not GerberParser().parse(make_x3(component=False)).x3_components


def test_project_associates_real_x3_components_and_protects_export(tmp_path):
    p=tmp_path/"x3.gbr";p.write_text(make_x3(),encoding="utf8")
    b=load_files([p])
    assert len(b.components)==1 and b.components[0].refdes=="R1"
    assert b.centroid_source.startswith("Gerber X3")
    assert b.production_export_reason and not b.preview_only_reason and b.components[0].body is None


def test_project_rejects_duplicate_identity_across_sides(tmp_path):
    top=tmp_path/"top.gbr"; bot=tmp_path/"bot.gbr"
    top.write_text(make_x3(),encoding="utf8")
    bot.write_text(make_x3(side="Bot"),encoding="utf8")
    b=load_files([top,bot])
    assert not b.components and any("重复位号" in w for l in b.layers for w in l.warnings)


def test_project_rejects_multiple_same_side_layers(tmp_path):
    a=tmp_path/"a.gbr";b=tmp_path/"b.gbr"
    a.write_text(make_x3(ref="R1"),encoding="utf8")
    b.write_text(make_x3(ref="R2"),encoding="utf8")
    assert not load_files([a,b]).components


def test_x3_rejects_ambiguous_coordinate_transform(tmp_path):
    p=tmp_path/"p.gbr"
    p.write_text(make_x3().replace("%MOMM*%","%MOMM*%%OFA1B1*%"),encoding="utf8")
    assert not load_files([p]).components


def test_not_a_component_from_clear_polarity():
    s=make_x3().replace("D10*\n","D10*\n%LPC*%\n",1)
    assert not GerberParser().parse(s).x3_components


def test_invalid_nonfinite_rotation_stays_unknown():
    c=GerberParser().parse(make_x3(attrs=("TO.CRot,nan",))).x3_components[0]
    assert not c.rotation_known and c.body is None
