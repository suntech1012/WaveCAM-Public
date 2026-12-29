"""Expose source outline uncertainty without changing manufacturing artwork."""
from .dfm_company import Result,CANDIDATE
from .dfm_pad_edge import boundary_kind


def outline_evidence(snap):
    if snap.board.preview_only_reason or snap.outline is None or snap.profile is None:
        return None
    role,strict=boundary_kind(snap)
    l,b,r,t=snap.profile.bounds
    gaps=snap.outline_diagnostics.get("gaps",())
    area=snap.profile.area
    loops=len(snap.outline[0]);point=None
    if gaps:
        a,z,dist=max(gaps,key=lambda d:d[2]);point=((a[0]+z[0])/2,(a[1]+z[1])/2)
    else:
        point=(l,b)
    note=f"{role}；源中心线名义范围 {r-l:.4f}×{t-b:.4f} mm，{loops} 个闭合轮廓，名义材料面积 {area:.3f} mm²。"
    if gaps:
        note+=f"源端点虚拟连接 {len(gaps)} 处，最大 {dist:.5f} mm，定位在两个原端点的中点；未修改源Gerber，未确认真实生产边界。"
    elif strict:note+="源轮廓严格闭合；结构适用性与机械外形要求仍须核对。"
    else:note+="几何闭合不代表生产Profile来源已确认。"
    return Result(CANDIDATE if gaps else "已实测·待补证据",note,point,f"{r-l:.3f} × {t-b:.3f} mm；{len(gaps)} 处微缝","需同版确认的生产板框及外形图")
