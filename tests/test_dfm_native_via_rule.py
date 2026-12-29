from clearcam.model import Layer,Board,Flash,Draw,Point,Aperture
from clearcam.dfm_company import review,Facts
from clearcam.dfm_drill_report import native_via_inventory
from clearcam.dfm_focus import Snapshot
from clearcam.dfm_applicability import multilayer_proof

def catalog():
 return {"schema":1,"source":"fixture","thresholds":{"silk":.075,"dip_low":2.5,"dip_high":3.0,"thin_vcut":1.0,
        "hole_by_thickness":{"1.6":.3},"al_width_by_copper":{"1.0":.15}},
        "rules":[dict(id="via",page=1,title="via",scope="fixture",evidence="fixture",check="via_min")]}

def board(diameter=.4,unknown=False):
 a=Aperture(1,"C",diameter);c=Aperture(2,"C",.2)
 l=Layer("drill","钻孔",flashes=[Flash(Point(0,0),a),Flash(Point(3,0),c)],
        file_function=("mixedplating","1","2"),drill_span=(1,2),drill_depth="through",
        native_drill_dialect="kicad_mixed",native_drill_plating={1:True,2:True},
        native_drill_function={1:"via",2:"component"} if not unknown else {1:"via"})
 pad=Flash(Point(0,0),Aperture(10,"C",1.2))
 return Board(layers=[Layer("top","顶层线路",flashes=[pad],copper_level=1,file_function=("copper","l1","top")),
                      Layer("bottom","底层线路",flashes=[pad],copper_level=2,file_function=("copper","l2","bot")),l])

def val(b,f=Facts()):
 return review(b,catalog(),f)[0][1]

def test_named_via_not_component_diameter_default_pending():
 b=board()
 a=native_via_inventory(b)
 assert len(a["vias"])==1 and a["complete"] and a["component"]==1
 r=val(b)
 assert r.status=="已实测·待补证据" and r.measured=="0.40000 mm"

def test_confirmed_scope_only_may_pass():
 b=board()
 assert val(b,Facts(thickness_mm="1.6",drill_role_confirmed=True)).status=="规则判定符合"
 assert val(b,Facts(thickness_mm="1.6")).status=="已实测·待补证据"

def test_unknown_roles_prevent_pass():
 b=board(unknown=True)
 assert not native_via_inventory(b)["complete"]
 assert val(b,Facts(thickness_mm="1.6",drill_role_confirmed=True)).status=="已实测·待补证据"

def test_close_nominal_mismatch_visible_not_rounded_as_pass():
 r=val(board(.29972),Facts(thickness_mm="1.6",drill_role_confirmed=True))
 assert r.status=="风险候选" and r.measured=="0.29972 mm"

def test_native_missing_roles_not_fallback_to_dedicated_layer():
 b=board();b.layers[-1].native_drill_function={}
 assert val(b,Facts(thickness_mm="1.6",drill_role_confirmed=True)).status=="待补证据"

def test_explicit_real_two_face_copper_proves_design_scope_without_drill():
 b=board();b.layers.pop()
 result=multilayer_proof(Snapshot(b))
 assert result and result.status=="条件不适用"
 b.layers[1].file_function=()
 assert multilayer_proof(Snapshot(b)) is None

def test_empty_bottom_copper_cannot_prove():
 b=board();b.layers[1].flashes=[]
 assert multilayer_proof(Snapshot(b)) is None
