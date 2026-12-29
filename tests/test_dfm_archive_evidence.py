from pathlib import Path
from zipfile import ZipFile
from clearcam.archive import load_archive, related_evidence_path, related_evidence_text

def pack(tmp_path, entries):
    path=tmp_path/"board.zip"
    with ZipFile(path,"w") as z:
        z.writestr("job/test.gtl","%FSLAX46Y46*%%MOMM*%%ADD10C,0.1*%D10*X1000000Y1000000D03*M02*")
        for name,data in entries:
            z.writestr(name,data)
    return load_archive(path)

def test_related_archive_evidence_is_candidate_not_confirmed(tmp_path):
    b=pack(tmp_path,[("job/test.kicad_pcb","(kicad_pcb (version 20241229))"),
                     ("job/test_BOM.csv","Reference,Value\nR1,1k"),
                     ("job/test-position.csv","Ref,X,Y\nR1,1,1"),
                     ("job/test.PCBdoc",b"unrecognized-header"),
                     ("other/unrelated_BOM.csv","Other")])
    assert len(b.layers)==1
    assert len(b.reported_archive_evidence)==4
    for kind in ("cad","bom","placement"):
        p=Path(related_evidence_path(b,kind));assert p.is_file()
    assert not related_evidence_path(b,"altium")
    assert "文件头不是标准" in related_evidence_text(b.reported_archive_evidence)
    assert not b.components and not b.reported_bom and b.confirmed_dfm_profile is None
    assert all("other" not in r["name"] for r in b.reported_archive_evidence)

def test_duplicate_and_bad_format_never_selected(tmp_path):
    b=pack(tmp_path,[("job/A_BOM.csv","a"),("job/a_bom.csv","b"),
                     ("job/test.kicad_pcb","not cad"),
                     ("job/valid.PcbDoc",bytes.fromhex("d0cf11e0a1b11ae1")),
                     ("job/test-position.csv","auto"),
                     ("job/test2-position.csv","auto")])
    assert all(not related_evidence_path(b,k) for k in ("cad","bom","placement","altium"))
    assert sorted(r["status"] for r in b.reported_archive_evidence)==["altium_binary","ambiguous_or_size","ambiguous_or_size","candidate","candidate","unsupported_format"]

def test_real_header_in_wrong_folder_not_read(tmp_path):
    b=pack(tmp_path,[("other/a.PcbDoc",b"unknown"),
                     ("job/../a_BOM.csv","bad"),
                     ("job/evil:BOM.csv","bad")])
    assert b.reported_archive_evidence==[]
