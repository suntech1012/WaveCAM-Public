"""Local-only 3D board viewer. Reuses SOP Studio's projection and watertight mesh.

This is an optional read-only viewer; no changes to CAM export or current board.
Uses existing SOP source-bound static scenes for single and active panel references.
Automatic model matching and physical assembly approval remain separate.
"""
from base64 import b64encode
from dataclasses import replace
from hashlib import sha256
from math import hypot
from pathlib import Path
from tempfile import TemporaryDirectory
import json

from .viewer3d_geometry import board_geometry, job_thickness, manual_thickness

W,H=840,660
MAX_HTML=32*1024*1024

def png_views(board,solid,mask="green",finish="enig"):
    from PySide6.QtCore import QBuffer,QByteArray,QIODevice,QSize
    from PySide6.QtWidgets import QApplication
    from .canvas import GerberCanvas
    from .simulate import compose_image
    if QApplication.instance() is None:raise ValueError("3D 纹理需要 Qt 应用")
    # Copy visibility/cache ownership, not geometry: no live layer selection mutation.
    texture=replace(board,components=[],layers=[replace(l,visible=True,render_cache=None) for l in board.layers])
    canvas=GerberCanvas();canvas.resize(W,H);canvas.set_board(texture)
    canvas.set_view_mode("sim")
    views={};audits={};determinants=[]
    try:
        for side in ("top","bottom"):
            canvas.set_sim_side(side);canvas.set_mirrored(side=="bottom");canvas.fit()
            # Same WaveCAM renderer the SOP texture generation calls, sans HUD.
            image=compose_image(texture,canvas.renderer,QSize(W*2,H*2),
                canvas.scale*2,canvas.offset*2,mirrored=side=="bottom",side=side,
                simple=False,mask_preset=mask,finish_preset=finish)
            p,px,py=(canvas.to_screen(x,y) for x,y in ((0,0),(1,0),(0,1)))
            t=[p.x(),p.y(),px.x()-p.x(),px.y()-p.y(),py.x()-p.x(),py.y()-p.y()]
            ox,oy,ax,ay,bx,by=t
            det=ax*by-ay*bx
            if abs(det)<1e-8:raise ValueError("纹理坐标变换无效")
            worst=0.;n=0
            for h in solid["holes"]:
                for x,y in (h["start_mm"],h["end_mm"]):
                    u=ox+ax*x+bx*y;v=oy+ay*x+by*y
                    xx=((u-ox)*by-(v-oy)*bx)/det
                    yy=(-(u-ox)*ay+(v-oy)*ax)/det
                    worst=max(worst,hypot(x-xx,y-yy))
                    if not (0<=u<=W and 0<=v<=H):raise ValueError("孔槽超出纹理坐标")
                    n+=1
            if worst>1e-6:raise ValueError("纹理与孔槽坐标不一致")
            determinants.append(det)
            data=QByteArray();buf=QBuffer(data);buf.open(QIODevice.OpenModeFlag.WriteOnly)
            if not image.save(buf,"PNG"):raise ValueError("生成纹理失败")
            raw=bytes(data)
            if len(raw)<1000:raise ValueError("生成纹理不完整")
            digest=sha256(raw).hexdigest()
            views[side]=dict(image="data:image/png;base64,"+b64encode(raw).decode(),sha256=digest,transform=t)
            audits[side]=dict(sha256=digest,roundtrip_verified_points=n,max_roundtrip_error_mm=worst,determinant=det)
        if determinants[0]*determinants[1]>=0:raise ValueError("正反面镜像方向不一致")
        return views,audits
    finally:
        canvas.close()


def build_payload(source,thickness,result=None,*,mask="green",finish="enig"):
    solid=board_geometry(source,thickness,result);board=result.board if result else source
    views,audits=png_views(board,solid,mask,finish)
    return dict(schema="wavecam-sop-board-view/1",width=W,height=H,production_approved=False,
                board=solid,views=views,surface_textures=audits,models=[],smt_models=[],smt_assets={},
                anchors=[],draft={"steps":[]})


def render_html(payload):
    if payload.get("production_approved") is not False or payload["board"].get("production_approved") is not False:
        raise ValueError("仅支持名义工程参考")
    # Geometry payload remains full audit evidence; HTML only needs surface rings and holes,
    # because the SOP renderer draws watertight extrusion surfaces, not indexed mesh triangles.
    solid=dict(payload["board"])
    mesh=dict(solid["solid_mesh"]);mesh.pop("vertices");mesh.pop("triangles")
    solid["solid_mesh"]=mesh
    view=dict(payload,board=solid)
    data=json.dumps(view,ensure_ascii=False,separators=(",",":"),allow_nan=False).replace("<","\\u003c")
    template=(Path(__file__).parent/"assets"/"wavecam_3d.html").read_text("utf8")
    if template.count("/*__PAYLOAD__*/")!=1:raise ValueError("3D模板不完整")
    html=template.replace("/*__PAYLOAD__*/",data)
    if len(html.encode("utf8"))>MAX_HTML:raise ValueError("3D预览过大，请缩小阵列")
    return html


def prepare_html(source,thickness,result=None,**style):
    return render_html(build_payload(source,thickness,result,**style))


def show_viewer(parent,source,result=None,*,mask="green",finish="enig"):
    from PySide6.QtCore import QUrl,Qt
    from PySide6.QtWidgets import QDialog,QVBoxLayout,QMessageBox,QApplication,QInputDialog,QFileDialog,QPushButton,QHBoxLayout,QLabel,QWidget
    if not source.layers:
        QMessageBox.information(parent,"3D 仿真","请先打开 Gerber 工程。")
        return
    try:
        from PySide6.QtWebEngineWidgets import QWebEngineView
        from PySide6.QtWebEngineCore import QWebEngineProfile,QWebEnginePage,QWebEngineSettings,QWebEngineUrlRequestInterceptor
    except ImportError:
        QMessageBox.warning(parent,"3D 仿真","本地安装未包含 Qt WebEngine，3D暂不可用；原2D功能不受影响。")
        return
    try:
        t=job_thickness(source)
        if t is None:
            value,ok=QInputDialog.getDouble(parent,"板厚参考","未找到完整同版 Gerber Job。请输入参考板厚（mm，不代表实际测量）",1.6,.01,19.99,2)
            if not ok:return
            t=manual_thickness(source,value)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            payload=build_payload(source,t,result,mask=mask,finish=finish)
            html=render_html(payload)
        finally:QApplication.restoreOverrideCursor()
    except (ValueError,OSError,KeyError,ImportError,TypeError) as exc:
        QMessageBox.warning(parent,"3D 仿真暂不可用",str(exc)+"\n原2D查看仍可使用。")
        return
    # Per-dialog ephemeral profile. Only the newly generated document and its
    # inline data are allowed; no network, arbitrary navigation or local file reads.
    with TemporaryDirectory(prefix="wavecam_3d_") as folder:
        path=Path(folder)/"view.html";path.write_text(html,encoding="utf8")
        allowed=QUrl.fromLocalFile(str(path.resolve()))
        class Interceptor(QWebEngineUrlRequestInterceptor):
            def interceptRequest(self,info):
                url=info.requestUrl()
                if url!=allowed and url.scheme()!="data":info.block(True)
        class Page(QWebEnginePage):
            def acceptNavigationRequest(self,url,typ,main):
                return url==allowed if main else False
        dialog=QDialog(parent);dialog.setWindowTitle("WaveCAM · 拼板 3D 仿真" if result else "WaveCAM · 3D 仿真")
        dialog.resize(1100,750);layout=QVBoxLayout(dialog);layout.setContentsMargins(0,0,0,0)
        web=QWebEngineView(dialog)
        profile=QWebEngineProfile(dialog);interceptor=Interceptor(profile)
        profile.setUrlRequestInterceptor(interceptor)
        profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
        page=Page(profile,web);web.setPage(page)
        for a in (QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls,
                  QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls,
                  QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows,
                  QWebEngineSettings.WebAttribute.PluginsEnabled):
            page.settings().setAttribute(a,False)
        web.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        page.loadFinished.connect(lambda ok: None if ok else QMessageBox.warning(dialog,"3D 仿真","本地离线3D页面加载失败"))
        tool_row=QWidget(dialog);tool_row.setFixedHeight(44)
        tools=QHBoxLayout(tool_row);tools.setContentsMargins(8,4,8,4)
        load_btn=QPushButton("载入 SOP 装配参考")
        load_btn.setToolTip("选择本地 SOP 模型交换包（包含同版三源哈希和静态网格）")
        clear_btn=QPushButton("仅裸板")
        clear_btn.setEnabled(False)
        state=QLabel("当前：裸板")
        tools.addWidget(load_btn);tools.addWidget(clear_btn);tools.addWidget(state,1)
        def show_payload(new):
            # Build the trusted viewer HTML before replacing the existing preview.
            candidate=render_html(new)
            path.write_text(candidate,encoding="utf8")
            web.reload()
        def choose_reference():
            name,_=QFileDialog.getOpenFileName(dialog,"载入 SOP 装配参考","","SOP 装配参考包 (*.wcsop);;所有文件 (*)")
            if not name:return
            try:
                from .viewer3d_assembly import bind_reference,bind_panel_reference
                QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
                try:
                    loaded=(bind_reference(payload,source,name) if result is None
                            else bind_panel_reference(payload,source,name,result))
                    show_payload(loaded)
                finally:QApplication.restoreOverrideCursor()
                label=f"当前：{loaded['reference_count']} 个静态参考模型（名义位置）"
                if result is not None:label+=f" · {loaded['reference_cells']} 单元"
                state.setText(label)
                clear_btn.setEnabled(True)
            except (ValueError,OSError,KeyError,TypeError,OverflowError) as exc:
                QMessageBox.warning(dialog,"装配参考未载入",str(exc))
            except Exception as exc:
                # zipfile.BadZipFile and malformed structured input never replace existing preview.
                QMessageBox.warning(dialog,"装配参考未载入","文件格式无法读取："+str(exc))
        if result is None:
            direct_btn = QPushButton("三源匹配…")
            direct_btn.setToolTip("用当前单板 Gerber、BOM 和坐标表核验本机模型")
            tools.insertWidget(0,direct_btn)
            def choose_direct():
                from .direct_dialog import DirectDialog
                review = DirectDialog(dialog,source,payload)
                try:
                    if review.exec() == QDialog.DialogCode.Accepted:
                        show_payload(review.loaded)
                        n = len(review.loaded.get("rc_static_refs", ()))
                        extra = f" · 含 {n} 个 R/C 示意" if n else ""
                        state.setText(f"当前：{review.loaded['reference_count']} 个三源静态参考{extra} · 未批准生产")
                        clear_btn.setEnabled(True)
                except Exception as exc:
                    QMessageBox.warning(dialog,"三源参考未载入",str(exc))
                finally:
                    review.deleteLater()
            direct_btn.clicked.connect(choose_direct)
        def clear_reference():
            show_payload(payload);state.setText("当前：裸板");clear_btn.setEnabled(False)
        load_btn.clicked.connect(choose_reference);clear_btn.clicked.connect(clear_reference)
        layout.addWidget(tool_row,0)
        layout.addWidget(web,1)
        web.load(allowed);dialog.exec()
        # Qt requires the page to die before its non-default profile. A nested
        # modal event loop does not guarantee deleteLater ordering; explicitly
        # delete the owned view/page first, then profile and dialog.
        from shiboken6 import delete
        web.stop()
        delete(web)
        delete(profile)
        delete(dialog)
