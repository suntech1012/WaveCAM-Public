"""Rigid assembly instances reuse the same source-validated SOP assets."""
from copy import deepcopy
from math import cos,sin,radians
import pytest
from clearcam.viewer3d_assembly import bind_panel_reference, bind_reference
import clearcam.viewer3d_assembly as bridge
from clearcam.panelize import build_panel
from clearcam.panelplan import PanelParams,cell_transform
from clearcam.model import Point,Flash,Aperture
from test_viewer3d_assembly import package


def fixture(tmp_path,mode="none"):
    source,data,inputs,write=package(tmp_path)
    scene=data["scene"]
    h="a"*64
    scene["models"]=[dict(ref="J1",side="top",source_sha256=h,production_approved=False,
                          triangles=[["rgb_807060",[[8,7,-2],[9,7,2],[8,8,3]]]])]
    scene["smt_models"][0]["angle"]=31
    scene["smt_models"].append(dict(scene["smt_models"][0],ref="R2",side="bottom",xy=[10,7],angle=127))
    path=write()
    result=build_panel(source,PanelParams(cols=2,rows=2,contour_route=True,alternate=mode,
                        mouse_bite_count=4))
    assert not result.plan.export_block_reason,result.plan.export_block_reason
    payload=dict(board=dict(bounds=result.plan.panel,thickness=1.6),views={"top":"unchanged"},
                 models=[],smt_models=[],smt_assets={},production_approved=False)
    return source,data,inputs,write,path,result,payload


def _smt_world(model,local,thickness):
    x,y,z=local
    sign=1 if model["side"]=="top" else -1
    q=y*sign;a=radians(model["angle"]);c,s=cos(a),sin(a)
    return [model["xy"][0]+x*c-q*s,model["xy"][1]+x*s+q*c,(thickness/2+z)*sign]


@pytest.mark.parametrize("mode",["none","turn_x","turn_y","flip_x","flip_y"])
def test_every_instance_and_shared_asset_follow_cam_plan(tmp_path,mode):
    source,data,inputs,write,path,result,payload=fixture(tmp_path,mode)
    original=deepcopy(data["scene"])
    single=bind_reference(dict(board=dict(bounds=[0,0,36,30],thickness=1.6)),source,path)
    out=bind_panel_reference(payload,source,path,result)
    assert out["board"] is payload["board"] and out["views"] is payload["views"]
    assert out["reference_count"]==12 and out["reference_cells"]==4 and out["reference_per_cell"]==3
    assert out["reference_triangles"]==12 and len(out["smt_assets"])==1
    assert len(out["models"])==4 and len(out["smt_models"])==8
    refs={m["ref"] for m in out["models"]+out["smt_models"]}
    assert refs=={f"{ref}@{n}" for n in range(1,5) for ref in ("J1","R1","R2")}
    for n,(dx,dy,alt) in enumerate(result.plan.cells,1):
        sx,sy,ox,oy=cell_transform(result.plan.unit,dx,dy,alt,mode);sz=sx*sy
        transform=lambda pt:[sx*pt[0]+ox,sy*pt[1]+oy,sz*pt[2]]
        dip=next(m for m in out["models"] if m["ref"]==f"J1@{n}")
        assert dip["triangles"][0][0]=="rgb_807060"
        assert dip["triangles"][0][1]==[transform(v) for v in original["models"][0]["triangles"][0][1]]
        assert dip["side"]==("top" if sz==1 else "bottom")
        for original_smt in single["smt_models"]:
            m=next(m for m in out["smt_models"] if m["ref"]==f"{original_smt['ref']}@{n}")
            assert m["asset"]==original_smt["asset"] and m["source_sha256"]==original_smt["source_sha256"]
            # Validate the entire local asset's orientation through the existing renderer's
            # coordinate convention, not merely the nominal component centre.
            for local in single["smt_assets"]["R"]["vertices"]+[[.7,-1.5,2.1]]:
                expected=transform(_smt_world(original_smt,local,1.6))
                assert _smt_world(m,local,1.6)==pytest.approx(expected,abs=1e-9)
    assert out["smt_assets"]["R"]["faces"]==original["smt_assets"]["R"]["faces"]
    assert payload["models"]==[] and payload["smt_models"]==[]
    assert data["scene"]==original


@pytest.mark.parametrize("change",["wrong_gerber","wrong_bom","thickness","stale_cells",
                                   "manual_range","payload_bounds","legacy_turn","array_only","bad_stack"])
def test_mismatch_or_unsafe_panel_cannot_appear_as_valid_assembly(tmp_path,change):
    source,data,inputs,write,path,result,payload=fixture(tmp_path,"flip_x" if change=="bad_stack" else "turn_x")
    if change=="wrong_gerber":next(l for l in source.layers if l.kind=="顶层线路").flashes.append(Flash(Point(10,10),Aperture(99,"C",.1)))
    if change=="wrong_bom":inputs["bom"]+=b"different";path=write()
    if change=="thickness":payload["board"]["thickness"]=2.0
    if change=="stale_cells":dx,dy,alt=result.plan.cells[0];result.plan.cells[0]=(dx+.31,dy,alt)
    if change=="manual_range":l,b,r,t=result.plan.unit;result.plan.unit=(l,b,r+1,t)
    if change=="payload_bounds":l,b,r,t=payload["board"]["bounds"];payload["board"]["bounds"]=(l,b,r+1,t)
    if change=="legacy_turn":result.params.alternate="column";result.plan.alternate="column"
    if change=="array_only":result.plan.array_reference_only=True
    if change=="bad_stack":next(l for l in source.layers if l.kind=="顶层线路").copper_level=None
    with pytest.raises(ValueError):bind_panel_reference(payload,source,path,result)
    assert payload["models"]==[] and payload["smt_models"]==[]


@pytest.mark.parametrize("budget",["models","faces"])
def test_expanded_reference_budget_blocks_whole_panel(tmp_path,monkeypatch,budget):
    source,data,inputs,write,path,result,payload=fixture(tmp_path)
    if budget=="models":monkeypatch.setattr(bridge,"MAX_MODELS",5)
    else:monkeypatch.setattr(bridge,"MAX_TRIANGLES",5)
    with pytest.raises(ValueError,match="整板装配参考超过"):bind_panel_reference(payload,source,path,result)
    assert payload["models"]==[]
