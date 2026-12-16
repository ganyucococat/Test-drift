import os, subprocess, sys, tempfile, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "minimal")
from editor_core import Project, export_project, probe, build_filtergraph

def make_vid(path, color="red", dur=6, size="640x360", freq=440):
    subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i",
        f"color=c={color}:s={size}:r=30:d={dur}","-f","lavfi","-i",
        f"sine=frequency={freq}:duration={dur}","-c:v","libx264","-preset",
        "ultrafast","-c:a","aac","-shortest","-y",str(path)],check=True)

def main():
    tmp = Path(tempfile.mkdtemp())
    v1, v2 = tmp/"a.mp4", tmp/"b.mp4"
    make_vid(v1,"red"); make_vid(v2,"blue",freq=880)
    # core: rate stretch
    p = Project("t",640,360)
    m = p.add_clip(str(v1),0,"V1"); p.add_clip(str(v2),6,"V1")
    assert p.rate_stretch_group(m[0],3.0) == -3.0
    assert abs(m[0].speed-2.0)<1e-6 and m[0].duration==3.0
    nxt=[c for c in p.clips if c.path==str(v2) and c.kind=="video"][0]
    assert nxt.start==3.0, nxt.start  # downstream ripple-closed
    out=tmp/"speed.mp4"; export_project(p,out,crf=28)
    info=probe(out); assert abs(info["duration"]-9)<0.6, info
    # shared graph: preview size differs, same structure
    inputs,graph,cur,aud = build_filtergraph(p,320,180,30,0.0,9.0)
    assert "overlay" in graph and aud=="[aout]"
    print("core v002 OK", info["duration"])

    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import QEvent, Qt, QPointF
    from PySide6.QtGui import QMouseEvent, QKeyEvent
    app = QApplication([])
    import app as gui
    w = gui.Main(); w.resize(1500,900); w.show(); app.processEvents()
    w.new_project(0); app.processEvents()
    assert gui.ENGINE in ("A","B")
    # middle bar: arrow extreme left, icons left, drag resizes halves
    assert w.middle_bar.arrow.x() < 10
    assert [b.tool_name for b in w.middle_bar.buttons.values()] == [
        "Undo (Ctrl+Z)","Redo (Ctrl+Shift+Z)","Delete","Freeze frame",
        "Duplicate","Transform layer"]
    sizes0 = w.main_split.sizes(); w.resize_halves(60); app.processEvents()
    sizes1 = w.main_split.sizes()
    assert sizes1[0] > sizes0[0] and sizes1[2] < sizes0[2], (sizes0,sizes1)
    w.resize_halves(-60)
    # left bar select/cut/rate
    assert w.tool_select.tool_name.startswith("Select")
    assert w.tool_cut.tool_name.startswith("Razor")
    assert w.tool_rate.tool_name.startswith("Rate Stretch")
    w.set_tool("cut"); assert w.timeline.cursor().shape() == Qt.BitmapCursor
    w.set_tool("rate"); assert w.timeline.tool=="rate" and w.tool_rate.isChecked()
    w.set_tool("select")
    # source preview fills + draggable border
    assert w.source_preview.stack.minimumHeight() >= 200
    assert w.prop_split.handleWidth() >= 8
    assert not w.prop_split.childrenCollapsible()
    # build timeline: two overlapping visuals
    w.project.add_clip(str(v1),0,"V1"); w.project.add_clip(str(v2),1,"V2")
    w.refresh(); app.processEvents()
    top = w.project.top_visual_at(2.0); assert top.path==str(v2)
    top.scale_x=top.scale_y=50
    # freeze frame
    w.set_playhead(2.0); n=len(w.project.clips)
    w.freeze_frame(); app.processEvents()
    assert len(w.project.clips)==n+1
    fr=[c for c in w.project.clips if c.name.startswith("Freeze")][0]
    assert fr.kind=="image" and fr.duration==2.0
    w.undo_action(); assert len(w.project.clips)==n
    top = w.project.top_visual_at(2.0)  # undo restores fresh clip objects
    # transform: double-click exit + each click-release = 1 undo (15 cap)
    w.timeline.select(top); assert w.enter_transform(top)
    ov=w.preview.overlay; ov.resize(w.preview.size()); app.processEvents()
    def mev(t,pos,btn=Qt.LeftButton,mods=Qt.NoModifier):
        return QMouseEvent(t,QPointF(pos),btn,btn,mods)
    undo0=len(w._undo_stack); sx0=top.scale_x
    hs=ov.handles()
    ov.mousePressEvent(mev(QEvent.MouseButtonPress,hs[4]))
    ov.mouseMoveEvent(mev(QEvent.MouseMove,hs[4]+QPointF(40,0)))
    ov.mouseReleaseEvent(mev(QEvent.MouseButtonRelease,hs[4]+QPointF(40,0)))
    assert len(w._undo_stack)==undo0+1, (undo0,len(w._undo_stack))
    sx1=top.scale_x; assert sx1!=sx0
    hs=ov.handles()
    ov.mousePressEvent(mev(QEvent.MouseButtonPress,hs[4]))
    ov.mouseMoveEvent(mev(QEvent.MouseMove,hs[4]+QPointF(40,0)))
    ov.mouseReleaseEvent(mev(QEvent.MouseButtonRelease,hs[4]+QPointF(40,0)))
    assert len(w._undo_stack)==undo0+2
    def cur_scale():
        return w.project.top_visual_at(2.0).scale_x
    assert w.undo_action(); assert abs(cur_scale()-sx1)<0.01, (cur_scale(),sx1)
    assert w.undo_action(); assert abs(cur_scale()-sx0)<0.01, (cur_scale(),sx0)
    assert w.redo_action(); assert abs(cur_scale()-sx1)<0.01
    # double-click exits transform
    top = ov.clip
    assert ov.clip is top
    ov.mouseDoubleClickEvent(mev(QEvent.MouseButtonDblClick,QPointF(50,50)))
    assert ov.clip is None
    # transform layer moves all layers together
    w.set_playhead(2.0); top=w.project.top_visual_at(2.0); w.timeline.select(top)
    lower=[c for c in w.project.visuals_at(2.0) if c.id!=top.id][0]
    lx,ly=lower.pos_x,lower.pos_y
    w.toggle_transform_layer(); assert w._transform_layer
    ov.resize(w.preview.size()); app.processEvents()
    centre=ov.handles()[0]+QPointF(60,40)  # inside layer approx
    # drag from layer centre
    from PySide6.QtCore import QPointF as PF
    cpos=PF(w.preview.width()/2,w.preview.height()/2)
    ov.mousePressEvent(mev(QEvent.MouseButtonPress,cpos))
    ov.mouseMoveEvent(mev(QEvent.MouseMove,cpos+PF(30,0)))
    ov.mouseReleaseEvent(mev(QEvent.MouseButtonRelease,cpos+PF(30,0)))
    assert lower.pos_x!=lx, (lower.pos_x,lx)
    w.exit_transform(commit=True); assert w._transform_layer is None
    # playback path: no per-frame ffmpeg extraction while playing
    w.set_playhead(1.5); app.processEvents(); time.sleep(0.3); app.processEvents()
    keys_before=dict(getattr(w,"_poster_keys",{}))
    t0=time.time(); cpu0=time.process_time()
    w.toggle_play()
    for _ in range(20):
        app.processEvents(); time.sleep(0.05); w.tick()
    wall=time.time()-t0; cpu=time.process_time()-cpu0
    assert w.playing
    if gui.ENGINE=="A":
        assert getattr(w,"_poster_keys",{})==keys_before, "A extracted frames in playback"
        assert w.preview.show_mpv
    else:
        assert w.preview.show_b
        # wait for a compositor frame
        t_end=time.time()+10
        while w.preview.b_pixmap is None and time.time()<t_end:
            app.processEvents(); time.sleep(0.05)
        assert w.preview.b_pixmap is not None and not w.preview.b_pixmap.isNull()
    print(f"engine {gui.ENGINE} play wall={wall:.2f}s cpu={cpu:.2f}s")
    w.toggle_play(); app.processEvents()
    assert not w.playing and not w.preview.show_mpv
    shot=ROOT/"build"/f"gui-shot-v002-{gui.ENGINE.lower()}.png"
    w.grab().save(str(shot)); print("shot",shot,shot.stat().st_size)
    print("V002 OK engine",gui.ENGINE)

if __name__=="__main__":
    main()
