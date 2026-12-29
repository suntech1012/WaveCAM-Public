import pytest
from clearcam.dfm_source_association import read_native_placement

@pytest.mark.parametrize("ext,delimiter",[("csv","\t"),("csv",";"),("tsv",","),("csv",","),("tsv","\t")])
def test_explicit_headers_detect_real_table_not_suffix(tmp_path,ext,delimiter):
    p=tmp_path/f"placement.{ext}"
    lines=[["Designator","Mid X","Mid Y","Layer","Rotation","Footprint"],["R1","72.39","16.51","Top","90","R0603"],["J2","80.2","-1.25","Bottom","-90","Connector"]]
    import csv
    with p.open('w',newline='',encoding='utf-8') as f:csv.writer(f,delimiter=delimiter).writerows(lines)
    rs=read_native_placement(p,'mm')
    assert [(x['ref'],x['x_mm'],x['y_mm'],x['side'],x['rotation_raw'],x['footprint'],x['source_row']) for x in rs]==[("R1",72.39,16.51,"top",90,"R0603",2),("J2",80.2,-1.25,"bottom",-90,"Connector",3)]

@pytest.mark.parametrize('last', ['R2\t2\t3\t90\tBottom\tB','R1\t1\t2\t0\tTop\tDifferent'])
def test_two_contradictory_header_interpretations_fail(tmp_path,last):
    p=tmp_path/'mixed.csv'
    p.write_text('Ref,Mid X,Mid Y,Rotation,Layer,Footprint,Spare\tDesignator\tMid X\tMid Y\tRotation\tLayer\tFootprint\nR1,1,2,0,Top,A,ignored\t'+last+'\n',encoding='utf-8')
    with pytest.raises(ValueError):read_native_placement(p,'mm')

def test_tab_unit_conflict_remains_rejected(tmp_path):
    p=tmp_path/'placement.csv';p.write_text('Ref\tX mm\tY mm\tRotation\tSide\nR1\t1\t2\t0\tTop\n',encoding='utf-8')
    with pytest.raises(ValueError):read_native_placement(p,'mil')

def test_csv_blank_record_number_preserved(tmp_path):
    p=tmp_path/'placement.csv';p.write_text('Designator\tMid X\tMid Y\tLayer\tRotation\nR1\t1\t2\tTop\t0\n\nR2\t3\t4\tBottom\t90\n',encoding='utf-8')
    r=read_native_placement(p,'mm');assert [x['source_row'] for x in r]==[2,4]

def test_unlabeled_wrong_side_and_numeric_not_inferred(tmp_path):
    p=tmp_path/'placement.csv';p.write_text('Designator\tMid X\tMid Y\tLayer\tRotation\nR1\t1mil\t2\tTop\t0\nR2\t3\t4\tunknown\t90\n',encoding='utf-8')
    r=read_native_placement(p,'mm');assert len(r)==2 and all('issue' in x for x in r)

def test_oversized_record_count_is_rejected(tmp_path,monkeypatch):
    import clearcam.dfm_source_association as core
    monkeypatch.setattr(core,'_MAX_ROWS',3)
    p=tmp_path/'placement.csv';p.write_text('Designator\tMid X\tMid Y\tLayer\tRotation\nR1\t1\t2\tTop\t0\nR2\t3\t4\tBottom\t90\nR3\t5\t6\tTop\t0\n',encoding='utf-8')
    with pytest.raises(ValueError):read_native_placement(p,'mm')

def test_arbitrary_whitespace_csv_not_guessed(tmp_path):
    p=tmp_path/'bad.csv';p.write_text('Ref Xmm Ymm Rotation Side\nR1 1 2 0 Top\n',encoding='utf-8')
    with pytest.raises(ValueError):read_native_placement(p,'mm')
