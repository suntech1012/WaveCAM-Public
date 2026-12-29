import json
import pytest
from clearcam.model import Board,Layer,Draw,Flash,Point,Aperture
from clearcam.gerber_job import parse_job,associate_job,adoption_thickness,job_text

def board(tmp_path):
 p=Flash(Point(1,1),Aperture(1,"C",1))
 points=[Point(0,0),Point(4,0),Point(4,3),Point(0,3),Point(0,0)]
 layers=[Layer("f.gtl","顶层线路",source=tmp_path/"f.gtl",flashes=[p],
              copper_level=1,file_function=("copper","l1","top")),
         Layer("b.gbl","底层线路",source=tmp_path/"b.gbl",flashes=[p],
              copper_level=2,file_function=("copper","l2","bot")),
         Layer("edge.gm1","板框",source=tmp_path/"edge.gm1",
              file_function=("profile",),draws=[Draw(a,b,Aperture(10,"C",.1)) for a,b in zip(points,points[1:])])]
 for l in layers:l.source.write_text("fixture")
 return Board(layers=layers)

def job():
 return dict(GeneralSpecs=dict(ProjectId=dict(Name="test",Revision="rev?"),LayerNumber=2,BoardThickness=1.6,Size=dict(X=4.1,Y=3.1),Finish="None"),
             FilesAttributes=[dict(Path="f.gtl",FileFunction="Copper,L1,Top",FilePolarity="Positive"),
                              dict(Path="b.gbl",FileFunction="Copper,L2,Bot",FilePolarity="Positive"),
                              dict(Path="edge.gm1",FileFunction="Profile",FilePolarity="Positive")],
             MaterialStackup=[dict(Type="Copper",Thickness=.035),dict(Type="Dielectric",Material="FR4"),dict(Type="Copper",Thickness=.035)])

def parse(b,j):return parse_job(json.dumps(j).encode(),b)

def test_manifest_match_and_outline_stroke_not_actual_board_size(tmp_path):
 b=board(tmp_path);r=parse(b,job())
 assert r["size_state"]=="绘制外廓一致（含统一线宽）"
 assert r["profile_size_mm"]==[4,3]
 assert r["profile_stroke_envelope_mm"]==[4.1,3.1]
 assert r["revision"]=="" and r["finish"]==""
 assert r["copper_thickness_mm"]==[.035,.035]
 assert adoption_thickness(r)==1.6 and "不是实际生产检验" in job_text(dict(r,file="test.gbrjob"))

@pytest.mark.parametrize("bad",["../f.gtl","https://foo/f.gtl","C:/f.gtl","folder/f.gtl"])
def test_path_not_followed(tmp_path,bad):
 j=job();j["FilesAttributes"][0]["Path"]=bad
 with pytest.raises(ValueError):parse(board(tmp_path),j)

def test_duplicate_keys_rejected(tmp_path):
 with pytest.raises(ValueError):parse_job(b'{"GeneralSpecs":{},"GeneralSpecs":{}}',board(tmp_path))

@pytest.mark.parametrize("field,value",[("Path","other.gtl"),("FileFunction","Copper,L2,Bot")])
def test_manifest_conflicts(tmp_path,field,value):
 j=job();j["FilesAttributes"][0][field]=value
 with pytest.raises(ValueError):parse(board(tmp_path),j)

def test_manifest_polarity_conflict(tmp_path):
 b=board(tmp_path);b.layers[0].file_polarity="negative"
 with pytest.raises(ValueError):parse(b,job())

def test_missing_thickness_does_not_fill(tmp_path):
 j=job();j["GeneralSpecs"].pop("BoardThickness")
 r=parse(board(tmp_path),j);assert r["board_thickness_mm"] is None and adoption_thickness(r) is None

def test_precision_and_size_disagreement_no_adoption(tmp_path):
 b=board(tmp_path);j=job();j["GeneralSpecs"]["BoardThickness"]=1.6002
 assert adoption_thickness(parse(b,j)) is None
 j["GeneralSpecs"]["BoardThickness"]=1.6;j["GeneralSpecs"]["Size"]["X"]=9
 assert adoption_thickness(parse(b,j)) is None

def test_no_auto_adopt_when_job_missing_files(tmp_path):
 b=board(tmp_path);j=job();j["FilesAttributes"].append(dict(Path="missing.gtp",FileFunction="SolderPaste,Top",FilePolarity="Positive"))
 p=tmp_path/"t.gbrjob";p.write_text(json.dumps(j))
 associate_job(b)
 assert b.reported_job["manifest_missing_files"]==["missing.gtp"]
 assert adoption_thickness(b.reported_job) is None

def test_multiple_matching_jobs_ambiguous(tmp_path):
 b=board(tmp_path)
 for name in ("a.gbrjob","b.gbrjob"):(tmp_path/name).write_text(json.dumps(job()))
 associate_job(b)
 assert b.reported_job["scope"]=="unassociated"

def test_copper_count_conflict(tmp_path):
 j=job();j["GeneralSpecs"]["LayerNumber"]=4
 with pytest.raises(ValueError):parse(board(tmp_path),j)
