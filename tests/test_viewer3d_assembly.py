import json,zipfile,io
from hashlib import sha256
from pathlib import Path
from copy import deepcopy
import pytest
from clearcam.viewer3d_assembly import load_package,bind_reference,safe_models
from clearcam.panelize import write_gerber
from clearcam.model import Point,Flash,Aperture
from clearcam.project import load_directory
from test_panel_contour import notch

def package(tmp_path):
    folder=tmp_path/'raw';folder.mkdir()
    b=notch()
    # Three distinct Gerber layers actually parsed by WaveCAM, no invented active board.
    for name,layer,fn in zip(['profile.gm1','top.gtl','bottom.gbl'],b.layers,
                             ['Profile,NP','Copper,L1,Top','Copper,L2,Bot']):
        write_gerber(layer,folder/name,fn)
    b=load_directory(folder)
    z=io.BytesIO()
    with zipfile.ZipFile(z,'w') as out:
        for p in folder.iterdir():out.write(p,p.name)
    inputs=dict(gerber=z.getvalue(),bom=b'ref,footprint\nR1,R_0402\n',cpl=b'ref,xy\nR1,5 5\n')
    h='a'*64
    scene=dict(schema='pcba-sop-interactive-review/1',production_approved=False,
               board=dict(bounds=[0,0,36,30],thickness=1.6),models=[],
               smt_models=[dict(ref='R1',side='top',xy=[5,5],angle=90,asset='R',source_sha256=h,production_approved=False)],
               smt_assets={'R':dict(name='R',source_sha256=h,vertices=[[0,0,0],[1,0,0],[0,1,0]],faces=[['rgb_123456',[0,1,2]]])})
    data=dict(schema='pcba-sop/reference-scene-package/1',sources={k:dict(bytes=len(v),sha256=sha256(v).hexdigest()) for k,v in inputs.items()},scene=scene)
    scene['draft']=dict(sources=deepcopy(data['sources']),production_approved=False)
    def write(data=data,inputs=inputs):
        f=tmp_path/'package.wcsop'
        with zipfile.ZipFile(f,'w') as out:
            out.writestr('scene.json',json.dumps(data))
            for k,v in inputs.items():out.writestr('inputs/'+k,v)
        return f
    return b,data,inputs,write

def test_local_assembly_reference_source_bound_and_read_only(tmp_path):
    b,data,inputs,write=package(tmp_path)
    p=write();model=load_package(p,b,1.6)
    assert model['reference_count']==1 and model['smt_models'][0]['ref']=='R1'
    payload=dict(board=dict(bounds=[0,0,36,30],thickness=1.6),views={'top':'sentinel'},models=[])
    loaded=bind_reference(payload,b,p)
    assert loaded['board'] is payload['board'] and loaded['views'] is payload['views']
    assert payload['models']==[] and loaded['reference_count']==1

@pytest.mark.parametrize('mode',['wrong_bom','wrong_active_layer','thickness','mesh','ref','source_hash','duplicate','approved','scene_bounds','draft_sources'])
def test_assembly_reference_rejects_conflicts(tmp_path,mode):
    b,data,inputs,write=package(tmp_path);t=1.6
    if mode=='wrong_bom':inputs['bom']+=b'X'
    if mode=='wrong_active_layer':b.layers[1].flashes.append(Flash(Point(10,10),Aperture(99,'C',.1)))
    if mode=='thickness':t=1.2
    if mode=='mesh':data['scene']['smt_assets']['R']['faces'][0][1]=[0,1,99]
    if mode=='ref':data['scene']['smt_models'][0]['ref']='<script>'
    if mode=='source_hash':data['scene']['smt_models'][0]['source_sha256']='b'*64
    if mode=='duplicate':data['scene']['smt_models'].append(data['scene']['smt_models'][0])
    if mode=='approved':data['scene']['production_approved']=True
    if mode=='scene_bounds':data['scene']['board']['bounds']=[0,0,35,30]
    if mode=='draft_sources':data['scene']['draft']['sources']['bom']['sha256']='c'*64
    p=write()
    with pytest.raises(ValueError):bind_reference({'board':{'thickness':t,'bounds':[0,0,36,30]}},b,p)
