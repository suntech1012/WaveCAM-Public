from hashlib import sha256
from pathlib import Path
import pytest
from clearcam import dfm_native_npth as m
from clearcam.dfm_company import Facts,Result
from clearcam.dfm_full import enrich_review
from clearcam.dfm_scope_profile import MARKER
from clearcam.model import Flash,Point,Aperture,Draw
from test_dfm_npth_source import board

@pytest.fixture
def state(tmp_path,monkeypatch):
    b=board();b.name='boardA'
    monkeypatch.setattr(m,'fingerprint',lambda board:board.name)
    f=tmp_path/'board.kicad_pcb';f.write_bytes(b'design')
    inv=dict(board_key='boardA',cad_file=str(f),cad_sha=sha256(b'design').hexdigest(),complete=True,holes=(('H1',(0,0),1),))
    return b,inv,f

def test_all_npth_superset_integrated_into_original_rule(state):
    b,inv,_=state
    ans=m.native_npth_result(b,inv);assert ans.status=='规则判定符合'
    row=(dict(id='4.16.10a',title='核对 NPTH 定位孔是否在钻孔层',scope='有封装定位孔',check='',evidence='CAD定位孔'),Result('待补证据','test'))
    r=enrich_review(b,[row],Facts(),native_smd_inventory={'npth_inventory':inv},catalog_source=MARKER)[0][1]
    assert r.status=='规则判定符合' and r.atomic.proofs and r.measured=='1/1 个'
    # Untrusted custom title or explicit incompatible evidence cannot borrow this proof.
    assert enrich_review(b,[(dict(row[0],title='未知条款'),row[1])],Facts(),native_smd_inventory={'npth_inventory':inv},catalog_source=MARKER)[0][1].status!='规则判定符合'

@pytest.mark.parametrize('variant',['extra','wrong_dia','missing','duplicate','wrong_board','changed_cad','cad_partial','plating','overlap','slot_overlap','unknown_role'])
def test_reject_incomplete_or_conflicting_evidence(state,variant):
    b,inv,f=state;d=b.layers[2]
    if variant=='extra':d.flashes.append(Flash(Point(2,0),Aperture(11,'C',1)))
    if variant=='wrong_dia':inv['holes']=(('H1',(0,0),2),)
    if variant=='missing':d.flashes.clear()
    if variant=='duplicate':d.flashes.append(d.flashes[0])
    if variant=='wrong_board':b.name='boardB'
    if variant=='changed_cad':f.write_bytes(b'other')
    if variant=='cad_partial':inv['complete']=False
    if variant=='plating':d.native_drill_plating[11]=True
    if variant=='overlap':d.flashes.append(Flash(Point(.4,0),Aperture(12,'C',1)))
    if variant=='slot_overlap':d.draws=[Draw(Point(-.5,0),Point(.5,0),Aperture(12,'C',1))]
    if variant=='unknown_role':d.native_drill_plating[12]=None
    assert m.native_npth_result(b,inv).status not in ('规则判定符合','条件不适用')

def test_empty_np_only_positive_scope(state):
    b,inv,_=state;b.layers[2].flashes.clear();inv['holes']=()
    assert m.native_npth_result(b,inv).status=='条件不适用'
    inv['complete']=False;assert m.native_npth_result(b,inv).status=='待补证据'
