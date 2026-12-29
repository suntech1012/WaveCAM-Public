from clearcam.model import Board,Layer,Flash,Point,Aperture
from clearcam.dfm_mask_bridge import rows,inspect,REFERENCE_MM
from clearcam.dfm import analyze,load_rules
def board(gap=.15, merge=False):
    layers=[]
    for side,kind in (("top","顶层阻焊"),("bottom","底层阻焊")):
        a=Aperture(1,"R",1,1)
        flashes=[Flash(Point(0,0),a),Flash(Point(1+gap,0),a)]
        if merge:flashes.append(Flash(Point(.1,0),a))
        layers.append(Layer(side,kind,file_function=("soldermask",side),file_polarity="negative",flashes=flashes))
    return Board(layers=layers)
def approved(x=.1):return dict(min_mm=x,source="synthetic accepted design criterion",confirmed=True)
def test_reference_only_stays_pending():
    r=rows(board(),"Class 2")[0]
    assert r[0]=="已实测·待补证据" and .149999<r[2]<.150001 and r[3]==REFERENCE_MM and "参考预检：符合" in r[8]
def test_approved_true_geometry_and_stable_merge():
    assert rows(board(),"Class 2",approved())[0][0]=="规则判定符合"
    b=board(.15,True)
    assert all(f.islands==2 and f.primitives==3 for f in inspect(b))
    assert rows(b,"Class 2",approved(.04))[0][0]=="规则判定符合"
def test_failure_and_boundary_unknown():
    assert rows(board(.08),"Class 2",approved())[0][0]=="规则判定不符合"
    assert rows(board(.1),"Class 2",approved())[0][0]=="待复核"
def test_ambiguous_or_incomplete_never_pass():
    b=board(0.0)
    assert rows(b,"Class 2",approved())[0][0]=="待复核"
    b=board();b.layers.pop()
    assert rows(b,"Class 2") is None
    assert rows(b,"Class 2",approved())[0][0]=="待复核"
def test_one_original_rule_row():
    r=[r for r in analyze(board(),load_rules(),approved_mask_bridge=approved()) if r[1]=="阻焊桥"]
    assert len(r)==1 and r[0][0]=="规则判定符合"

def test_fingerprint_binds_source_name_and_geometry(tmp_path):
    from clearcam.dfm_mask_bridge import fingerprint
    b=board()
    for i,l in enumerate(b.layers):
        p=tmp_path/f"source{i}.gbr";p.write_text("synthetic geometry")
        l.source=str(p)
    assert fingerprint(b)
    key=fingerprint(b)
    b.name+="modified";assert key!=fingerprint(b);b.name=b.name[:-8]
    assert fingerprint(b)==key
    b.layers[0].flashes.append(Flash(Point(5,0),Aperture(1,"R",1,1)))
    assert fingerprint(b)!=key
    b.layers[0].flashes.pop()
    assert fingerprint(b)==key
    from pathlib import Path
    Path(b.layers[1].source).write_text("different source")
    assert fingerprint(b)!=key
