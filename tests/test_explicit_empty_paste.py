import pytest
from clearcam.project import load_files
from clearcam.gerber import parse_gerber

EMPTY = ("G04 #@! TF.ProjectId,x,a,v1*\nG04 #@! TF.SameCoordinates*\n"
         "G04 #@! TF.FileFunction,Paste,Bot*\nG04 #@! TF.FilePolarity,Positive*\n"
         "%FSLAX66Y66*%%MOMM*%G01*G75*M02*")
COPPER = ("%TF.FileFunction,Copper,L1,Top*%%TF.FilePolarity,Positive*%"
          "%FSLAX66Y66*%%MOMM*%%ADD10C,0.5*%D10*X1000000Y1000000D03*M02*")


def test_explicit_empty_paste_is_not_global_warning(tmp_path):
    p=tmp_path/'p.gbp';c=tmp_path/'c.gtl'
    p.write_text(EMPTY,encoding='utf8');c.write_text(COPPER,encoding='utf8')
    assert parse_gerber(p).explicit_empty_paste
    b=load_files([c,p])
    assert b.explicit_empty_paste=={'bottom':'p.gbp'}
    assert len(b.layers)==1 and not b.layers[0].warnings


@pytest.mark.parametrize('replace_a,replace_b',[
    ('M02*',''),('M02*','M02*G01*'),
    ('Paste,Bot','Copper,L2,Bot'),('Positive','Negative'),
    ('G75*','G75*D10*'),('G75*','G75*%MOMM*%'),
    ('G75*','G75*%OFAX1*%'),
    ('TF.SameCoordinates','TF.SameCoordinatesFoo'),
])
def test_partial_or_other_empty_layers_remain_warnings(tmp_path,replace_a,replace_b):
    p=tmp_path/'p.gbp';c=tmp_path/'c.gtl'
    p.write_text(EMPTY.replace(replace_a,replace_b),encoding='utf8');c.write_text(COPPER,encoding='utf8')
    b=load_files([c,p])
    assert not b.explicit_empty_paste and b.layers[0].warnings


def test_two_empty_same_side_are_ambiguous(tmp_path):
    a=tmp_path/'a.gbp';b=tmp_path/'b.gbp';c=tmp_path/'c.gtl'
    a.write_text(EMPTY,encoding='utf8');b.write_text(EMPTY,encoding='utf8');c.write_text(COPPER,encoding='utf8')
    job=load_files([a,b,c])
    assert not job.explicit_empty_paste
    assert any('同面钢网' in w for w in job.layers[0].warnings)


def test_explicit_empty_and_nonempty_same_side_conflict(tmp_path):
    p=tmp_path/'p.gbp';q=tmp_path/'q.gbp';c=tmp_path/'c.gtl'
    p.write_text(EMPTY,encoding='utf8')
    q.write_text(COPPER.replace('Copper,L1,Top','Paste,Bot'),encoding='utf8')
    c.write_text(COPPER,encoding='utf8')
    job=load_files([c,p,q]);assert not job.explicit_empty_paste
    assert any('同面钢网' in w for w in job.layers[0].warnings)
