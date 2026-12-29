"""Gerber image semantics: independently verified against Ucamco and Altium."""
from math import cos, radians, sin
import pytest
from PySide6.QtCore import QPointF, QSize
from PySide6.QtGui import QTransform
from PySide6.QtWidgets import QApplication
from clearcam.gerber import GerberParser
from clearcam.gerber_macro import positive_macro
from clearcam.model import Aperture
from clearcam.render import aperture_path, LayerRenderer

@pytest.mark.parametrize('width,height', [(1,3),(3,1),(1,1)])
def test_obround_solid_stadium_bounds_and_end_caps(width,height):
    p=aperture_path(Aperture(10,'O',width,height)); b=p.boundingRect()
    assert b.width()==pytest.approx(width) and b.height()==pytest.approx(height)
    assert p.contains(QPointF(0,0))
    if height>width:
        assert p.contains(QPointF(0,height/2-.05)) and p.contains(QPointF(0,-height/2+.05))
        assert not p.contains(QPointF(width/2-.01,height/2-.01))
    elif width>height:
        assert p.contains(QPointF(width/2-.05,0)) and p.contains(QPointF(-width/2+.05,0))
        assert not p.contains(QPointF(width/2-.01,height/2-.01))

@pytest.mark.parametrize('unit,diam,hole', [('MOMM',2.54,.254),('MOIN',.1,.01)])
def test_polygon_dimensionless_vertices_and_rotation(unit,diam,hole):
    layer=GerberParser().parse(f'%FSLAX36Y36*% %{unit}*% %ADD10P,{diam}X3X30X{hole}*% D10* X0Y0D03* M02*','top.gtl')
    ap=layer.flashes[0].aperture
    assert ap.polygon_vertices==3 and ap.rotation==30
    assert ap.size_x==pytest.approx(2.54) and ap.hole==pytest.approx(.254)
    path=aperture_path(ap)
    # Standard polygon starts at +X. Placement applies the angle once.
    assert path.contains(QPointF(1.1,0)) and not path.contains(QPointF(0,1.1))
    placed=QTransform().rotate(ap.rotation).map(path)
    assert placed.contains(QPointF(1.1*cos(radians(30)),1.1*sin(radians(30))))
    assert not placed.contains(QPointF(1.1*cos(radians(60)),1.1*sin(radians(60))))

@pytest.mark.parametrize('command', ['X1000000Y1000000D01*','G01X1000000Y1000000D01*'])
def test_zero_length_circle_draw_remains_draw_and_paints_circle(command):
    a=QApplication.instance() or QApplication([])
    layer=GerberParser().parse('%FSLAX36Y36*% %MOMM*% %ADD10C,1*% D10* X1000000Y1000000D02* '+command+' M02*','top.gtl')
    assert len(layer.draws)==1 and not layer.flashes and layer.draws[0].start==layer.draws[0].end
    image,_=LayerRenderer().layer_image(layer,QSize(300,300),100,QPointF(50,250),sim=True)
    assert image.pixelColor(150,150).alpha()>240
    assert image.pixelColor(185,150).alpha()>240
    assert image.pixelColor(210,150).alpha()==0

def test_altium_rounded_pad_degenerate_centerline_is_empty():
    # A positive zero-height rectangle contributes no area to the remaining
    # rounded-rectangle primitives emitted by Altium inch Gerber output.
    macro='M*21,1,.05349,0,0,0,270*21,1,.03039,.0231,0,0,270*1,1,.0231,0,-.01519*1,1,.0231,0,.01519*'
    ap=positive_macro(26,'M',macro,(),25.4)
    assert ap is not None and len(ap.macro_geometry)==3
    p=aperture_path(ap);r=p.boundingRect()
    assert r.width()==pytest.approx(.0231*25.4,abs=.001)
    assert r.height()==pytest.approx(.05349*25.4,abs=.001)
    assert p.contains(QPointF(0,.6)) and p.contains(QPointF(0,-.6))
    assert positive_macro(26,'M','M*21,1,1,0,0,0,0*',(),1.) is None
    assert positive_macro(26,'M','M*21,1,1,-1,0,0,0*1,1,1,0,0*',(),1.) is None
    layer=GerberParser().parse('%FSLAX25Y25*% %MOIN*% %AM'+macro+'% %ADD26M*% D26* X100000Y100000D03* M02*','top.gtl')
    assert len(layer.flashes)==1 and layer.flashes[0].aperture.macro_geometry and not layer.warnings


def test_preview_macro_clear_hole_does_not_erase_previous_layer_exposure():
    from clearcam.gerber_macro import preview_macro
    from clearcam.macro_export import macro_record, is_macro
    ap=preview_macro(10,'T','T*21,1,2,2,0,0,0*1,0,1,0,0,0*',(),1.)
    assert ap is not None and ap.macro_preview and not ap.macro_geometry
    assert is_macro(ap) and macro_record(ap) is None
    path=aperture_path(ap)
    assert path.contains(QPointF(.8,.8)) and not path.contains(QPointF(0,0))
    a=QApplication.instance() or QApplication([])
    text='%FSLAX36Y36*% %MOMM*% %ADD11C,0.5*% %AMT*21,1,2,2,0,0,0*1,0,1,0,0,0*% %ADD10T*% D11* X1000000Y1000000D03* D10* X1000000Y1000000D03* M02*'
    layer=GerberParser().parse(text,'top.gtl'); assert len(layer.flashes)==2 and layer.warnings
    image,_=LayerRenderer().layer_image(layer,QSize(300,300),100,QPointF(50,250),sim=True)
    assert image.pixelColor(150,150).alpha()>240 # old copper in macro hole remains
    assert image.pixelColor(190,150).alpha()==0 # clear portion outside old copper
    assert image.pixelColor(220,150).alpha()>240 # dark macro outer area


def test_thermal_primitive_and_rotation_display_only():
    from clearcam.gerber_macro import preview_macro
    from clearcam.macro_export import macro_record
    a=preview_macro(10,'T','T*7,0,0,2,1,.2,0*',(),1.)
    assert a and not a.macro_geometry and macro_record(a) is None
    p=aperture_path(a)
    assert p.contains(QPointF(.6,.6))
    assert not any(p.contains(x) for x in (QPointF(0,0),QPointF(.8,0),QPointF(0,.8)))
    a=preview_macro(10,'T','T*7,0,0,2,1,.2,45*',(),1.)
    p=aperture_path(a)
    assert p.contains(QPointF(.8,0)) and not p.contains(QPointF(.6,.6))


def test_dense_overview_preserves_dark_clear_dark_order():
    from clearcam.overview import raster_overview
    from test_gerber_exposure_order import _HDR, _MIXED
    app=QApplication.instance() or QApplication([])
    layer=GerberParser().parse(_HDR+_MIXED+'M02*','UT.GTL')
    size=QSize(320,240);scale=32;offset=QPointF(0,240)
    fast=raster_overview(layer,size,scale,offset,False,compare_mode=True)
    exact,_=LayerRenderer().layer_image(layer,size,scale,offset,sim=True)
    assert fast==exact
    assert fast.pixelColor(160,112).alpha()==255
    assert fast.pixelColor(140,112).alpha()==0


def test_dense_overview_retains_round_zero_length_draw():
    from clearcam.overview import raster_overview
    app=QApplication.instance() or QApplication([])
    layer=GerberParser().parse('%FSLAX36Y36*% %MOMM*% %ADD10C,1*% D10* X1000000Y1000000D02* X1000000Y1000000D01* M02*','top.gtl')
    image=raster_overview(layer,QSize(300,300),100,QPointF(50,250),False,compare_mode=True)
    assert image.pixelColor(150,150).alpha()>240
    assert image.pixelColor(210,150).alpha()==0
