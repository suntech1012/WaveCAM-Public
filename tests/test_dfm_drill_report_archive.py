import zipfile
from clearcam.archive import _extract_zip

def test_drill_metadata_extracted_bounded(tmp_path):
    archive=tmp_path/"a.zip";dest=tmp_path/"extract";dest.mkdir()
    with zipfile.ZipFile(archive,"w") as z:
        z.writestr("board.drr","report")
        z.writestr("board.ldp","pairs")
        z.writestr("unsafe/../../evil.drr","no")
        z.writestr("big.drr",b"x"*(1024*1024+1))
    _extract_zip(archive,dest)
    assert (dest/"board.drr").read_text()=="report"
    assert (dest/"board.ldp").read_text()=="pairs"
    assert not (dest/"big.drr").exists() and not (tmp_path/"evil.drr").exists()
