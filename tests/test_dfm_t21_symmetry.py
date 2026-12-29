"""T21.01 via the real offline audit/review path and a synthetic single rule."""
from pathlib import Path

import pytest

from clearcam.dfm_company import CANDIDATE, Facts, PENDING, review
from clearcam.dfm_kicad_cad import audit_cad
from clearcam.dfm_scope_profile import MARKER
from clearcam.dfm_source_association import audit_sources
from clearcam.gerber import parse_gerber
from clearcam.model import Board

RULE = dict(id="T21.01", title="核对小规格器件两端焊盘对称性", scope="0603 及以下器件",
            check="", evidence="synthetic")
BOM = "Reference,Qty,LCSC\nR1,1,C25905\n"
CPL = "Ref,Val,Package,PosX,PosY,Rot,Side\nR1,?,arbitrary,10,-10,0,top\n"
FP = """(footprint "arbitrary" (layer "F.Cu") (at 10 10)
 (property "Reference" "R1") (property "LCSC" "C25905") (attr smd)
 (pad "1" smd rect (at -0.5 0) (size 0.5 0.4) (layers "F.Cu"))
 (pad "2" smd rect (at 0.5 0) (size 0.5 0.4) (layers "F.Cu")))"""
HEADER = "%FSLAX45Y45*%%MOMM*%%TF.FilePolarity,Positive*%"
TOP = (HEADER + "%TF.FileFunction,Copper,L1,Top*%%TA.AperFunction,SMDPad,CuDef*%"
       "%ADD10R,0.5X0.4*%%ADD11R,0.5X0.4*%%TD*%"
       "D10*%TO.P,R1,1*%X950000Y-1000000D03*%"
       "TO.P,R1,2*%D11*X1050000Y-1000000D03*%TD*%M02*")
BOT = (HEADER + "%TF.FileFunction,Copper,L2,Bot*%%TA.AperFunction,ViaPad*%"
       "%ADD10C,0.2*%%TD*%D10*X600000Y-600000D03*M02*")


def audit(tmp_path, *, top=TOP, fp=FP, bom=BOM, cpl=CPL, confirmed=True, cad_confirmed=True,
          between=None, **library):
    def write(name, text):
        path = tmp_path / name
        path.write_text(text, encoding="utf-8")
        return path
    board = Board(layers=[parse_gerber(write("top.gtl", top)), parse_gerber(write("back.gbl", BOT))])
    source = audit_sources(board, write("bom.csv", bom), write("cpl.csv", cpl),
                           unit="mm", confirmed=confirmed, **library)
    if between:
        between(board, source)
    path = write("design.kicad_pcb", "(kicad_pcb (version 20260206) " + fp + ")")
    cad = audit_cad(board, source, path, origin_mode="board", confirmed=cad_confirmed)
    return board, cad


def result(board, cad, rule=RULE, **kwargs):
    catalog = dict(source=MARKER, thresholds={"silk": None}, rules=[rule])
    return review(board, catalog, Facts(), native_pin_maps=cad["design_pin_maps"],
                  native_smd_inventory=cad["design_smd_inventory"], **kwargs)[0][1]


def test_confirmed_nominal_design_without_population_claim(tmp_path):
    b, c = audit(tmp_path)
    q = result(b, c)
    assert q.status == "规则判定符合" and "1/1 对" in q.measured and "不推断实装" in q.note
    row, = c["design_smd_inventory"]["t21_scope"]["data"]["rows"]
    assert row["sku"] == row["cad_sku"] == "C25905"
    assert row["part"]["mpn"] == "0402WGF5101TCE" and row["part"]["nominal_package"] == "0402"
    assert not b.components
    for change in (dict(id="T21.99"), dict(scope="0603 以上器件"), dict(title=RULE["title"] + "及其他")):
        assert result(b, c, dict(RULE, **change)).status != "规则判定符合"


@pytest.mark.parametrize("kwargs", [
    dict(confirmed=False), dict(cad_confirmed=False),
    dict(bom=BOM.replace("C25905", "-")), dict(fp=FP.replace("C25905", "C25104")),
    dict(bom=BOM.replace("C25905", "C999"), fp=FP.replace("C25905", "C999")),
    dict(bom="Reference,Qty,LCSC,MPN\nR1,1,C25905,OTHER\n"),
    dict(bom=BOM+"R2,1,C25905\n"), dict(bom=BOM+"R1,1,C25905\n"),
    dict(fp=FP+FP.replace("R1", "R2")), dict(fp=FP+FP),
    dict(fp=FP.replace("(attr smd)", "(attr smd dnp)")),
    dict(fp=FP.replace("(attr smd)", '(property "MPN" "OTHER") (attr smd)')),
    dict(fp=FP.replace("(attr smd)", '(property "LCSC" "C25905") (attr smd)')),
    dict(cpl=CPL+CPL.splitlines(True)[1]), dict(cpl=CPL.replace("10,-10", "10.001,-10")),
    dict(top=TOP.replace("R1,2", "R1,1")),
    dict(top=TOP.replace("X1050000", "X1050001")),  # one grid unit, well within the CAD search radius
    dict(top=TOP.replace("X950000", "X950001").replace("X1050000", "X1049999")),  # same midpoint
    dict(top=TOP.replace("M02*", "D11*X1050000Y-1000000D03*M02*")),
    dict(top=TOP.replace("M02*", "%LPC*%D11*X1050000Y-1000000D03*M02*")),
    dict(top=TOP.replace("%MOMM*%", "%MOMM*%%MOMM*%")),
])
def test_missing_ambiguous_or_inconsistent_evidence(tmp_path, kwargs):
    assert result(*audit(tmp_path, **kwargs)).status == PENDING


@pytest.mark.parametrize("name", ["bom.csv", "cpl.csv", "design.kicad_pcb", "top.gtl", "back.gbl"])
def test_live_file_binding(tmp_path, name):
    b, c = audit(tmp_path)
    path = tmp_path / name
    path.write_bytes(path.read_bytes() + b"\n")
    assert result(b, c).status == PENDING


def test_changed_between_audits(tmp_path):
    def changed(board, source):
        (tmp_path / "bom.csv").write_text(BOM.replace("C25905", "C25104"), encoding="utf-8")
    assert result(*audit(tmp_path, between=changed)).status == PENDING


@pytest.mark.parametrize("where", ["source", "map", "scope", "inventory", "board"])
def test_reject_partial_or_modified_audit(tmp_path, where):
    def altered(board, source):
        if where == "source":
            source["records"][0]["lcsc_sku"] = "C520860"
    b, c = audit(tmp_path, between=altered)
    inv = c["design_smd_inventory"]
    if where == "map":
        c["design_pin_maps"][0]["pins"].pop()
    if where == "scope":
        inv["t21_scope"]["data"]["rows"].clear()
    if where == "inventory":
        inv["records"].pop()
    if where == "board":
        b.layers[0].flashes.pop()
    assert result(b, c).status == PENDING


def test_no_scope_override_by_conflicting_declarations(tmp_path):
    b, c = audit(tmp_path)
    for ev in ({"conflict": True}, {"stale": True}, {"process": {"small_smt": False}},
               {"components": [{"ref": "R1", "lcsc_sku": "C520860"}]},
               {"smd_pads": [{"ref": "R1", "side": "top", "pin": "1", "xy": [9.6, -10]}]}):
        assert result(b, c, evidence=ev).status == PENDING


def test_positive_design_exclusion_and_unverified_two_pin_peer(tmp_path):
    third = '(pad "3" connect rect (at 0 1) (size 1 1) (layers "F.Cu"))'
    peer = FP.replace("R1", "J1").replace("C25905", "-").replace(" smd ", " connect ")
    bom = BOM + "J1,1,-\n"
    assert result(*audit(tmp_path, fp=FP+peer, bom=bom)).status == PENDING
    assert result(*audit(tmp_path, fp=FP+peer[:-1]+third+")", bom=bom)).status == "规则判定符合"


@pytest.mark.parametrize("kwargs", [
    dict(top=TOP.replace("11R,0.5X0.4", "11R,0.4X0.5")),  # equal area, unequal shape
    dict(fp=FP.replace('(pad "2" smd rect (at 0.5 0) (size 0.5', '(pad "2" smd rect (at 0.5 0) (size 0.6')),
    dict(fp=FP.replace("at 0.5 0", "at 0.51 0"), top=TOP.replace("X1050000", "X1051000")),
])
def test_asymmetry_is_located(tmp_path, kwargs):
    q = result(*audit(tmp_path, **kwargs))
    assert q.status == CANDIDATE and q.xy == (9.5, -10.) and "R1" in q.note


def test_explicit_library_and_freshness(tmp_path):
    lib = tmp_path / "parts.csv"
    header = "LCSC,MPN,nominal_package,scope,source\n"
    row = "C8888,PART-1,0603,small_two_terminal,https://example.test/part-1\n"
    lib.write_text(header + row, encoding="utf-8")
    args = dict(verified_parts_path=lib, fp=FP.replace("C25905", "C8888"), bom=BOM.replace("C25905", "C8888"))
    with pytest.raises(ValueError):
        audit(tmp_path, **args)
    b, c = audit(tmp_path, parts_confirmed=True, **args)
    assert result(b, c).status == "规则判定符合"
    lib.write_text(header + row + row, encoding="utf-8")
    assert result(b, c).status == PENDING
    with pytest.raises(ValueError):
        audit(tmp_path, parts_confirmed=True, **args)


    lib.write_text(header + row.replace(",0603,small_two_terminal,", ",0402,larger,"), encoding="utf-8")
    with pytest.raises(ValueError):
        audit(tmp_path, parts_confirmed=True, **args)


def test_exact_local_macro_inversion_and_radius():
    from clearcam.dfm_t21_symmetry import _pair
    from clearcam.model import Flash, Aperture, Point

    def macro(x, pieces):
        return Flash(Point(x, 3), Aperture(10, "MACRO", 1, 1, macro_geometry=pieces))
    first = macro(1, (("C", .4, -.1, 0, 0), ("C", .3, .12, 0, 0)))
    assert _pair(first, macro(3, (("C", .3, -.12, 0, 0), ("C", .4, .1, 0, 0))))
    assert not _pair(first, macro(3, first.aperture.macro_geometry))
    assert not _pair(first, macro(3, (("C", .300001, -.12, 0, 0), ("C", .4, .1, 0, 0))))


def test_public_nano_entry_point():
    from clearcam.archive import load_archive
    from clearcam.dfm_native_smd import inspect_native_smd
    from clearcam.dfm_focus import Snapshot
    root = (Path(__file__).resolve().parents[1] / "build/pcba-dfm-rebuild-20261225"
            / "astra-max-public-corpus-20261226/open-manufacturing/easyduino-nano")
    if not root.is_dir():
        pytest.skip("optional public Easyduino Nano corpus not present")
    board = load_archive(root / "Easyduino_Atmega_Nano.zip")
    source = audit_sources(board, root / "Easyduino_Atmega_Nano_BOM.csv",
                           root / "Easyduino_Atmega_Nano_position-top-pos.csv", unit="mm", confirmed=True)
    cad = audit_cad(board, source, root / "Easyduino_Atmega_Nano.kicad_pcb", origin_mode="board", confirmed=True)
    assert (source["bom_refs"], source["placements"], cad["cad_footprints"]) == (31, 30, 31)
    inv = cad["design_smd_inventory"]
    smd = inspect_native_smd(Snapshot(board), inv)
    assert smd["verified"] == smd["total"] == 132 and not smd["extra_smd"]
    rows = {r["ref"]: r for r in inv["t21_scope"]["data"]["rows"]}
    small = {r for r, v in rows.items() if v["classification"] == "small_two_terminal"}
    assert small == {f"{p}{i}" for p, n in (("C", 12), ("R", 7), ("D", 3), ("F", 1)) for i in range(1, n+1)}
    assert all(rows[r]["sku"] == rows[r]["cad_sku"] for r in small)
    assert {r for r, v in rows.items() if v["classification"] == "multi_pin"} == {
        "A1", "J1", "J2", "U1", "U2", "U3", "Y1"}
    assert rows["SW1"]["classification"] == "larger" and not rows["J2"]["sku"] and not rows["A1"]["sku"]
    assert "U3" not in {m["ref"] for m in cad["design_pin_maps"]}
    q = result(board, cad)
    assert q.status == "规则判定符合" and "23/23 对" in q.measured
    assert "6 对中点" in q.note and "2.828427e-06 mm" in q.measured

@pytest.mark.parametrize("kind", ["csv", "xlsx"])
def test_company_material_master_same_revision(tmp_path, kind):
    from openpyxl import Workbook
    lib=tmp_path/"materials.csv"
    lib.write_text("Material Code,MPN,nominal_package,scope,source\nMAT001,PART-A,0603,small_two_terminal,PLM-REV-01\n",encoding="utf8")
    board,_=audit(tmp_path)
    bom=tmp_path/("company."+kind)
    rows=[["Reference","Qty","Material Code","MPN"],["R1",1,"MAT001","PART-A"]]
    if kind=="xlsx":
        wb=Workbook();ws=wb.active
        for row in rows:ws.append(row)
        wb.save(bom);wb.close()
    else:
        bom.write_text("Reference,Qty,Material Code,MPN\nR1,1,MAT001,PART-A\n",encoding="utf8")
    cadpath=tmp_path/"company.kicad_pcb"
    cadpath.write_text("(kicad_pcb (version 20260206) "+FP.replace('(property "LCSC" "C25905")','(property "MPN" "PART-A")')+")",encoding="utf8")
    cpl=tmp_path/"cpl.csv"
    with pytest.raises(ValueError):
        audit_sources(board,bom,cpl,unit="mm",confirmed=True,verified_parts_path=lib)
    source=audit_sources(board,bom,cpl,unit="mm",confirmed=True,verified_parts_path=lib,parts_confirmed=True)
    cad=audit_cad(board,source,cadpath,origin_mode="board",confirmed=True)
    assert result(board,cad).status=="规则判定符合"
    assert cad["design_smd_inventory"]["t21_scope"]["data"]["rows"][0]["material_code"]=="MAT001"
    lib.write_text(lib.read_text(encoding="utf8")+"\n",encoding="utf8")
    assert result(board,cad).status==PENDING

@pytest.mark.parametrize("mpn,sku,code", [("OTHER","","MAT001"),("PART-A","C25905","MAT001"),("PART-A","","UNKNOWN")])
def test_company_material_mismatch_is_pending(tmp_path,mpn,sku,code):
    lib=tmp_path/"materials.csv"
    lib.write_text("Material Code,MPN,nominal_package,scope,source\nMAT001,PART-A,0603,small_two_terminal,PLM-REV-01\n",encoding="utf8")
    bom=f"Reference,Qty,Material Code,MPN,LCSC\nR1,1,{code},{mpn},{sku}\n"
    fp=FP.replace('(property "LCSC" "C25905")','(property "MPN" "PART-A")')
    assert result(*audit(tmp_path,bom=bom,fp=fp,verified_parts_path=lib,parts_confirmed=True)).status==PENDING
