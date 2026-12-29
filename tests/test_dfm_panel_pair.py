from pathlib import Path
from clearcam.model import Board,Layer,Flash,Point,Aperture
from clearcam.dfm_panel_pair import audit_panel_pair,panel_rule
from clearcam.dfm_company import Facts,Result
from clearcam.dfm_full import enrich_review

def boards(dups=True):
    top=[(0,0,Aperture(10,"C",1)),(2,1,Aperture(11,"R",1,2)),(1,3,Aperture(12,"O",2,1))]
    bot=[(1,1,Aperture(13,"C",.4)),(2,3,Aperture(14,"R",.6,1.2))]
    def make(panel):
        layers=[];masters={}
        for side,items,kind in (("top",top,"顶层线路"),("bottom",bot,"底层线路")):
            fs=[Flash(Point(x+dx,y),ap) for dx in ([0,10] if panel else [0]) for x,y,ap in items]
            if panel and dups:fs=fs+fs
            layer=Layer(side,kind,flashes=list(fs));layers.append(layer)
            master=Layer(side+" master","其他",flashes=list(fs),
                         source=Path("sample"+("_P00" if panel else "")+(".gpt" if side=="top" else ".gpb")))
            masters[side]=master
        return Board(layers=layers,reported_pad_masters=masters)
    return make(False),make(True)

def test_complete_two_unit_pair_with_idempotent_duplicates():
    s,p=boards();a=audit_panel_pair(s,p,confirmed=True)
    assert a['enabled'] and a['name_pair'] and len(a['transforms'])==2
    assert a['grid']['columns']==2 and a['grid']['rows']==1
    assert a['coverage']['top']['matched']==6 and a['coverage']['top']['duplicate_master']==6
    assert a['coverage']['bottom']['matched']==4 and a['coverage']['bottom']['duplicate_copper']==4
    assert panel_rule(a,"4.1.4b").status=="已实测·待补证据"

def test_unconfirmed_pair_only_diagnostic():
    s,p=boards();a=audit_panel_pair(s,p,confirmed=False)
    assert not a['enabled'] and panel_rule(a,'4.1.4b') is None

def test_reject_same_center_different_copper_shapes():
    s,p=boards();p.layers[0].flashes.append(Flash(Point(0,0),Aperture(99,"C",2)))
    assert not audit_panel_pair(s,p,confirmed=True)['enabled']

def test_reject_same_center_different_master_shapes():
    s,p=boards();p.reported_pad_masters['top'].flashes.append(Flash(Point(0,0),Aperture(99,"C",2)))
    assert not audit_panel_pair(s,p,confirmed=True)['enabled']

def test_partial_missing_pad_does_not_confirm():
    s,p=boards(False);p.layers[0].flashes.pop()
    assert not audit_panel_pair(s,p,confirmed=True)['enabled']

def test_actual_profile_conflict_not_marked_not_applicable():
    s,p=boards();a=audit_panel_pair(s,p,confirmed=True)
    row=(dict(id="4.1.4b",title="核对拼板外形、尺寸和单元间隙",scope="拼板；推荐值不作硬性判废",check="",evidence="生产拼板"),Result("待补证据","test"))
    assert enrich_review(s,[row],Facts(split="不拼板"),native_panel_pair=a)[0][1].status=="已实测·待补证据"


def test_profile_arc_extent_not_full_circle_renderer_bound():
    from clearcam.model import Draw
    from clearcam.dfm_panel_pair import _profile_centerline_extent
    # Quarter-circle from (1,0) to (0,1), counterclockwise, center zero.
    d=Draw(Point(1,0),Point(0,1),Aperture(30,"C",.1),arc=True,center=Point(0,0),clockwise=False)
    layer=Layer("profile","板框",draws=[d])
    assert _profile_centerline_extent(layer)==[1.,1.]
