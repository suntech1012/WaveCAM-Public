from clearcam.dfm_drill_report import parse_drr,ldp_through,review_drills,review_copper,associate_reports
from clearcam.model import Board,Layer,Flash,Point,Aperture

def fixture(tmp_path):
    drill=Layer("board.TXT","钻孔",source=tmp_path/"board.TXT",flashes=[
        Flash(Point(1,1),Aperture(1,"C",.6)),Flash(Point(2,2),Aperture(2,"C",1))])
    text="""ASCII RoundHoles File : board.TXT
T1 24mil (0.6mm) Round 1 PTH 0.00inch
T2 39mil (1mm) Round 1 NPTH 0.00inch
Totals 2
"""
    ldp="LayersSetName=Top_Bot_Thru_Holes|DrillFile=board.txt|DrillLayers=gtl,gbl"
    (tmp_path/"board.drr").write_text(text);(tmp_path/"board.ldp").write_text(ldp)
    b=Board(layers=[drill,Layer("top","顶层线路"),Layer("bot","底层线路")])
    return b,text,ldp

def test_report_matches_size_count_and_same_file(tmp_path):
    b,text,ldp=fixture(tmp_path);d=b.layers[0]
    assert parse_drr(text,"board.TXT",d)=={1:True,2:False}
    assert not parse_drr(text,"other.TXT",d)
    assert not parse_drr(text.replace("Round 1 NPTH","Round 2 NPTH"),"board.TXT",d)
    assert not parse_drr(text.replace("(1mm)","(1.1mm)"),"board.TXT",d)
    assert ldp_through(ldp,"board.TXT")

def test_report_split_for_review_only(tmp_path):
    b,_,_=fixture(tmp_path);associate_reports(b)
    assert b.layers[0].reported_drill_through
    assert b.layers[0].drill_plated is None and len(b.layers[0].flashes)==2
    p,n=review_drills(b)
    assert p.drill_plated is True and n.drill_plated is False and p.drill_span==(1,2)
    assert len(p.flashes)==len(n.flashes)==1
    assert [l.copper_level for l in review_copper(b)]==[1,2]
    assert b.layers[1].copper_level is None

def test_npht_centered_copper_candidate(tmp_path):
    from clearcam.dfm_drill_report import npth_pad_evidence
    from clearcam.dfm_focus import Snapshot
    b,_,_=fixture(tmp_path);associate_reports(b)
    b.layers[1].flashes=[Flash(Point(2,2),Aperture(5,"C",1.4))]
    r=npth_pad_evidence(Snapshot(b),b)
    assert r.status=="风险候选" and r.xy==(2,2)
    b.layers[1].flashes=[Flash(Point(6,6),Aperture(5,"C",1))]
    r=npth_pad_evidence(Snapshot(b),b)
    assert r.status=="已实测·待补证据"

def test_combined_round_slot_report_reverse_units(tmp_path):
    b,text,ldp=fixture(tmp_path);layer=b.layers[0]
    report="""ASCII RoundHoles File : board.TXT
ASCII SlotHoles File : board-slot.TXT
T1 0.6mm (24mil) Round 1 PTH
T2 1mm (39mil) Round 1 NPTH
T3 0.8mm (31mil) Slot 3 PTH
Totals 5
"""
    assert parse_drr(report,"board.TXT",layer)=={1:True,2:False}
    assert not parse_drr(report.replace("Totals 5","Totals 4"),"board.TXT",layer)
    assert not parse_drr(report,"board-slot.TXT",layer)


def test_slot_report_exact_paths_and_scope(tmp_path):
    from clearcam.model import Draw
    b,_,_=fixture(tmp_path)
    d=Layer("slot.TXT","钻孔",source=tmp_path/"slot.TXT",draws=[
        Draw(Point(4,4),Point(5,4),Aperture(3,"C",.8)),
        Draw(Point(8,8),Point(8,9),Aperture(4,"C",.6))])
    b.layers.append(d)
    report="""ASCII SlotHoles File : slot.TXT
T3 0.8mm (31mil) Slot 1 PTH
T4 0.6mm (24mil) Slot 1 NPTH
Totals 2
"""
    (tmp_path/"slot.drr").write_text(report)
    (tmp_path/"slot.ldp").write_text("LayersSetName=Top_Bot_Slot_Holes|DrillFile=slot.txt|DrillLayers=gtl,gbl")
    assert parse_drr(report,"slot.TXT",d)=={3:True,4:False}
    assert not parse_drr(report.replace("Slot 1 NPTH","Slot 2 NPTH"),"slot.TXT",d)
    associate_reports(b)
    assert d.reported_drill_through and d.drill_span is None
    groups=[l for l in review_drills(b) if l.draws]
    assert len(groups)==2 and all(l.drill_span==(1,2) for l in groups)
    assert {l.drill_plated for l in groups}=={True,False}
    d.draws[1]=Draw(Point(5,4),Point(8,9),Aperture(4,"C",.6))
    assert not parse_drr(report,"slot.TXT",d)
    d.draws[1]=Draw(Point(8,8),Point(8,9),Aperture(4,"C",.6),arc=True)
    assert not parse_drr(report,"slot.TXT",d)
    assert not ldp_through("LayersSetName=Top_Bot_Thru_Holes|DrillFile=slot.txt|DrillLayers=gtl,gbl","slot.txt",slot=True)


def test_rule_summary_preserves_any_open_subrecord():
    from clearcam.dfm_review_style import rule_stats
    meta=(.1,.05,"top",1.,2.,"clause","geometry","v1","Class 2","","")
    def entry(i,status,source="IPC",name="ring"):
        return (("ipc",i),(source,name,status,"","",""),meta)
    local=(("local",0),("local","ring","规则判定符合","","未评审",""),meta)
    assert rule_stats([entry(0,"范围内未见异常"),entry(1,"待复核"),local])==(2,1)
    assert rule_stats([entry(0,"范围内未见异常"),entry(1,"范围内未见异常"),local])==(2,0)


def test_hole_contact_locates_first_pair(tmp_path):
    from clearcam.dfm import analyze,load_rules
    b,_,_=fixture(tmp_path)
    d=b.layers[0]
    d.flashes[1]=Flash(Point(1.4,1),Aperture(2,"C",1))
    associate_reports(b)
    rows=[r for r in analyze(b,load_rules()) if r[1]=="孔间净距" and r[2] is not None]
    assert len(rows)==1 and rows[0][0]=="待复核" and rows[0][2]==0
    assert rows[0][4] and rows[0][5:7]==(1,1)
    assert "1.400000" in rows[0][8]


def test_explicit_npth_and_proved_master_is_definite_nominal_violation(tmp_path):
    from clearcam.dfm_drill_report import npth_confirmed_pad_violation
    from clearcam.dfm_focus import Snapshot
    b,_,_=fixture(tmp_path);associate_reports(b)
    p=Flash(Point(2,2),Aperture(5,"C",1.8))
    b.layers[1].flashes=[p]
    assert npth_confirmed_pad_violation(Snapshot(b),b) is None
    b.reported_pad_masters={"top":Layer("master","其他",flashes=[p])}
    r=npth_confirmed_pad_violation(Snapshot(b),b)
    assert r.status=="规则判定不符合" and r.xy==(2,2)
    b.reported_pad_masters["top"].flashes.append(Flash(Point(10,10),Aperture(5,"C",1.8)))
    assert npth_confirmed_pad_violation(Snapshot(b),b) is None
