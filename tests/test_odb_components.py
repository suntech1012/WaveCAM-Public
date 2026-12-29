from types import SimpleNamespace
from io import BytesIO
import pytest

from clearcam.odb_components import package_names, component_records, associate_odb_placements
from clearcam.odb_io import Job
from clearcam.model import Board


def data(*lines):
    return ("\n".join(lines)+"\n").encode("ascii")


def test_package_index_keeps_order():
    names=package_names(data("UNITS=MM","PKG RES 0.1 0 0 1 1","PKG","PKG CAP 0.1 0 0 1 1"))
    assert names==["RES","","CAP"]


def test_component_units_mount_rotation_and_dnp():
    records=component_records(data("UNITS=INCH","@0 .comp_mount_type","@1 .no_pop",
        "CMP 1 1 2 90 M R1 ABC ;0=2,1;ID=4"),"bottom",["A","B"],"odb++:bot")
    c,=records
    assert (c.refdes,c.x,c.y,c.side)==("R1",25.4,50.8,"bottom")
    assert c.rotation==270 and c.rotation_known and c.mirrored
    assert c.mount_type=="THMT" and c.footprint=="B" and c.part_number=="ABC"
    assert c.do_not_populate is True and c.body is None


def test_unstated_physical_properties_remain_unknown():
    c,=component_records(data("UNITS=MM","CMP 19 1 2 0 N C1 ID ;"),"top",[],"odb++:top")
    assert c.footprint=="" and c.mount_type=="" and c.do_not_populate is None and c.body is None


@pytest.mark.parametrize("fixture",[
    data("CMP 0 1 2 0 N C1 ID ;"),
    data("UNITS=MM","UNITS=INCH","CMP 0 1 2 0 N C1 ID ;"),
    data("UNITS=MM","CMP 0 nan 2 0 N C1 ID ;"),
    data("UNITS=MM","CMP 0 1 2 0 BAD C1 ID ;"),
    data("UNITS=MM","@0 .comp_mount_type","@0 .no_pop","CMP 0 1 2 0 N C1 ID ;0=1"),
])
def test_malformed_component_data_is_rejected(fixture):
    with pytest.raises(ValueError):component_records(fixture,"top",[],"odb++:top")


def test_duplicate_mount_value_stays_unknown():
    c,=component_records(data("UNITS=MM","@0 .comp_mount_type","CMP 0 1 2 0 N C1 ID ;0=1,0=2"),"top",[],"odb++:top")
    assert c.mount_type==""


def test_component_layers_must_be_explicit_matrix_type_and_selected_step():
    top={"TYPE":"COMPONENT","CONTEXT":"BOARD","POLARITY":"POSITIVE"}
    bad={"TYPE":"SIGNAL","CONTEXT":"BOARD","POLARITY":"POSITIVE"}
    files={"steps/design/eda/data":data("PKG BODY 0 0 0 1 1"),
           "steps/design/layers/comp_+_top/components":data("UNITS=MM","CMP 0 1 2 0 N C1 ID ;"),
           "steps/design/layers/comp_+_bot/components":data("UNITS=MM","CMP 0 1 2 0 N R1 ID ;"),
           "steps/other/layers/comp_+_top/components":data("UNITS=MM","CMP 0 1 2 0 N U2 ID ;")}
    board=Board();notes=set()
    associate_odb_placements(board,files,"steps/design/",[(1,("comp_+_top",top)),(2,("comp_+_bot",bad))],notes)
    assert [c.refdes for c in board.components]==["C1"] and board.components[0].footprint=="BODY"


def test_duplicate_refs_across_sides_are_not_adopted():
    f={"TYPE":"COMPONENT","CONTEXT":"BOARD","POLARITY":"POSITIVE"}
    blob=data("UNITS=MM","CMP 0 1 2 0 N C1 ID ;")
    board=Board();notes=set()
    associate_odb_placements(board,{"steps/a/layers/comp_+_top/components":blob,"steps/a/layers/comp_+_bot/components":blob},
                             "steps/a/",[(1,("comp_+_top",f)),(2,("comp_+_bot",f))],notes)
    assert not board.components and any("duplicate" in n for n in notes)


def test_bounded_reader_retains_only_canonical_assembly_paths():
    j=Job()
    for path in ("p/steps/a/layers/comp_+_top/components","p/steps/a/eda/data","p/unknown/components","p/unknown/data"):
        j.add(path,False,3,lambda:BytesIO(b"abc"))
    assert j.files["p/steps/a/layers/comp_+_top/components"]==b"abc"
    assert j.files["p/steps/a/eda/data"]==b"abc"
    assert j.files["p/unknown/components"] is None and j.files["p/unknown/data"] is None
