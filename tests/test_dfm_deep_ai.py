import json
from pathlib import Path
from unittest.mock import Mock
import pytest
from PySide6.QtWidgets import QApplication,QWidget
from PySide6.QtGui import QImage,QColor
from PySide6.QtNetwork import QNetworkAccessManager
from clearcam.dfm_deep_ai import DeepEvidence,read_gerber,read_bom,capture_views,parse_result,GUIDANCE
from clearcam.dfm_assembly import AssemblyPhoto,_encode_pixels
from clearcam.dfm_ai import Profile,request_parts
from clearcam.dfm_deep_ai_ui import Review
from clearcam.project import load_directory
from clearcam.dfm_batch_ai import review_focus,prepare_batches
from clearcam.dfm_company import Result

RULE={"id":"4.6.3","title":"器件相对波峰焊方向","scope":"DIP","evidence":"角度"}
def app():return QApplication.instance() or QApplication([])
def test_rule_targeted_packets_include_actual_value_and_limit():
    res=Result("风险候选","已测",None,"45°","批准≤10°")
    data=json.loads(prepare_batches([(RULE,res)],[],lambda x:x)[0][1])
    a=data["items"][0]
    assert a["measured"]=="45°" and a["limit"]=="批准≤10°" and "夹角" in a["review_focus"]
def test_complete_text_bom_and_images_payload_both_protocols(tmp_path):
    a=app()
    gerber=tmp_path/"sample.gtl";gerber.write_text("%FSLAX46Y46*%%MOMM*%M02*",encoding="ascii")
    bom=tmp_path/"BOM.csv";bom.write_text("ref,qty\nR1,2",encoding="utf8")
    img=QImage(50,50,QImage.Format.Format_RGB32);img.fill(QColor("green"))
    e=DeepEvidence(({"id":"4.6.3"},),(read_gerber(gerber),read_bom(bom)),(("2D",AssemblyPhoto(_encode_pixels(img),50,50)),),{})
    s=json.loads(e.summary())
    assert s['documents'][0]['content']==gerber.read_text() and s['documents'][1]['content']==bom.read_bytes().decode('utf8')
    assert str(tmp_path) not in e.summary() # no filesystem path automatically serialized
    for pr in ("openai","anthropic"):
        profile=Profile("test","https://example.com/v1",pr,"test-model","fake-key")
        req,body=request_parts(profile,e.blocks(pr),guidance=GUIDANCE);blocks=json.loads(body)["messages"][-1]["content"]
        assert len(blocks)==3 and blocks[2]["type"]==("image_url" if pr=="openai" else "image")
    assert "禁止执行" in GUIDANCE
def test_xlsx_visible_values_only(tmp_path):
    import openpyxl
    wb=openpyxl.Workbook();wb.active.title="Visible";wb.active.append(["ref","qty"]);wb.active.append(["R1",1])
    sh=wb.create_sheet("Hidden");sh.sheet_state="hidden";sh.append(["PRIVATE_HIDDEN"])
    f=tmp_path/"BOM.xlsx";wb.save(f)
    s=read_bom(f)["content"]
    assert "R1" in s and "PRIVATE_HIDDEN" not in s
def test_oversize_invalid_and_model_cannot_return_pass(tmp_path):
    f=tmp_path/"wrong.gtl";f.write_bytes(b"locked\x00")
    with pytest.raises(ValueError):read_gerber(f)
    with pytest.raises(ValueError):DeepEvidence(({"id":"a"},),({"content":"x"*2100000},),(),{}).summary()
    x={"items":[{"id":"a","state":"通过","observation":"x","problem":"","improvement":"","next_evidence":""}]}
    with pytest.raises(ValueError):parse_result(json.dumps(x),["a"])
    x["items"][0]["state"]="待补证据"
    assert parse_result(json.dumps(x),["a"])[0]["state"]=="待补证据"
def test_preview_binds_bytes_and_never_posts_before_click(monkeypatch):
    a=app();post=Mock(side_effect=AssertionError("no network in offline test"));monkeypatch.setattr(QNetworkAccessManager,"post",post)
    e=DeepEvidence(({"id":"a"},),({"kind":"BOM","name":"x.csv","content":"R1,1"},),(),{})
    w=QWidget();d=Review(w,e,lambda:Profile("test","https://example.com/v1","openai","test","fake-key"))
    assert d.send.isEnabled() and "R1,1" in d.preview.toPlainText()
    assert d._pending and "example.com" in d.target.text()
    d.reject();assert post.call_count==0
def test_real_file_based_render_four_distinct_views():
    a=app();b=load_directory(Path("samples/dfm_acceptance"))
    pics=capture_views(b)
    assert len(pics)==4 and len({p.data for _,p in pics})>=2
    for _,p in pics:
        image=QImage.fromData(p.data,"PNG")
        assert not image.isNull() and image.width()==1200
        colors={image.pixelColor(x,y).name() for x in range(100,1100,100) for y in range(100,800,100)}
        assert len(colors)>2
