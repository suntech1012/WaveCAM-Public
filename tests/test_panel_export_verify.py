from pathlib import Path
from unittest.mock import patch
import pytest

from clearcam import panelize
from clearcam.model import Aperture,Draw,Flash,Layer,Point,Region
from clearcam.panelize import PanelParams,build_panel,export_panel
from clearcam.panel_export_verify import verify_staged_layer
from test_panel_mouse_bite_geometry import board

@pytest.mark.parametrize("defect",["lost_drill","changed_hole","wrong_position","lost_layer","wrong_copper_role","truncated","changed_route","wrong_plating","wrong_span"])
def test_corrupt_staged_file_never_publishes(tmp_path,defect):
    b=board(Layer("source.drl","钻孔",flashes=[Flash(Point(10,10),Aperture(12,"C",.7))],drill_depth="through",drill_span=(1,2),drill_plated=True))
    for l in b.layers:
        if l.kind=="顶层线路":l.copper_level=1
        if l.kind=="底层线路":l.copper_level=2
    result=build_panel(b,PanelParams(cols=2,rows=2,mouse_bite_count=4,manual_bridge_centers=(("X",1,0,(6.,14.)),)))
    original_d=panelize.write_excellon
    original_g=panelize.write_gerber
    def d(layer,path,**kw):
        original_d(layer,path,**kw)
        if layer.name!="panel_drill":return
        p=Path(path);s=p.read_text()
        lines=s.splitlines()
        hit=next(i for i,l in enumerate(lines) if l.startswith("X"))
        if defect=="lost_drill":lines.pop(hit)
        elif defect=="changed_hole":
            index=next(i for i,l in enumerate(lines) if l.startswith("T") and "C0.550000" in l)
            lines[index]=lines[index].replace("C0.550000","C0.600000")
        elif defect=="wrong_position":
            import re
            lines[hit]=re.sub(r"X[0-9.]+","X1.234000",lines[hit],count=1)
        elif defect=="wrong_plating":
            lines=[l.replace("NON_PLATED","PLATED").replace("NonPlated","Plated").replace(",NPTH",",PTH") for l in lines]
        elif defect=="wrong_span":
            lines=[l.replace(",1,2,NPTH",",1,3,NPTH") for l in lines]
        p.write_text("\n".join(lines)+"\n")
    def g(layer,path,function):
        original_g(layer,path,function)
        p=Path(path);s=p.read_text()
        if defect=="lost_layer" and layer.kind=="顶层线路":
            s="G04 Empty*\n%FSLAX46Y46*%\n%MOMM*%\nM02*\n"
        elif defect=="wrong_copper_role" and layer.kind=="底层线路":
            s=s.replace("Copper,L2,Bot","Copper,L1,Top")
        elif defect=="truncated" and layer.name=="panel_route":
            s=s.replace("M02*","")
        elif defect=="changed_route" and layer.name=="panel_route":
            # Cutter diameter changed but every line remains present.
            s=s.replace(",1.6*%",",1.5*%")
        p.write_text(s)
    with patch.object(panelize,"write_excellon",d), patch.object(panelize,"write_gerber",g):
        with pytest.raises(ValueError,match="导出回读校验失败") as err:
            export_panel(result,tmp_path)
        expected_name = ("copper_top" if defect=="lost_layer" else
                         "copper_bot" if defect=="wrong_copper_role" else
                         "panel_route" if defect in {"truncated","changed_route"} else "panel_drill")
        assert expected_name in str(err.value)
    assert not list(tmp_path.iterdir())

def test_verified_export_manifest_and_manual_positions(tmp_path):
    result=build_panel(board(),PanelParams(cols=2,rows=2,mouse_bite_count=4,manual_bridge_centers=(("X",1,0,(6.,14.)),)))
    paths=export_panel(result,tmp_path)
    assert len(paths)==len(result.board.layers)
    assert f"{len(paths)}/{len(paths)}" in (tmp_path/"CAM_REVIEW.md").read_text(encoding="utf-8-sig")

def test_region_and_arc_readback(tmp_path):
    a=Aperture(10,"C",.2)
    l=Layer("geometry.gbr","其他",draws=[Draw(Point(0,0),Point(1,1),a,True,False,Point(0,1))],
            regions=[Region(((Point(2,2),Point(4,2),Point(4,4),Point(2,4)),))])
    f=tmp_path/"geometry.gbr"
    panelize.write_gerber(l,f,"Other,Review")
    assert verify_staged_layer(l,f,function="Other,Review")["regions"]==1
    s=f.read_text();f.write_text(s.replace("G03","G02"))
    with pytest.raises(ValueError,match="圆弧"):verify_staged_layer(l,f,function="Other,Review")

@pytest.mark.parametrize("plated,comment",[(True,"PLATED"),(False,"NON_PLATED")])
def test_type_comment_preserves_plating_without_inventing_layer_span(plated,comment):
    from clearcam.excellon import parse_excellon_text
    text=f"M48\n;TYPE={comment}\nMETRIC,TZ,000.000\nT01C0.7\n%\nT01\nX1.0Y2.0\nM30\n"
    l=parse_excellon_text(text)
    assert l.drill_plated is plated and l.drill_span is None and not l.warnings

def test_conflicting_drill_plating_does_not_pass_readback():
    from clearcam.excellon import parse_excellon_text
    t="M48\n;TYPE=PLATED\n;#@! TF.FileFunction,NonPlated,1,2,NPTH\nMETRIC,TZ,000.000\nT01C0.7\n%\nT01\nX1.0Y2.0\nM30\n"
    l=parse_excellon_text(t)
    assert l.drill_plated is None
    assert any("冲突" in w for w in l.warnings)

def test_publish_copy_failure_removes_only_new_files(tmp_path):
    import shutil
    sentinel=tmp_path/"unrelated.txt"; sentinel.write_text("keep")
    result=build_panel(board(),PanelParams(cols=2,rows=2,mouse_bite_count=4))
    copy=shutil.copyfileobj
    calls=0
    def broken(r,w,*args,**kw):
        nonlocal calls
        calls+=1
        if calls==3:
            w.write(b"partial")
            raise OSError("simulated disk write error")
        return copy(r,w,*args,**kw)
    with patch.object(shutil,"copyfileobj",broken):
        with pytest.raises(OSError,match="simulated"):export_panel(result,tmp_path)
    assert list(tmp_path.iterdir())==[sentinel] and sentinel.read_text()=="keep"

@pytest.mark.parametrize("defect",["role","end"])
def test_mechanical_reference_metadata_protection(tmp_path,monkeypatch,defect):
    from clearcam import panel_mechanical as mech
    from test_panel_contour import PARAMS
    from test_panel_manual_bridges import irregular
    real=mech.write_gerber
    def corrupt(layer,path,function):
        real(layer,path,function)
        text=path.read_text()
        if defect=="role": text=text.replace("Other,MechanicalReferenceOnly","Profile,NP")
        else:text=text.replace("M02*","")
        path.write_text(text)
    monkeypatch.setattr(mech,"write_gerber",corrupt)
    with pytest.raises(ValueError,match="回读"):
        mech.export_mechanical_reference(irregular(),PARAMS,tmp_path)
    assert not list(tmp_path.iterdir())
