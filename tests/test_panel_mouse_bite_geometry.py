"""Mouse-bite bridge integrity: geometry, collision and Excellon readback."""
import pytest
from collections import Counter
from shapely.geometry import Point as SPoint, LineString
from shapely.strtree import STRtree
from clearcam.model import Aperture, Board, Draw, Flash, Layer, Point
from clearcam.panelize import PanelParams, build_panel, export_panel
from clearcam.project import load_directory

PEN=Aperture(10,"C",.1)
def board(drill=None):
    q=[Point(0,0),Point(20,0),Point(20,20),Point(0,20)]
    layers=[Layer("edge.gko","板框",draws=[Draw(a,b,PEN) for a,b in zip(q,q[1:]+q[:1])]),
        Layer("top.gtl","顶层线路",flashes=[Flash(Point(5,5),PEN)]),
        Layer("bottom.gbl","底层线路",flashes=[Flash(Point(10,5),PEN)])]
    if drill is not None:
        layers.append(drill)
    return Board("postal hole fixture",layers)

@pytest.mark.parametrize("geometry", ["hit","slot"])
def test_original_drill_crosses_mandatory_mouse_bite_area(tmp_path, geometry):
    # First postage hole lies along the right source edge at y=8.725.
    source=Layer("source.drl","钻孔",drill_plated=True)
    a=Aperture(12,"C",.7)
    if geometry=="hit":
        source.flashes.append(Flash(Point(20,8.725),a))
    else:
        source.draws.append(Draw(Point(19.8,8.725),Point(20.2,8.725),a))
    p=PanelParams(cols=2,rows=1,mouse_bite_count=4)
    r=build_panel(board(source),p)
    assert "邮票孔" in r.plan.export_block_reason
    assert "原始钻孔" in r.plan.export_block_reason
    with pytest.raises(ValueError,match="邮票孔"):
        export_panel(r,tmp_path)
    assert not list(tmp_path.iterdir())

@pytest.mark.parametrize("cols,rows,gap,bit,diam,count,spacing,groups",[
 (2,2,2,1.6,.55,4,.85,1),
 (3,2,2,1.6,.55,6,.85,1),
 (4,1,2.4,1.6,.55,8,.85,1),
 (2,2,.9,.8,.40,6,.65,1),
 (2,2,2,1.6,.55,4,.85,2),
 (2,2,3.0,2.0,.7,4,1.0,1),
])
def test_mouse_bite_clearance_counts_and_excellon_roundtrip(tmp_path,cols,rows,gap,bit,diam,count,spacing,groups):
    source=Layer("source.drl","钻孔",drill_plated=True,flashes=[Flash(Point(15,8.725),Aperture(12,"C",.7))])
    p=PanelParams(cols=cols,rows=rows,gap_x=gap,gap_y=gap,router_bit_diameter=bit,
        mouse_bite_diameter=diam,mouse_bite_count=count,mouse_bite_spacing=spacing,groups=groups)
    r=build_panel(board(source),p); plan=r.plan
    assert not plan.export_block_reason
    pairs=2 if gap>=2*diam+.1 else 1
    bridges=((cols-1)*rows+(rows-1)*cols)*groups
    assert len(plan.tabs)==bridges
    assert len(plan.bites)==bridges*pairs*count
    assert len(set(plan.bites))==len(plan.bites)
    routes=[LineString([(a.x,a.y),(z.x,z.y)]) for a,z,k in plan.cuts if k=='route']
    tr=STRtree(routes)
    points=[SPoint(p.x,p.y) for p in plan.bites]
    nearest=STRtree(points)
    for i,pt in enumerate(points):
        assert pt.distance(routes[tr.nearest(pt)])-bit/2-diam/2>=.1-1e-7
        assert all(pt.distance(points[j])>=diam-1e-7
            for j in nearest.query(pt,predicate="dwithin",distance=diam+1e-7) if j!=i)
    export_panel(r,tmp_path)
    restored=load_directory(tmp_path)
    out=next(l for l in restored.layers if l.name=="panel_drill.drl")
    assert out.drill_plated is False
    expected=Counter((round(p.x,6), round(p.y,6)) for p in plan.bites)
    actual=Counter((round(f.center.x,6),round(f.center.y,6)) for f in out.flashes if abs(f.aperture.size_x-diam)<1e-6)
    assert actual==expected

@pytest.mark.parametrize("separation,expected",[("vcut",0),("none",0),("x_vcut",16),("y_vcut",16)])
def test_mouse_bites_in_routed_direction_only(separation,expected):
    p=PanelParams(cols=2,rows=2,separation=separation,mouse_bite_count=4)
    r=build_panel(board(),p)
    assert not r.plan.export_block_reason
    assert len(r.plan.bites)==expected
