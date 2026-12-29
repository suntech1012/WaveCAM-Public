import zipfile
from clearcam.archive import load_archive,_extract_zip
from clearcam.dfm_focus import Snapshot
from clearcam.dfm_pad_master import match_master,measure_master
from clearcam.project import load_directory

GERBER="%FSLAX24Y24*%\n%MOMM*%\n%ADD10R,1X2*%\nD10*\nX010000Y020000D03*\nM02*\n"

def files(path,master=GERBER,role="Top Pad Master"):
    (path/"board.gtl").write_text(GERBER)
    (path/"board.gpt").write_text(master)
    (path/"board.extrep").write_text(".GPT "+role+"\n")

def test_declared_master_is_not_layer(tmp_path):
    files(tmp_path)
    b=load_directory(tmp_path); assert len(b.layers)==1
    assert set(b.reported_pad_masters)=={"top"}
    snap=Snapshot(b)
    m=match_master(b.reported_pad_masters["top"],snap.face("top","线路").shapes)
    assert m.complete and len(m.matched)==1
    r=measure_master(snap)
    assert r.status=="已实测·待补证据" and "1.000 mm" in r.measured

def test_offset_master_never_resolved(tmp_path):
    files(tmp_path,GERBER.replace("X010000","X020000"))
    b=load_directory(tmp_path);snap=Snapshot(b)
    m=match_master(b.reported_pad_masters["top"],snap.face("top","线路").shapes)
    assert not m.complete and not m.matched
    assert measure_master(snap).measured is None

def test_wrong_role_rejected(tmp_path):
    files(tmp_path,role="Bottom Pad Master")
    assert not load_directory(tmp_path).reported_pad_masters

def test_duplicate_master_flash_rejected_for_complete_match(tmp_path):
    files(tmp_path,GERBER.replace("M02*","X010000Y020000D03*\nM02*"))
    b=load_directory(tmp_path);snap=Snapshot(b)
    m=match_master(b.reported_pad_masters["top"],snap.face("top","线路").shapes)
    assert not m.complete and m.count==2

def test_zip_extract_master_bounded(tmp_path):
    z=tmp_path/"test.zip";dest=tmp_path/"dest";dest.mkdir()
    with zipfile.ZipFile(z,"w") as f:
        f.writestr("board.gtl",GERBER)
        f.writestr("board.gpt",GERBER)
        f.writestr("board.extrep",".GPT Top Pad Master\n")
        f.writestr("big.gpb",b"x"*(4*1024*1024+1))
        f.writestr("../bad.gpt",GERBER)
    _extract_zip(z,dest)
    assert (dest/"board.gpt").is_file() and not (dest/"big.gpb").exists()
    b=load_archive(z)
    assert len(b.layers)==1 and set(b.reported_pad_masters)=={"top"}


def test_master_allows_reduced_paste_candidate_not_wave_exposure(tmp_path):
    from clearcam.dfm_pcba import _side
    from clearcam.copper import build_copper
    files(tmp_path)
    (tmp_path/"board.gtp").write_text(GERBER.replace("1X2","0.8X1.6"))
    (tmp_path/"board.gts").write_text(GERBER.replace("1X2","1.1X2.1"))
    b=load_directory(tmp_path)
    def measure():
        candidates={};emitted=[]
        _side(b,"顶层",lambda l:build_copper(l).features,
              lambda *a:emitted.append(a),lambda *a:None,lambda *a:None,{},candidates)
        return candidates,emitted
    candidates,emitted=measure()
    assert len(candidates["顶层"])==1
    assert "Pad Master" in candidates["顶层"][0][1]
    assert not any(a[0]=="wave_gap" for a in emitted)
    b.reported_pad_masters.clear()
    candidates,_=measure()
    assert not candidates["顶层"]
