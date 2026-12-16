import os, subprocess, sys, tempfile, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src")); os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from editor_core import Project, classify, export_project, probe, waveform_peaks


class FakeDrop:
    """Simulated drag event carrying a real QMimeData."""
    def __init__(self, mime, pos=None):
        self._mime = mime; self._pos = pos; self.accepted = False
    def mimeData(self): return self._mime
    def position(self): return self._pos
    def acceptProposedAction(self): self.accepted = True
    def ignore(self): self.accepted = False


def main():
    assert classify("a.mp4") == "video" and classify("a.png") == "image" and classify("a.mp3") == "audio"
    tmp = Path(tempfile.mkdtemp())
    vid = tmp / "clip.mp4"; img = tmp / "pic.png"; mus = tmp / "song.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x568:rate=30:duration=4",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=4", "-c:v", "libx264",
                    "-preset", "ultrafast", "-c:a", "aac", "-shortest", "-y", str(vid)], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=orange:s=320x568:d=1",
                    "-frames:v", "1", "-y", str(img)], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=880:duration=3",
                    "-y", str(mus)], check=True)
    p = Project("Editor", 640, 360)
    for f in (vid, img, mus):
        p.add_source(str(f))
    assert len(p.sources["video"]) == len(p.sources["image"]) == len(p.sources["audio"]) == 1
    made = p.add_clip(str(vid), 0)
    assert len(made) == 2 and {c.kind for c in made} == {"video", "audio"}  # linked
    p.add_clip(str(img), 2, "V2"); p.add_clip(str(mus), 1, "A2")
    assert p.top_visual_at(2.5).kind == "image"  # upper track on top
    v = [c for c in p.clips if c.kind == "video"][0]
    a = [c for c in p.clips if c.group == v.group and c.kind == "audio"][0]
    assert a.track == "A1"
    p.move_group(v, 10.0, "V2")  # linked horizontal only
    assert v.start == a.start == 10.0 and v.track == "V2" and a.track == "A1", (v, a)
    p.move_group(a, 12.0, "A3")  # audio channel change leaves video channel
    assert v.start == a.start == 12.0 and a.track == "A3" and v.track == "V2"
    p.move_group(v, 0.0, "V1")
    # overlap not allowed: second video dropped onto first snaps adjacent
    p3 = Project("Editor", 640, 360)
    m1 = p3.add_clip(str(vid), 0, "V1"); m2 = p3.add_clip(str(vid), 1, "V1")
    assert m2[0].start >= m1[0].end - 1e-6, (m1[0].start, m2[0].start)
    # lock: nothing moves or enters
    p3.track("V1").locked = True
    assert p3.move_group(m1[0], 20.0, "V2") is False and m1[0].start == 0
    m3 = p3.add_clip(str(img), 30, "V1")
    assert m3[0].track != "V1"
    assert p3.delete_group(m1[0]) is False
    # visibility/mute + transform fields + rename/replace
    p3.track("V1").locked = False; p3.track("V1").visible = False
    assert p3.top_visual_at(1.0) is None or p3.top_visual_at(1.0).track != "V1"
    v.scale_x = 50; v.rotation = 30; v.opacity = 60; v.flip_h = True
    a.gain_db = -6; v.display_name = "Hero"
    assert v.name == "Hero"
    p.rename_source(str(vid), "Main Clip")
    assert p.source_display(str(vid)) == "Main Clip" and v.name == "Hero"
    peaks = waveform_peaks(str(vid)); assert peaks and max(peaks) > 0.1
    left_group = v.group
    made_split = p.split_at(2.0, group=v.group)
    assert made_split and all(c.group != left_group for c in made_split)  # separate pairs
    assert len([c for c in p.clips if c.group == left_group]) == 2
    # trim / ripple / ripple-delete / Q-W (Premiere)
    pt = Project("Editor", 1920, 1080)
    a1 = pt.add_clip(str(vid), 0, "V1"); a2 = pt.add_clip(str(vid), 4, "V1")
    assert pt.trim_group(a1[0], "end", 3.0) == -1.0 and a2[0].start == 4  # gap
    assert pt.trim_group(a1[0], "end", 2.0, ripple=True) == -1.0 and a2[0].start == 3
    assert pt.trim_group(a2[0], "start", 3.5, ripple=True) == 0.5
    assert a2[0].start == 3 and a2[0].source_in == 0.5
    pt.ripple_trim_to_playhead(a2[0], "end", 5.0); assert a2[0].end == 5.0
    assert pt.ripple_delete_group(a1[0]) and a2[0].start == 1.0  # gap closed
    pt.set_canvas(1080, 1920); assert (pt.width, pt.height) == (1080, 1920)
    pt.background = "#808080"
    assert pt.visuals_at(1.5) and pt.visuals_at(1.5)[-1] is a2[0]
    dup = p.duplicate_group(v, 8.0); assert dup and dup[0].start == 8.0
    f = tmp / "proj.json"; p.save(f); q = Project.load(f)
    assert len(q.clips) == len(p.clips) and q.width == 640
    assert q.source_display(str(vid)) == "Main Clip"
    p2 = Project("Editor", 640, 360); mm = p2.add_clip(str(vid), 0); p2.add_clip(str(img), 2, "V2")
    mm[0].scale_x = mm[0].scale_y = 50; mm[0].rotation = 15; mm[0].opacity = 80
    [c for c in mm if c.kind == "audio"][0].gain_db = -6
    out = tmp / "out.mp4"; export_project(p2, out, crf=28, thumbnail_text="HOOK", thumbnail_seconds=0.1)
    info = probe(out); assert info["has_audio"] and abs(info["duration"] - 7) < 0.6, info
    print("core OK", info)

    from PySide6.QtWidgets import QApplication, QPushButton, QSplitter, QListView
    from PySide6.QtCore import QEvent, Qt, QMimeData, QUrl, QPointF
    from PySide6.QtGui import QKeyEvent, QWheelEvent
    from PySide6.QtCore import QPoint
    app = QApplication([])
    import app as gui
    w = gui.Main(); w.show(); app.processEvents()
    assert w.windowTitle().startswith("Drift Fork Type D"), w.windowTitle()
    assert w.stack.currentIndex() == 0  # Drift-style startup screen first
    w.new_project(0); app.processEvents(); assert w.stack.currentIndex() == 1
    assert w.tabs.count() == 5
    assert [w.tabs.tabText(i) for i in range(5)] == ["Videos", "Images", "Music", "Templates", "Library"]
    lib = w.tabs.widget(4); assert [lib.tabText(i) for i in range(3)] == ["PNGtuber", "Image", "Music"]
    # no Add to Timeline button anywhere
    assert not any(b.text() == "Add to Timeline" for b in w.findChildren(QPushButton))
    # thumbnail grid + scrollbar + slider
    lst = w.lists["video"]
    assert lst.viewMode() == QListView.IconMode
    assert lst.verticalScrollBarPolicy() == Qt.ScrollBarAsNeeded
    assert lst.horizontalScrollBarPolicy() == Qt.ScrollBarAlwaysOff
    w.thumb_slider.setValue(160); app.processEvents()
    assert lst.iconSize().width() == 160 and lst.gridSize().width() == 178
    w.thumb_slider.setValue(110)
    # Properties split upper/lower, upper = source preview
    assert isinstance(w.source_preview, gui.SourcePreview)
    splitters = w.findChildren(QSplitter)
    assert any(s.orientation() == Qt.Vertical and s.count() == 2 for s in splitters)
    assert any(s.orientation() == Qt.Horizontal and s.count() == 3 for s in splitters)
    # tools at side of timeline, icon-only, 2s hover name
    assert w.tool_select.tool_name == "Select / Drag Tool"
    assert w.tool_select._timer.interval() == 2000
    assert w.tool_select.width() == 40

    def wait_for(cond, timeout=10):
        t0 = time.time()
        while time.time() - t0 < timeout:
            app.processEvents(); time.sleep(0.02)
            if cond():
                return True
        return False

    # --- simulated drag-and-drop IMPORT onto source list (the V0.01 bug)
    mime = QMimeData(); mime.setUrls([QUrl.fromLocalFile(str(vid)),
                                      QUrl.fromLocalFile(str(img)),
                                      QUrl.fromLocalFile(str(mus))])
    ev = FakeDrop(mime); lst.dragEnterEvent(ev); assert ev.accepted
    ev = FakeDrop(mime); lst.dragMoveEvent(ev); assert ev.accepted, "dragMove must accept"
    ev = FakeDrop(mime); lst.dropEvent(ev); assert ev.accepted
    app.processEvents()
    assert w.lists["video"].count() == w.lists["image"].count() == w.lists["audio"].count() == 1
    # thumbnail item: icon + name below (grid)
    item = w.lists["video"].item(0)
    assert item.text() == "clip.mp4" and not item.icon().isNull()
    # selecting source shows it in upper Properties preview
    w.lists["image"].setCurrentRow(0); app.processEvents()
    assert w.source_preview.path == str(img) and w.source_preview.kind == "image"
    w.lists["video"].setCurrentRow(0); app.processEvents()
    assert w.source_preview.kind == "video"

    # --- simulated drag source thumbnail -> timeline (linked V+A)
    src_mime = w.lists["video"].make_mime([w.lists["video"].item(0)])
    assert gui.paths_from_mime(src_mime) == [str(vid)]
    ys = w.timeline.track_y()
    drop_pos = QPointF(w.timeline.x_of(0) + 2, ys["V1"][0] + 10)
    ev = FakeDrop(src_mime, drop_pos); w.timeline.dragEnterEvent(ev); assert ev.accepted
    ev = FakeDrop(src_mime, drop_pos); w.timeline.dragMoveEvent(ev); assert ev.accepted
    ev = FakeDrop(src_mime, drop_pos); w.timeline.dropEvent(ev); assert ev.accepted
    assert wait_for(lambda: len(w.project.clips) == 2), w.project.clips
    assert {c.kind for c in w.project.clips} == {"video", "audio"}  # linked
    # drop above top video track creates a new track
    n_tracks = len(w.project.tracks)
    img_mime = w.lists["image"].make_mime([w.lists["image"].item(0)])
    ev = FakeDrop(img_mime, QPointF(w.timeline.x_of(6), 2))
    w.timeline.dropEvent(ev)
    assert wait_for(lambda: len(w.project.tracks) == n_tracks + 1)
    assert w.project.tracks[0].id == "V4"
    # drop music onto audio track
    mus_mime = w.lists["audio"].make_mime([w.lists["audio"].item(0)])
    ys = w.timeline.track_y()
    ev = FakeDrop(mus_mime, QPointF(w.timeline.x_of(8), ys["A2"][0] + 10))
    w.timeline.dropEvent(ev)
    assert wait_for(lambda: any(c.kind == "audio" and c.track == "A2"
                                for c in w.project.clips))

    # copy/paste
    w.timeline.selected = [c for c in w.project.clips if c.kind == "video"][0]
    n = len(w.project.clips)
    w.timeline.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_C, Qt.ControlModifier))
    w.project.playhead = 20
    w.timeline.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_V, Qt.ControlModifier))
    assert len(w.project.clips) == n + 2
    # playhead arrows (frame step, Shift = 1s)
    w.set_playhead(5.0)
    w.timeline.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Right, Qt.NoModifier))
    assert abs(w.project.playhead - (5.0 + 1 / 30)) < 1e-6, w.project.playhead
    w.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Left, Qt.ShiftModifier))
    assert abs(w.project.playhead - (5.0 + 1 / 30 - 1.0)) < 1e-6
    # scroll timeline left/right
    assert w.timeline.scroll == 0
    we = QWheelEvent(QPointF(400, 100), QPointF(400, 100), QPoint(0, 0),
                     QPoint(0, -240), Qt.NoButton, Qt.NoModifier,
                     Qt.NoScrollPhase, False)
    w.timeline.wheelEvent(we)
    assert w.timeline.scroll == 4.0, w.timeline.scroll
    assert w.timeline.t_of(w.timeline.x_of(10)) == 10.0
    w.timeline.scroll = 0; w.sync_timeline_scroll()
    # cut tool + track resize/reset
    w.set_tool("cut"); assert w.timeline.tool == "cut" and w.tool_cut.isChecked()
    w.set_tool("select")
    w.project.tracks[0].height = 90; w.reset_tracks()
    assert all(t.height == 52 for t in w.project.tracks)
    # track colours are dark orange / dark purple in paint code
    src = (ROOT / "src" / "app.py").read_text()
    assert "#7A3E0A" in src and "#3B2566" in src and "Add to Timeline" not in src
    # --- V0.03: properties, transform, lock toggle, middle pan, waveform
    vclip = [c for c in w.project.clips if c.kind == "video"][0]
    w.timeline.select(vclip); app.processEvents()
    assert w.properties.mode == "visual"
    w.properties.scale_x.setValue(50); app.processEvents()
    assert vclip.scale_x == 50 and vclip.scale_y == 50  # ratio chain on
    w.properties._reset(); assert vclip.scale_x == 100
    assert w.enter_transform(vclip)
    assert w.preview.overlay.clip is vclip
    # corner drag proportional by default, Shift free
    ov = w.preview.overlay; ov.resize(w.preview.size()); app.processEvents()
    hs = ov.handles()
    from PySide6.QtGui import QMouseEvent
    def mev(etype, pos, btn=Qt.LeftButton, mods=Qt.NoModifier):
        return QMouseEvent(etype, QPointF(pos), btn, btn, mods)
    ov.mousePressEvent(mev(QEvent.MouseButtonPress, hs[4]))
    ov.mouseMoveEvent(mev(QEvent.MouseMove, hs[4] + QPointF(60, 0)))
    ov.mouseReleaseEvent(mev(QEvent.MouseButtonRelease, hs[4] + QPointF(60, 0)))
    assert abs(vclip.scale_x - vclip.scale_y) < 0.01 and vclip.scale_x > 100, (vclip.scale_x, vclip.scale_y)
    sx = vclip.scale_x
    hs = ov.handles()
    ov.mousePressEvent(mev(QEvent.MouseButtonPress, hs[4], mods=Qt.ShiftModifier))
    ov.mouseMoveEvent(mev(QEvent.MouseMove, hs[4] + QPointF(60, 0), mods=Qt.ShiftModifier))
    ov.mouseReleaseEvent(mev(QEvent.MouseButtonRelease, hs[4] + QPointF(60, 0)))
    assert vclip.scale_x > sx and abs(vclip.scale_y - sx) < 0.01, (vclip.scale_x, vclip.scale_y)
    # Space exits transform, does not start playback
    w.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Space, Qt.NoModifier))
    assert w.preview.overlay.clip is None and not w.playing
    # Ctrl+T re-enters, Enter exits; Esc reverts
    w.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_T, Qt.ControlModifier))
    assert w.preview.overlay.clip is vclip
    vclip.rotation = 45
    w.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
    assert w.preview.overlay.clip is None and vclip.rotation == 0
    # audio properties dB
    aclip = [c for c in w.project.clips if c.kind == "audio"][0]
    w.timeline.select(aclip); app.processEvents()
    assert w.properties.mode == "audio"
    w.properties.gain.setValue(-6); assert aclip.gain_db == -6
    # source properties rename
    w.preview_source(str(vid)); app.processEvents()
    assert w.properties.mode == "source"
    w.properties.src_name.setText("Renamed Source"); w.properties._rename_source()
    assert w.project.source_display(str(vid)) == "Renamed Source"
    # lock toggle click in track header
    ys = w.timeline.track_y(); y, h = ys["V1"]
    trk = w.project.track("V1"); before = trk.locked
    w.timeline.mousePressEvent(mev(QEvent.MouseButtonPress, QPointF(44, y + 10)))
    assert trk.locked != before
    w.timeline.mousePressEvent(mev(QEvent.MouseButtonPress, QPointF(44, y + 10)))
    assert trk.locked == before
    # middle-click pan
    w.timeline.scroll = 5.0
    w.timeline.mousePressEvent(mev(QEvent.MouseButtonPress, QPointF(400, 100), btn=Qt.MiddleButton))
    w.timeline.mouseMoveEvent(mev(QEvent.MouseMove, QPointF(340, 100), btn=Qt.MiddleButton))
    assert w.timeline.scroll > 5.0, w.timeline.scroll
    w.timeline.mouseReleaseEvent(mev(QEvent.MouseButtonRelease, QPointF(340, 100), btn=Qt.MiddleButton))
    # waveform + first-frame thumb caches fill async
    assert wait_for(lambda: bool(w._wave_cache.get(str(vid))), timeout=15)
    assert w.clip_thumb_pixmap(vclip) is not None
    # only 1 new channel per drag (state flag)
    ntr = len(w.project.tracks)
    w.timeline._drag = {"mode": "clip", "clip": vclip, "grab": 0, "created_track": None}
    for i in range(3):
        w.timeline.mouseMoveEvent(mev(QEvent.MouseMove, QPointF(w.timeline.x_of(vclip.start), -50 - i * 60)))
    assert len(w.project.tracks) == ntr + 1, len(w.project.tracks)
    w.timeline._drag = None
    # V0.05 canvas / preview zoom / backing / scrub / keys / edge trim
    assert w.canvas_combo.currentText().startswith("Horizontal 1920")
    w.canvas_combo.setCurrentIndex(1); app.processEvents()
    assert (w.project.width, w.project.height) == (1080, 1920)
    w.canvas_combo.setCurrentIndex(0); app.processEvents()
    assert (w.project.width, w.project.height) == (1920, 1080)
    w.preview_zoom.setCurrentText("50%"); app.processEvents()
    fr_fit = w.preview.frame_rect()
    w.preview_zoom.setCurrentText("Fit"); app.processEvents()
    assert fr_fit.width() < w.preview.frame_rect().width()
    w.backing_combo.setCurrentText("Grey"); app.processEvents()
    assert w.preview.backing == "Grey" and w.project.background == "#808080"
    w.backing_combo.setCurrentText("Black")
    # numeric scrub drag on rotation
    w.timeline.select(vclip); app.processEvents()
    rot = w.properties.rotation; rot.setValue(0)
    rot.mousePressEvent(mev(QEvent.MouseButtonPress, QPointF(30, 10)))
    rot.mouseMoveEvent(mev(QEvent.MouseMove, QPointF(70, 10)))
    rot.mouseReleaseEvent(mev(QEvent.MouseButtonRelease, QPointF(70, 10)))
    assert rot.value() == 20.0 and vclip.rotation == 20.0, rot.value()
    rot.setValue(0)
    # tool keys V/C/B + Ctrl+K + Shift+Delete ripple
    w.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_C, Qt.NoModifier))
    assert w.timeline.tool == "cut"
    w.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_B, Qt.NoModifier))
    assert w.timeline.tool == "ripple" and w.tool_ripple.isChecked()
    w.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_V, Qt.NoModifier))
    assert w.timeline.tool == "select"
    assert not w.preview.show_mpv and not w.preview.mpv.isVisible()
    # undo/redo 15 actions
    nclips = len(w.project.clips)
    w.timeline.selected = [c for c in w.project.clips if c.kind == "video"][0]
    w.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Delete, Qt.NoModifier))
    assert len(w.project.clips) == nclips - 2
    w.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Z, Qt.ControlModifier))
    assert len(w.project.clips) == nclips, len(w.project.clips)
    w.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_Z,
                              Qt.ControlModifier | Qt.ShiftModifier))
    assert len(w.project.clips) == nclips - 2
    assert w.undo_action() and len(w.project.clips) == nclips
    assert len(w._undo_stack) <= 15 and len(w._redo_stack) <= 15
    shot = ROOT / "build" / "gui-shot-driftfork.png"; shot.parent.mkdir(exist_ok=True)
    w.grab().save(str(shot)); print("gui OK", shot, shot.stat().st_size)
    # Drift Fork: .driftfork bundle + .driftproj folder round-trip, menu actions
    bundle = tmp / "test.driftfork"; w.project.save(bundle)
    import json as _j; d = _j.loads(bundle.read_text())
    assert d["format"] == "drift-fork" and any(t["clips"] and t["clips"][0]["timelineStartUs"] >= 0 for t in d["tracks"])
    p3 = Project.load(bundle); assert len(p3.clips) == len(w.project.clips)
    folder = tmp / "test.driftproj"; w.project.save(folder)
    assert (folder / "project.json").is_file() and (folder / "bin.json").is_file()
    assert list((folder / "timeline" / "tracks").glob("*.json"))
    p4 = Project.load(folder); assert len(p4.clips) == len(w.project.clips)
    vc = [c for c in w.project.clips if c.kind == "video"][0]
    n = len(w.project.clips); w.menu_duplicate(vc); assert len(w.project.clips) == n + 2
    w.menu_delete(w.timeline.selected, False); assert len(w.project.clips) == n
    w.show_start(); assert w.stack.currentIndex() == 0
    print("drift-fork OK")
    print("ALL OK")


if __name__ == "__main__":
    main()
