"""Small OCCT adapter for SOP's physical binding routines.

The public kit omits its FreeCAD-specific check_sw6 runtime. Stay on the
same OCCT backend as the original-colour STEP reader. No CAD scripting,
FreeCAD embedding, tessellated clearance estimates or per-board shortcuts.
"""
from OCP import __version__ as version
from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Cut
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.GeomAbs import GeomAbs_Line, GeomAbs_Plane
from OCP.GProp import GProp_GProps
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf
from OCP.TopAbs import (TopAbs_VERTEX, TopAbs_EDGE, TopAbs_FACE, TopAbs_SOLID,
                         TopAbs_FORWARD, TopAbs_REVERSED)
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS, TopoDS_Compound

from .viewer3d_assembly import need


class Shape:
    """Expose just the topology and measurements consumed by SOP."""
    def __init__(self, shape):
        need(not shape.IsNull(), "空拓扑")
        self.raw = shape

    def parts(self, kind):
        it = TopExp_Explorer(self.raw, kind)
        while it.More():
            yield Shape(it.Current())
            it.Next()

    @property
    def Solids(self):
        return list(self.parts(TopAbs_SOLID))

    @property
    def Vertexes(self):
        return list(self.parts(TopAbs_VERTEX))

    @property
    def Point(self):
        return BRep_Tool.Pnt_s(TopoDS.Vertex(self.raw)).Coord()

    def _surface(self):
        stats = GProp_GProps()
        BRepGProp.SurfaceProperties_s(self.raw, stats)
        return stats

    @property
    def Area(self):
        return self._surface().Mass()

    @property
    def CenterOfMass(self):
        return self._surface().CentreOfMass().Coord()

    @property
    def Volume(self):
        stats = GProp_GProps()
        BRepGProp.VolumeProperties_s(self.raw, stats)
        return stats.Mass()

    def boolean(self, other, op):
        operation = op(self.raw, other.raw)
        need(operation.IsDone(), "OCCT 布尔计算失败")
        return Shape(operation.Shape())

    def cut(self, other):
        return self.boolean(other, BRepAlgoAPI_Cut)

    def common(self, other):
        return self.boolean(other, BRepAlgoAPI_Common)


def solid_volume(part):
    need(BRepCheck_Analyzer(part.raw).IsValid(), "OCCT 实体无效")
    value = part.Volume
    need(value >= 0 and all(s.Volume > 0 for s in part.Solids), "OCCT 实体体积无效")
    return value


def bounds(part):
    b = Bnd_Box()
    BRepBndLib.AddOptimal_s(part.raw, b, False, False)
    return [*b.CornerMin().Coord(), *b.CornerMax().Coord()]


def horizontal(part, z, direction):
    for face in part.parts(TopAbs_FACE):
        f = TopoDS.Face(face.raw)
        surface = BRepAdaptor_Surface(f)
        if surface.GetType() != GeomAbs_Plane:
            continue
        need(f.Orientation() in (TopAbs_FORWARD,TopAbs_REVERSED), "接触面方向未知")
        sign = -1 if f.Orientation() == TopAbs_REVERSED else 1
        normal = surface.Plane().Axis().Direction().Z()
        b = bounds(face)
        if abs(direction-sign*normal)<1e-9 and max(abs(b[i]-z) for i in (2,5)) < 1e-6:
            yield face


def polyhedral(part):
    return (all(BRepAdaptor_Surface(TopoDS.Face(f.raw)).GetType()==GeomAbs_Plane
                for f in part.parts(TopAbs_FACE))
            and all(BRepAdaptor_Curve(TopoDS.Edge(e.raw)).GetType()==GeomAbs_Line
                    for e in part.parts(TopAbs_EDGE)))


def below_seat(part, z):
    x0,y0,z0,x1,y1,z1 = bounds(part)
    need(z0 < z < z1, "插件无贯穿投影")
    clip = Shape(BRepPrimAPI_MakeBox(gp_Pnt(x0-1,y0-1,z0-1), gp_Pnt(x1+1,y1+1,z)).Shape())
    lower = part.common(clip)
    upper = part.cut(clip)
    residual = upper.common(clip)
    need(not residual.Solids and solid_volume(residual)==0 and solid_volume(lower)>0
         and abs(solid_volume(part)-solid_volume(upper)-lower.Volume) <= 1e-8, "插件实体切分不完整")
    return lower


def placed(part, matrix):
    tr = gp_Trsf()
    tr.SetValues(*(x for row in matrix[:3] for x in row))
    need(not tr.IsNegative() and abs(tr.ScaleFactor()-1)<1e-10, "非刚性变换")
    return Shape(BRepBuilderAPI_Transform(part.raw, tr, True).Shape())


def compound(parts):
    builder = BRep_Builder()
    result = TopoDS_Compound()
    builder.MakeCompound(result)
    for part in parts:
        builder.Add(result, part.raw)
    return Shape(result)


def cylinder(radius, height, base):
    axis = gp_Ax2(gp_Pnt(*base),gp_Dir(0,0,1))
    return Shape(BRepPrimAPI_MakeCylinder(axis,radius,height).Shape())
