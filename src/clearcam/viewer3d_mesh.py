"""Shared SOP Studio sealed board mesh kernel.

Extracted without algorithmic modifications from board_drilled_geometry.py
(source-kit SHA-256 779202ccaeab13c4568201f40dd7607820a3012141c8ac46c579fbb003399b81).
Original file SHA-256 5ffb702010e53e3319e15365987fbf4c7b49a4874777cc567d7e09f2feb146b8.
"""
from collections import defaultdict

def _watertight_mesh(polygons,thickness):
    """Triangulate exact material polygons with holes; extrude side walls as paired triangles."""
    from shapely import constrained_delaunay_triangles,orient_polygons
    vertices=[]; faces=[]; index={}
    z=thickness/2
    def vertex(p,height):
        key=(float(p[0]),float(p[1]),float(height))
        if key not in index:
            index[key]=len(vertices);vertices.append(key)
        return index[key]
    for poly in polygons:
        poly=orient_polygons(poly,exterior_cw=False)
        tris=constrained_delaunay_triangles(poly)
        if abs(sum(t.area for t in tris.geoms)-poly.area)>1e-7:
            raise ValueError("实体板三角化面积不一致")
        for tri in tris.geoms:
            pts=list(tri.exterior.coords)[:3]
            if len(pts)!=3:raise ValueError("实体三角化失败")
            a,b,c=pts
            cross=(b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
            if cross<0:pts.reverse()
            faces.append(tuple(vertex(x,z) for x in pts))
            faces.append(tuple(vertex(x,-z) for x in reversed(pts)))
        for ring in (poly.exterior,*poly.interiors):
            pts=list(ring.coords)
            for a,b in zip(pts,pts[1:]):
                u0,v0=vertex(a,-z),vertex(b,-z)
                u1,v1=vertex(a,z),vertex(b,z)
                faces.extend(((u0,v0,u1),(v0,v1,u1)))
    edge_use=defaultdict(list)
    for face in faces:
        if len(set(face))!=3:raise ValueError("实体板存在退化三角形")
        for a,b in zip(face,face[1:]+face[:1]):
            edge_use[tuple(sorted((a,b)))].append((a,b))
    if any(len(uses)!=2 or uses[0]!=uses[1][::-1] for uses in edge_use.values()):
        raise ValueError("实体板网格非封闭双向流形")
    origin=vertices[0]
    volume=0.
    for ia,ib,ic in faces:
        a,b,c=([vertices[i][k]-origin[k] for k in range(3)] for i in (ia,ib,ic))
        volume+=(a[0]*(b[1]*c[2]-b[2]*c[1])+a[1]*(b[2]*c[0]-b[0]*c[2])+a[2]*(b[0]*c[1]-b[1]*c[0]))/6
    expected=sum(p.area for p in polygons)*thickness
    if abs(volume-expected)>1e-6:raise ValueError("实体板体积核验失败")
    return dict(vertices=vertices,triangles=faces,vertex_count=len(vertices),triangle_count=len(faces),
                edge_count=len(edge_use),boundary_edges=0,watertight=True,volume_mm3=volume,
                expected_volume_mm3=expected,units="mm")
