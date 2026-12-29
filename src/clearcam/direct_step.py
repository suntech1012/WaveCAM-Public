"""Read only the verified STEP byte stream. No file references or grey proxies."""
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

from .viewer3d_assembly import MAX_TRIANGLES, need


def mesh_step(raw, name, sha, *, inspect_dip=None):
    from ._sop.binding import _step_units
    from OCP.Bnd import Bnd_Box
    from OCP.BRep import BRep_Tool
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Plane
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.Quantity import Quantity_Color, Quantity_TypeOfColor
    from OCP.STEPCAFControl import STEPCAFControl_Reader
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDocStd import TDocStd_Document
    from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS
    from OCP.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_ColorType
    from OCP.collections import Sequence_TDF_Label

    _step_units(raw)
    doc = TDocStd_Document(TCollection_ExtendedString("BinXCAF"))
    reader = STEPCAFControl_Reader()
    reader.SetColorMode(True)
    with TemporaryDirectory(prefix="wavecam-step-") as temp:
        path = Path(temp)/"model.step"
        path.write_bytes(raw)
        need(reader.ReadFile(str(path)) == IFSelect_RetDone and reader.Transfer(doc),
             "STEP 无法读取")
    st = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    ct = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())
    roots = Sequence_TDF_Label()
    st.GetFreeShapes(roots)
    need(roots.Length() == 1, "STEP 根节点不唯一")
    shape = st.GetShape_s(roots.Value(1))
    bounds = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, bounds, False, False)
    x0, y0, z0, x1, y1, z1 = (*bounds.CornerMin().Coord(), *bounds.CornerMax().Coord())
    if inspect_dip is not None:
        inspect_dip(shape)  # both exact sweeps must pass before meshing
    else:
        need(abs(z0) < 1e-6 and z1 > 0 and x1 > x0 and y1 > y0, "STEP 底面/高度证据不足")
    mesh = BRepMesh_IncrementalMesh(shape, .015, False, .28, False)
    need(mesh.IsDone(), "STEP 网格失败")
    vertices, faces, soles = [], [], []
    it = TopExp_Explorer(shape, TopAbs_FACE)
    while it.More():
        face = TopoDS.Face(it.Current())
        it.Next()
        color = Quantity_Color()
        need(any(ct.GetColor(face, kind, color) for kind in
                 (XCAFDoc_ColorType.XCAFDoc_ColorSurf, XCAFDoc_ColorType.XCAFDoc_ColorGen)),
             "STEP 缺少原始面色")
        rgb = color.Values(Quantity_TypeOfColor.Quantity_TOC_sRGB)
        need(all(0 <= v <= 1 for v in rgb), "STEP 颜色无效")
        material = "rgb_" + "".join(f"{round(v*255):02x}" for v in rgb)
        loc = TopLoc_Location()
        m = BRep_Tool.Triangulation_s(face, loc)
        need(m and 0 < m.NbTriangles() <= MAX_TRIANGLES-len(faces)
             and 0 < m.NbNodes() <= MAX_TRIANGLES-len(vertices), "STEP 网格缺失或过大")
        transform = loc.Transformation()
        coords = [list(m.Node(i).Transformed(transform).Coord()) for i in range(1, m.NbNodes()+1)]
        need(all(isfinite(t) and abs(t) <= 100 for p in coords for t in p), "STEP 顶点无效")
        if inspect_dip is None and all(abs(p[2]) < 1e-6 for p in coords):
            # Enclose the entire planar BRep face, including curved edges. Never
            # shrink an underside to sampled points to make it fit a pad.
            need(BRepAdaptor_Surface(face).GetType() == GeomAbs_Plane, "底部接触面非平面")
            box = Bnd_Box()
            BRepBndLib.AddOptimal_s(face, box, False, False)
            a, b, c, d, e, f = (*box.CornerMin().Coord(), *box.CornerMax().Coord())
            need(max(abs(c), abs(f)) < 1e-6 and d > a and e > b, "底部接触面无效")
            soles.append((a,b,d,e))
        offset = len(vertices)-1
        vertices.extend(coords)
        for i in range(1, m.NbTriangles()+1):
            ids = [j+offset for j in m.Triangle(i).Get()]
            if face.Orientation() == TopAbs_REVERSED:
                ids.reverse()
            faces.append([material, ids])
    need(faces and (soles or inspect_dip is not None), "无可核实的 STEP 面或接触面")
    return (dict(name=name, source_sha256=sha, vertices=vertices, faces=faces),
            soles, [x1-x0, y1-y0, z1-z0])
