import pytest
from clearcam.project import load_files
from clearcam.gerber import parse_gerber

EMPTY=("%TF.FileFunction,Legend,Bot*%%TF.FilePolarity,Positive*%"
       "%FSLAX46Y46*%%MOMM*%%LPD*%G01*M02*")
COPPER=("%TF.FileFunction,Copper,L1,Top*%%TF.FilePolarity,Positive*%"
       "%FSLAX46Y46*%%MOMM*%%ADD10C,0.5*%D10*X1000000Y1000000D03*M02*")

def test_explicit_empty_legend_not_global_warning(tmp_path):
    p=tmp_path/"bottom.gbo";c=tmp_path/"top.gtl"
    p.write_text(EMPTY,encoding="utf8");c.write_text(COPPER,encoding="utf8")
    assert parse_gerber(p).explicit_empty_legend
    b=load_files([p,c])
    assert b.explicit_empty_legend=={"bottom":"bottom.gbo"}
    assert not b.explicit_empty_paste and len(b.layers)==1 and not b.layers[0].warnings

@pytest.mark.parametrize("a,b",[
    ("M02*",""),("M02*","M02*G01*"),("Legend,Bot","Copper,L2,Bot"),("Positive","Negative"),
    ("G01*","G01*D10*"),("G01*","G01*%OFAX1*%"),("Legend,Bot","Legend,Unknown")
])
def test_empty_unknown_or_malformed_not_trusted(tmp_path,a,b):
    p=tmp_path/"bottom.gbo";c=tmp_path/"top.gtl"
    p.write_text(EMPTY.replace(a,b),encoding="utf8");c.write_text(COPPER,encoding="utf8")
    board=load_files([p,c])
    assert not board.explicit_empty_legend and board.layers[0].warnings

def test_empty_legend_conflict_same_side(tmp_path):
    p=tmp_path/"bottom.gbo";c=tmp_path/"top.gtl";d=tmp_path/"other.gbo"
    p.write_text(EMPTY,encoding="utf8");c.write_text(COPPER,encoding="utf8")
    d.write_text(COPPER.replace("Copper,L1,Top","Legend,Bot"),encoding="utf8")
    board=load_files([p,c,d]);assert not board.explicit_empty_legend
    assert any("同面丝印" in w for l in board.layers for w in l.warnings)
