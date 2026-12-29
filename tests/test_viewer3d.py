"""SOP-derived mesh and real WaveCAM scene contract; no fabricated hole depth."""
import json
from dataclasses import replace
from pathlib import Path
from zipfile import ZipFile

import pytest
from clearcam.model import Layer,Flash,Draw,Aperture,Point
from clearcam.panelplan import PanelParams
from clearcam.panelize import build_panel
from clearcam.viewer3d_geometry import board_geometry,manual_thickness,job_thickness
from clearcam.viewer3d import build_payload,render_html
from clearcam.excellon import parse_excellon
from clearcam.archive import _extract_zip
from test_panel_mouse_bite_geometry import board
from test_panel_manual_bridges import irregular

def explicit_drill():
    return Layer("clear.drl","钻孔",drill_span=(1,2),drill_depth="through",drill_plated=True,
        flashes=[Flash(Point(7,8),Aperture(12,"C",.8))],draws=[Draw(Point(10,10),Point(12,10),Aperture(13,"C",.7))])

def test_actual_sop_mesh_kernel_round_and_slot():
    b=board(explicit_drill());p=board_geometry(b,manual_thickness(b,1.6))
    assert p["through_count"]==2 and p["drill_counts"]=={"round":1,"slot":1}
    assert p["plating_counts"]=={"plated":2}
    assert p["solid_mesh"]["watertight"] and p["solid_mesh"]["boundary_edges"]==0
    assert p["solid_mesh"]["volume_mm3"]==pytest.approx(p["material_area_mm2"]*1.6,abs=1e-6)
    assert p["thickness_declared"] is False and not p["production_approved"]

def test_panel_real_cuts_and_generated_drills():
    # Nonrectangular fixture has proof of retained laminate, including real rail bridges.
    b=irregular();b.layers.append(explicit_drill())
    r=build_panel(b,PanelParams(contour_route=True,mouse_bite_count=4))
    assert r.plan.route_proof and not r.plan.export_block_reason
    g=board_geometry(b,manual_thickness(b,1.6),r)
    assert g["through_count"]==4*2+len(r.plan.bites)+len(r.plan.tooling)
    assert g["plating_counts"]["nonplated"]==len(r.plan.bites)+len(r.plan.tooling)
    assert g["solid_mesh"]["volume_mm3"]==pytest.approx(g["material_area_mm2"]*1.6,abs=1e-6)
    assert g["removed_area_mm2"]>0 and len(g["profile_polygons"][0])>1

@pytest.mark.parametrize("change",["blind","missing","unknown","span","overlap","outside","slot_arc","negative"])
def test_no_fabricated_hole_depth_or_shape(change):
    d=explicit_drill();b=board(d)
    if change=="blind":d.drill_depth="blind"
    if change=="missing":b.layers.pop()
    if change=="unknown":d.drill_depth="";d.drill_span=None
    if change=="span":d.drill_span=(1,4)
    if change=="overlap":d.flashes.append(d.flashes[0])
    if change=="outside":d.flashes[0]=Flash(Point(0,0),d.flashes[0].aperture)
    if change=="slot_arc":d.draws[0]=replace(d.draws[0],arc=True,center=Point(11,10))
    if change=="negative":d.negative=True
    with pytest.raises(ValueError):board_geometry(b,manual_thickness(b,1.6))

def test_mixed_span_metadata_from_original_file(tmp_path):
    p=tmp_path/"drill.drl"
    text="""M48
; #@! TF.FileFunction,MixedPlating,1,2
METRIC
; #@! TA.AperFunction,Plated,PTH,ComponentDrill
T1C0.8
; #@! TA.AperFunction,NonPlated,NPTH,ComponentDrill
T2C0.9
%
G90
G05
T1
X7.0Y8.0
T2
X12.0Y15.0
M30
"""
    p.write_text(text);d=parse_excellon(p);b=board(d)
    assert d.drill_span is None # current public parser knowingly leaves mixed role unresolved
    g=board_geometry(b,manual_thickness(b,1.6))
    assert g["plating_counts"]=={"plated":1,"nonplated":1}
    p.write_text(text.replace("X7.0Y8.0","X9.0Y8.0"))
    with pytest.raises(ValueError,match="发生变化"):board_geometry(b,manual_thickness(b,1.6))

def test_job_identity_and_archive(tmp_path):
    d=tmp_path/"src";d.mkdir();b=board(explicit_drill())
    for layer in b.layers[:3]:
        layer.source=d/layer.name
        layer.source.write_text("source")
    j={"Header":{"GenerationSoftware":{"Vendor":"KiCad"}},"GeneralSpecs":{"BoardThickness":1.6,"LayerNumber":2,"Size":{"X":20,"Y":20}},
        "FilesAttributes":[{"Path":l.name,"FileFunction":role} for l,role in zip(b.layers,("Profile","Copper,L1,Top","Copper,L2,Bot"))],
        "MaterialStackup":[{"Type":"Copper","Thickness":.035},{"Type":"Dielectric","Thickness":1.53},{"Type":"Copper","Thickness":.035}]}
    f=d/"source.gbrjob";f.write_text(json.dumps(j))
    t=job_thickness(b);assert t and t.source=="job" and t.value==1.6 and len(t.sha256)==64
    j["FilesAttributes"][1]["Path"]="other.gtl";f.write_text(json.dumps(j));assert job_thickness(b) is None
    z=tmp_path/"a.zip";dest=tmp_path/"unzip";dest.mkdir()
    with ZipFile(z,"w") as zz:
        zz.writestr("source.gbrjob",f.read_text());zz.writestr("bad.gbrjob","a"*1_000_001);zz.writestr("../escape.gbrjob","NO")
    _extract_zip(z,dest)
    assert (dest/"source.gbrjob").is_file() and not (dest/"bad.gbrjob").exists() and not (tmp_path/"escape.gbrjob").exists()

def test_source_texture_board_visibility_and_offline_html():
    from PySide6.QtWidgets import QApplication
    app=QApplication.instance() or QApplication([])
    b=board(explicit_drill());b.layers[1].visible=False
    p=build_payload(b,manual_thickness(b,1.6))
    assert b.layers[1].visible is False
    assert p["views"]["top"]["sha256"]!=p["views"]["bottom"]["sha256"]
    assert p["surface_textures"]["top"]["determinant"]*p["surface_textures"]["bottom"]["determinant"]<0
    assert p["surface_textures"]["top"]["max_roundtrip_error_mm"]<1e-6
    html=render_html(p);assert "connect-src 'none'" in html and "/*__PAYLOAD__*/" not in html
    assert '"steps":[]' in html and '"models":[]' in html and '"production_approved":false' in html
