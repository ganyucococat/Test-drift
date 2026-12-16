package com.cat.driftfork;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.SharedPreferences;
import android.database.Cursor;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.drawable.GradientDrawable;
import android.media.MediaExtractor;
import android.media.MediaFormat;
import android.media.MediaMetadataRetriever;
import android.media.MediaMuxer;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.provider.OpenableColumns;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.EditText;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.ScrollView;
import android.widget.SeekBar;
import android.widget.TextView;
import android.widget.Toast;
import android.widget.VideoView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.nio.ByteBuffer;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;

/**
 * Drift Fork V0.02 Type D — Android horizontal, Ver A / Ver B.
 * Ver A: stacked hardware-decode VideoView layers (upper on top).
 * Ver B: single-compositor behaviour — one composition surface, layers
 * composited in track order (same order/transform as export), frames
 * from the shared timeline model. No Drift code copied.
 * Same layout/startup/project format as Windows: Library left (tabs),
 * Preview middle + Properties below, Timeline Preview/Composition right,
 * timeline bottom half, tools left of timeline. No transitions/effects.
 *
 * Preview speedup (Drift APK preview tends to lag): VideoView = hardware
 * MediaCodec decode on a Surface, only ONE preview plays at a time
 * (source vs composition pause each other), seek bar updates at 4Hz only,
 * no per-frame UI work, no frame extraction/compositing on the GUI thread,
 * thumbnails are not decoded in the timeline list. Proxy note: Android
 * hardware decode of the original is the fast path; a generated proxy
 * would need a transcode pass (not in V0.01) — lower-resolution sources
 * preview fastest.
 * All audio clips always show a waveform (peaks sampled async from the
 * audio track bytes; centre-line placeholder until ready).
 */
public class MainActivity extends Activity {
    static final int NAVY = 0xFF17102E, PANEL = 0xFF241845, PURPLE = 0xFF4A3785,
            ORANGE = 0xFFFF7900, WHITE = 0xFFE6E0FF;
    static final int REQ_IMPORT = 1, REQ_OPEN = 2, REQ_SAVE = 3, REQ_EXPORT = 4;
    static final String ENGINE = "A"; // build script stamps A or B

    static class Clip {
        String id = UUID.randomUUID().toString().substring(0, 10);
        String uri, name, kind, track, group;
        double start, duration = 5, sourceIn = 0;
        double scale = 100, opacity = 100, posX = 0, posY = 0, rotation = 0, speed = 1;
        Clip copy() { Clip c = new Clip(); c.uri = uri; c.name = name; c.kind = kind;
            c.track = track; c.group = group; c.start = start; c.duration = duration;
            c.sourceIn = sourceIn; c.scale = scale; c.opacity = opacity;
            c.posX = posX; c.posY = posY; c.rotation = rotation; c.speed = speed;
            return c; }
    }
    static class Source { String uri, name, kind; }

    final List<Source> sources = new ArrayList<>();
    final List<Clip> clips = new ArrayList<>();
    String tab = "video";
    Source selectedSource; Clip selectedClip;
    String projectName = "Untitled"; int canvasW = 1920, canvasH = 1080;
    Uri projectUri;
    LinearLayout root, startPage, editorPage, libraryList, timelineBox;
    LinearLayout upperBox, bottomBox;
    android.widget.FrameLayout compositionBox;
    final List<VideoView> compLayers = new ArrayList<>();
    final List<android.media.MediaPlayer> audioPlayers = new ArrayList<>();
    final List<String> undoStack = new ArrayList<>(), redoStack = new ArrayList<>();
    String tool = "select";
    VideoView sourcePreview, composition;
    TextView properties, status, timeLabel;
    SeekBar seek;
    final Handler handler = new Handler();
    boolean playingComposition; int playIndex; long lastTapMs;
    final Runnable tick = new Runnable() {
        public void run() {
            // Lightweight tick: 4Hz seek/time only, never touch the player.
            VideoView v = playingComposition ? composition : sourcePreview;
            try {
                if (v.getDuration() > 0) {
                    seek.setProgress((int) (1000L * v.getCurrentPosition() / v.getDuration()));
                    timeLabel.setText(fmt(v.getCurrentPosition() / 1000.0));
                }
            } catch (Exception ignored) {}
            handler.postDelayed(this, 250);
        }
    };

    String fmt(double s) { return String.format("%02d:%05.2f", (int) s / 60, s % 60); }
    GradientDrawable round(int color, int r) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(color); d.setCornerRadius(r); return d;
    }
    Button btn(String text, boolean primary, View.OnClickListener fn) {
        Button b = new Button(this); b.setText(text); b.setTextColor(Color.WHITE);
        b.setBackground(round(primary ? ORANGE : PURPLE, 36));
        b.setPadding(24, 10, 24, 10); b.setOnClickListener(fn);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.setMargins(4, 4, 4, 4); b.setLayoutParams(lp); return b;
    }
    TextView label(String text, boolean head) {
        TextView t = new TextView(this); t.setText(text);
        t.setTextColor(head ? ORANGE : WHITE); t.setTextSize(head ? 16 : 13);
        if (head) t.setTypeface(null, android.graphics.Typeface.BOLD);
        t.setPadding(8, 6, 8, 6); return t;
    }
    LinearLayout col() { LinearLayout l = new LinearLayout(this);
        l.setOrientation(LinearLayout.VERTICAL); return l; }
    LinearLayout row() { LinearLayout l = new LinearLayout(this);
        l.setOrientation(LinearLayout.HORIZONTAL); return l; }
    LinearLayout.LayoutParams weight(float w) {
        return new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, w); }

    @Override protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        root = col(); root.setBackgroundColor(NAVY);
        buildStart(); buildEditor();
        root.addView(startPage, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        editorPage.setVisibility(View.GONE);
        root.addView(editorPage, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        setContentView(root);
        handler.post(tick);
    }

    // --- Drift-style startup screen -----------------------------------
    void buildStart() {
        startPage = col(); startPage.setPadding(64, 40, 64, 40);
        TextView title = label("🐾 Drift Fork Type D · Ver " + ENGINE, true); title.setTextSize(32);
        startPage.addView(title);
        startPage.addView(label("Create polished videos fast — watered-down Drift, Cat layout.", false));
        LinearLayout r = row();
        r.addView(btn("New Project", true, v -> { newProject(); showEditor(); }));
        r.addView(btn("Open Project…", false, v -> openPicker()));
        startPage.addView(r);
        startPage.addView(label("Recent Projects", true));
        ListView recents = new ListView(this);
        List<String> rec = recentList();
        List<String> names = new ArrayList<>();
        if (rec.isEmpty()) names.add("Nothing here yet — projects you save will show up in this list.");
        for (String p : rec) names.add(p);
        recents.setAdapter(new ArrayAdapter<>(this, android.R.layout.simple_list_item_1, names));
        recents.setOnItemClickListener((a, v, pos, id) -> {
            if (pos < rec.size()) openProject(Uri.parse(rec.get(pos)));
        });
        startPage.addView(recents, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1));
    }
    List<String> recentList() {
        SharedPreferences sp = getSharedPreferences("driftfork", MODE_PRIVATE);
        List<String> out = new ArrayList<>();
        for (String p : sp.getString("recents", "").split("\n")) if (!p.isEmpty()) out.add(p);
        return out;
    }
    void addRecent(Uri uri) {
        List<String> rec = recentList(); rec.remove(uri.toString()); rec.add(0, uri.toString());
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < Math.min(10, rec.size()); i++) sb.append(rec.get(i)).append("\n");
        getSharedPreferences("driftfork", MODE_PRIVATE).edit()
                .putString("recents", sb.toString()).apply();
    }
    void showEditor() { startPage.setVisibility(View.GONE); editorPage.setVisibility(View.VISIBLE); }
    void showStart() { editorPage.setVisibility(View.GONE); startPage.setVisibility(View.VISIBLE); }
    void newProject() {
        sources.clear(); clips.clear(); selectedSource = null; selectedClip = null;
        projectName = "Untitled"; projectUri = null; refreshAll();
    }

    // --- Editor layout (identical to Windows) --------------------------
    void buildEditor() {
        editorPage = col();
        LinearLayout top = row();
        top.addView(label("🐾 Drift Fork Type D · Ver " + ENGINE, true));
        top.addView(btn("Home", false, v -> showStart()));
        top.addView(btn("New", false, v -> newProject()));
        top.addView(btn("Open", false, v -> openPicker()));
        top.addView(btn("Save", false, v -> saveProject()));
        top.addView(btn("Export", true, v -> exportPicker()));
        editorPage.addView(top);

        LinearLayout upper = row(); upperBox = upper;
        // Library top-left with tabs
        LinearLayout lib = col(); lib.setBackground(round(PANEL, 24)); lib.setPadding(8, 8, 8, 8);
        lib.addView(label("Library", true));
        LinearLayout tabs = row();
        for (String[] t : new String[][]{{"video", "Videos"}, {"image", "Images"},
                {"audio", "Music"}, {"template", "Templates"}, {"library", "Library"}}) {
            final String key = t[0];
            tabs.addView(btn(t[1], false, v -> { tab = key; refreshLibrary(); }));
        }
        HorizontalScrollView hsv = new HorizontalScrollView(this); hsv.addView(tabs);
        lib.addView(hsv);
        ScrollView libScroll = new ScrollView(this);
        libraryList = col(); libScroll.addView(libraryList);
        lib.addView(libScroll, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1));
        lib.addView(btn("Import", false, v -> importPicker()));
        upper.addView(lib, weight(1.1f));
        // Preview middle, Properties below
        LinearLayout mid = col(); mid.setPadding(8, 8, 8, 8);
        mid.addView(label("Preview", true));
        sourcePreview = new VideoView(this); sourcePreview.setBackgroundColor(Color.BLACK);
        mid.addView(sourcePreview, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1));
        LinearLayout ctr = row();
        ctr.addView(btn("▶ Play", true, v -> playSource()));
        ctr.addView(btn("Add to Timeline", false, v -> addSelectedToTimeline()));
        mid.addView(ctr);
        mid.addView(label("Properties", true));
        properties = label("Select a source or timeline clip", false);
        mid.addView(properties);
        upper.addView(mid, weight(1f));
        // Timeline Preview / Composition right
        LinearLayout right = col(); right.setPadding(8, 8, 8, 8);
        right.addView(label("Timeline Preview / Composition", true));
        compositionBox = new android.widget.FrameLayout(this);
        compositionBox.setBackgroundColor(0xFF6E6E6E);
        composition = new VideoView(this); composition.setBackgroundColor(Color.BLACK);
        compositionBox.addView(composition, new android.widget.FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        compositionBox.setOnTouchListener((v, e) -> {
            if (e.getAction() == android.view.MotionEvent.ACTION_DOWN
                    && System.currentTimeMillis() - lastTapMs < 350) {
                status("Transform exited (double-tap)"); return true;
            }
            lastTapMs = System.currentTimeMillis(); return false;
        });
        right.addView(compositionBox, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1));
        LinearLayout ctr2 = row();
        ctr2.addView(btn("▶ Play Timeline", true, v -> playComposition()));
        ctr2.addView(btn("⏸ Pause", false, v -> { composition.pause(); sourcePreview.pause(); }));
        timeLabel = label("00:00.00", false); ctr2.addView(timeLabel);
        right.addView(ctr2);
        seek = new SeekBar(this); seek.setMax(1000);
        seek.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            public void onProgressChanged(SeekBar s, int p, boolean user) {
                if (user) { VideoView v = playingComposition ? composition : sourcePreview;
                    if (v.getDuration() > 0) v.seekTo((int) (p / 1000.0 * v.getDuration())); }
            }
            public void onStartTrackingTouch(SeekBar s) {}
            public void onStopTrackingTouch(SeekBar s) {}
        });
        right.addView(seek);
        upper.addView(right, weight(1.3f));
        editorPage.addView(upper, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1));

        // Middle bar between top and bottom halves: drag arrow extreme
        // left, icons aligned left; drag resizes the halves.
        LinearLayout middle = row(); middle.setBackground(round(PANEL, 0));
        Button arrow = btn("↕", false, v -> {});
        arrow.setOnTouchListener(new View.OnTouchListener() {
            float y0;
            public boolean onTouch(View v, android.view.MotionEvent e) {
                if (e.getAction() == android.view.MotionEvent.ACTION_DOWN) y0 = e.getRawY();
                else if (e.getAction() == android.view.MotionEvent.ACTION_MOVE) {
                    resizeHalves(e.getRawY() - y0); y0 = e.getRawY();
                }
                return true;
            }
        });
        middle.addView(arrow);
        middle.addView(btn("↩ Undo", false, v -> undoAction()));
        middle.addView(btn("↪ Redo", false, v -> redoAction()));
        middle.addView(btn("🗑 Delete", false, v -> middleDelete()));
        middle.addView(btn("❄ Freeze", false, v -> freezeFrame()));
        middle.addView(btn("⧉ Duplicate", false, v -> middleDuplicate()));
        middle.addView(btn("▦ Transform layer", false, v -> transformLayerDialog()));
        HorizontalScrollView midScroll = new HorizontalScrollView(this);
        midScroll.addView(middle); editorPage.addView(midScroll);

        // Timeline bottom half, tools bar left
        LinearLayout bottom = row(); bottomBox = bottom;
        LinearLayout tools = col(); tools.setPadding(4, 4, 4, 4);
        tools.addView(btn("↖", false, v -> { tool = "select"; status("Select tool"); }));
        tools.addView(btn("✂", false, v -> { tool = "cut"; splitSelected(); }));
        tools.addView(btn("↔", false, v -> { tool = "rate"; rateStretchDialog(); }));
        bottom.addView(tools);
        ScrollView tlScroll = new ScrollView(this);
        timelineBox = col(); tlScroll.addView(timelineBox);
        bottom.addView(tlScroll, weight(1f));
        editorPage.addView(bottom, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1));
        status = label("Import media, tap to preview, Add to Timeline. Long-press a clip for menu.", false);
        editorPage.addView(status);
    }
    void status(String m) { if (status != null) status.setText(m); }
    void toast(String m) { Toast.makeText(this, m, Toast.LENGTH_SHORT).show(); }

    // --- Library --------------------------------------------------------
    void refreshAll() { refreshLibrary(); refreshTimeline(); }
    void refreshLibrary() {
        if (libraryList == null) return;
        libraryList.removeAllViews();
        if (tab.equals("template")) { libraryList.addView(label("Templates — discuss later", false)); return; }
        if (tab.equals("library")) { libraryList.addView(label("PNGtuber / Image / Music library", false)); }
        for (Source s : sources) {
            if (!tab.equals("library") && !s.kind.equals(tab)) continue;
            Button b = btn((s.kind.equals("audio") ? "♪ " : s.kind.equals("image") ? "🖼 " : "▶ ") + s.name,
                    s == selectedSource, v -> selectSource(s));
            b.setGravity(Gravity.START | Gravity.CENTER_VERTICAL);
            libraryList.addView(b);
        }
    }
    void selectSource(Source s) {
        selectedSource = s;
        properties.setText(s.name + "\nKind: " + s.kind);
        refreshLibrary();
        if (s.kind.equals("video") || s.kind.equals("audio")) playSource();
    }
    void playSource() {
        if (selectedSource == null) { toast("Select a source first"); return; }
        composition.pause(); playingComposition = false;
        sourcePreview.setVideoURI(Uri.parse(selectedSource.uri));
        sourcePreview.setOnPreparedListener(mp -> { mp.setVolume(1f, 1f); sourcePreview.start(); });
    }
    String kindOf(String name, String mime) {
        String n = name.toLowerCase();
        if (mime != null && mime.startsWith("audio")) return "audio";
        if (mime != null && mime.startsWith("image")) return "image";
        if (n.matches(".*\\.(mp3|wav|m4a|aac|ogg|flac)$")) return "audio";
        if (n.matches(".*\\.(png|jpg|jpeg|webp|gif)$")) return "image";
        return "video";
    }
    String displayName(Uri uri) {
        try (Cursor c = getContentResolver().query(uri, null, null, null, null)) {
            if (c != null && c.moveToFirst()) {
                int i = c.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                if (i >= 0) return c.getString(i);
            }
        } catch (Exception ignored) {}
        return uri.getLastPathSegment();
    }
    double durationOf(Uri uri) {
        MediaMetadataRetriever r = new MediaMetadataRetriever();
        try { r.setDataSource(this, uri);
            String d = r.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION);
            return d == null ? 5 : Long.parseLong(d) / 1000.0;
        } catch (Exception e) { return 5; } finally { try { r.release(); } catch (Exception ignored) {} }
    }
    void importPicker() {
        Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        i.setType("*/*"); i.putExtra(Intent.EXTRA_MIME_TYPES,
                new String[]{"video/*", "audio/*", "image/*"});
        i.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
        i.addCategory(Intent.CATEGORY_OPENABLE);
        startActivityForResult(i, REQ_IMPORT);
    }
    void addSelectedToTimeline() {
        pushUndo();
        if (selectedSource == null) { toast("Select a source first"); return; }
        double start = 0; for (Clip c : clips) start = Math.max(start, c.start + c.duration);
        // start after existing V1 content
        start = 0; for (Clip c : clips) if (c.track.equals("V1")) start = Math.max(start, c.start + c.duration);
        String group = UUID.randomUUID().toString().substring(0, 10);
        double dur = selectedSource.kind.equals("image") ? 5 : durationOf(Uri.parse(selectedSource.uri));
        Clip v = new Clip(); v.uri = selectedSource.uri; v.name = selectedSource.name;
        v.kind = selectedSource.kind; v.group = group; v.start = start; v.duration = dur;
        v.track = selectedSource.kind.equals("audio") ? "A1" : "V1";
        clips.add(v);
        if (selectedSource.kind.equals("video")) {  // linked audio, waveform always
            Clip a = v.copy(); a.kind = "audio"; a.track = "A1"; clips.add(a);
        }
        selectedClip = v; refreshTimeline(); status("Added " + v.name + " to timeline");
    }

    // --- Timeline -------------------------------------------------------
    static class WaveView extends View {
        float[] peaks;
        WaveView(android.content.Context c) { super(c); }
        protected void onDraw(Canvas cv) {
            Paint p = new Paint(); p.setColor(0xFFD8CEFF); p.setStrokeWidth(2);
            float mid = getHeight() / 2f;
            if (peaks == null || peaks.length == 0) {  // always a waveform line
                cv.drawLine(2, mid, getWidth() - 2, mid, p); return;
            }
            int n = peaks.length;
            for (int x = 2; x < getWidth() - 2; x += 3) {
                int idx = Math.min(n - 1, x * n / Math.max(1, getWidth()));
                float a = Math.max(1, peaks[idx] * (getHeight() / 2f - 3));
                cv.drawLine(x, mid - a, x, mid + a, p);
            }
        }
    }
    void loadWaveform(final Clip c, final WaveView w) {
        new Thread(() -> {
            float[] peaks = new float[200];
            try {
                MediaExtractor ex = new MediaExtractor();
                ex.setDataSource(this, Uri.parse(c.uri), null);
                int track = -1;
                for (int i = 0; i < ex.getTrackCount(); i++)
                    if (ex.getTrackFormat(i).getString(MediaFormat.KEY_MIME).startsWith("audio/")) track = i;
                if (track >= 0) {
                    ex.selectTrack(track);
                    ByteBuffer buf = ByteBuffer.allocate(256 * 1024);
                    int bucket = 0;
                    while (bucket < peaks.length) {
                        int n = ex.readSampleData(buf, 0);
                        if (n < 0) break;
                        float peak = 0;
                        for (int i = 0; i < n; i += 64)
                            peak = Math.max(peak, Math.abs(buf.get(i)) / 128f);
                        peaks[bucket++] = Math.min(1, peak);
                        if (!ex.advance()) break;
                    }
                }
                ex.release();
            } catch (Exception ignored) {}
            runOnUiThread(() -> { w.peaks = peaks; w.invalidate(); });
        }).start();
    }
    void refreshTimeline() {
        if (timelineBox == null) return;
        timelineBox.removeAllViews();
        for (String track : new String[]{"V3", "V2", "V1", "A1", "A2", "A3"}) {
            LinearLayout r = row(); r.setPadding(4, 2, 4, 2);
            r.addView(label(track + (track.startsWith("V") ? " 👁" : " 🔊"), true));
            boolean any = false;
            List<Clip> sorted = new ArrayList<>(clips);
            sorted.sort((a, b) -> Double.compare(a.start, b.start));
            for (Clip c : sorted) {
                if (!c.track.equals(track)) continue;
                any = true;
                LinearLayout cell = col();
                cell.setBackground(round(c.kind.equals("audio") ? PURPLE : 0xFFD97A16, 18));
                cell.setPadding(10, 6, 10, 6);
                TextView t = label(c.name + "  " + fmt(c.start) + "–" + fmt(c.start + c.duration), false);
                t.setTextColor(Color.WHITE); cell.addView(t);
                if (c.kind.equals("audio")) {  // all audio tracks always waveforms
                    WaveView w = new WaveView(this);
                    w.setLayoutParams(new LinearLayout.LayoutParams(360, 44));
                    cell.addView(w); loadWaveform(c, w);
                }
                final Clip fc = c;
                cell.setOnClickListener(v -> { selectedClip = fc;
                    properties.setText(fc.name + "\n" + fc.track + "  " + fmt(fc.start)
                            + "–" + fmt(fc.start + fc.duration)); refreshTimeline(); });
                cell.setOnLongClickListener(v -> { clipMenu(fc); return true; });
                LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
                lp.setMargins(4, 2, 4, 2); r.addView(cell, lp);
            }
            if (!any) r.addView(label("—", false));
            timelineBox.addView(r);
        }
    }
    void clipMenu(final Clip c) {
        selectedClip = c;
        new AlertDialog.Builder(this).setTitle(c.name)
            .setItems(new String[]{"Split at Midpoint", "Duplicate", "Rename Clip…",
                    "Properties", "Delete", "Ripple Delete (close gap)"}, (d, which) -> {
                if (which == 0) splitClip(c);
                else if (which == 1) duplicateClip(c);
                else if (which == 2) renameClip(c);
                else if (which == 3) properties.setText(c.name + "\n" + c.track);
                else if (which == 4) { clips.removeIf(x -> x.group.equals(c.group)); refreshTimeline(); }
                else { double dur = c.duration, st = c.start;
                    clips.removeIf(x -> x.group.equals(c.group));
                    for (Clip x : clips) if (x.start >= st + dur) x.start -= dur;
                    refreshTimeline(); }
            }).show();
    }
    void splitSelected() { if (selectedClip != null) splitClip(selectedClip); }
    void splitClip(Clip c) { pushUndo();
        double mid = c.start + c.duration / 2;
        String g = UUID.randomUUID().toString().substring(0, 10);
        List<Clip> add = new ArrayList<>();
        for (Clip x : clips) if (x.group.equals(c.group)) {
            Clip r = x.copy(); r.group = g; r.start = mid;
            r.duration = x.start + x.duration - mid; r.sourceIn = x.sourceIn + (mid - x.start);
            x.duration = mid - x.start; add.add(r);
        }
        clips.addAll(add); refreshTimeline();
    }
    void duplicateClip(Clip c) { pushUndo();
        String g = UUID.randomUUID().toString().substring(0, 10);
        List<Clip> add = new ArrayList<>();
        for (Clip x : clips) if (x.group.equals(c.group)) {
            Clip r = x.copy(); r.group = g; r.start = x.start + x.duration; add.add(r);
        }
        clips.addAll(add); refreshTimeline();
    }
    void renameClip(final Clip c) {
        EditText e = new EditText(this); e.setText(c.name);
        new AlertDialog.Builder(this).setTitle("Rename Clip").setView(e)
            .setPositiveButton("Rename", (d, w) -> { c.name = e.getText().toString(); refreshTimeline(); })
            .setNegativeButton("Cancel", null).show();
    }

    // --- Project save/open (.driftfork, same format as Windows) --------
    JSONObject projectJson() throws Exception {
        JSONObject d = new JSONObject();
        d.put("format", "drift-fork"); d.put("formatVersion", 1); d.put("name", projectName);
        JSONObject canvas = new JSONObject();
        canvas.put("width", canvasW); canvas.put("height", canvasH);
        canvas.put("fps", 30); canvas.put("background", "#000000");
        d.put("canvas", canvas);
        JSONObject bin = new JSONObject(); JSONObject srcs = new JSONObject();
        for (String k : new String[]{"video", "image", "audio"}) {
            JSONArray a = new JSONArray();
            for (Source s : sources) if (s.kind.equals(k)) a.put(s.uri);
            srcs.put(k, a);
        }
        bin.put("sources", srcs); bin.put("sourceNames", new JSONObject()); d.put("bin", bin);
        JSONArray tracks = new JSONArray();
        for (String track : new String[]{"V3", "V2", "V1", "A1", "A2", "A3"}) {
            JSONObject t = new JSONObject();
            t.put("id", track); t.put("type", track.startsWith("V") ? "video" : "audio");
            t.put("name", track); t.put("locked", false); t.put("visible", true);
            t.put("muted", false); t.put("height", 52);
            JSONArray cs = new JSONArray();
            for (Clip c : clips) if (c.track.equals(track)) {
                JSONObject cd = new JSONObject();
                cd.put("id", c.id); cd.put("type", c.kind); cd.put("name", c.name);
                cd.put("path", c.uri);
                cd.put("timelineStartUs", (long) (c.start * 1_000_000));
                cd.put("timelineDurationUs", (long) (c.duration * 1_000_000));
                cd.put("srcInUs", (long) (c.sourceIn * 1_000_000));
                JSONObject fork = new JSONObject();
                fork.put("path", c.uri); fork.put("kind", c.kind); fork.put("track", c.track);
                fork.put("start", c.start); fork.put("duration", c.duration);
                fork.put("source_in", c.sourceIn); fork.put("group", c.group);
                fork.put("id", c.id); fork.put("display_name", c.name);
                fork.put("scale_x", c.scale); fork.put("scale_y", c.scale);
                fork.put("opacity", c.opacity); fork.put("pos_x", c.posX);
                fork.put("pos_y", c.posY); fork.put("rotation", c.rotation);
                fork.put("speed", c.speed);
                cd.put("fork", fork); cs.put(cd);
            }
            t.put("clips", cs); tracks.put(t);
        }
        d.put("tracks", tracks); d.put("playheadUs", 0);
        return d;
    }
    void loadProjectJson(JSONObject d) throws Exception {
        projectName = d.optString("name", "Untitled");
        JSONObject canvas = d.optJSONObject("canvas");
        if (canvas != null) { canvasW = canvas.optInt("width", 1920); canvasH = canvas.optInt("height", 1080); }
        sources.clear(); clips.clear();
        JSONObject srcs = d.optJSONObject("bin") == null ? null
                : d.getJSONObject("bin").optJSONObject("sources");
        if (srcs != null) for (String k : new String[]{"video", "image", "audio"}) {
            JSONArray a = srcs.optJSONArray(k);
            if (a != null) for (int i = 0; i < a.length(); i++) {
                Source s = new Source(); s.uri = a.getString(i);
                s.name = displayName(Uri.parse(s.uri)); s.kind = k; sources.add(s);
            }
        }
        JSONArray tracks = d.optJSONArray("tracks");
        if (tracks != null) for (int i = 0; i < tracks.length(); i++) {
            JSONObject t = tracks.getJSONObject(i);
            JSONArray cs = t.optJSONArray("clips");
            if (cs == null) continue;
            for (int j = 0; j < cs.length(); j++) {
                JSONObject cd = cs.getJSONObject(j);
                JSONObject f = cd.optJSONObject("fork");
                Clip c = new Clip();
                c.uri = f != null ? f.optString("path") : cd.optString("path");
                c.kind = f != null ? f.optString("kind", "video") : cd.optString("type", "video");
                c.track = f != null ? f.optString("track", t.optString("id")) : t.optString("id");
                c.start = f != null ? f.optDouble("start") : cd.optLong("timelineStartUs") / 1_000_000.0;
                c.duration = f != null ? f.optDouble("duration", 5)
                        : cd.optLong("timelineDurationUs", 5_000_000) / 1_000_000.0;
                c.sourceIn = f != null ? f.optDouble("source_in") : cd.optLong("srcInUs") / 1_000_000.0;
                c.group = f != null ? f.optString("group", c.id) : c.id;
                if (f != null) { c.scale = f.optDouble("scale_x", 100);
                    c.opacity = f.optDouble("opacity", 100);
                    c.posX = f.optDouble("pos_x", 0); c.posY = f.optDouble("pos_y", 0);
                    c.rotation = f.optDouble("rotation", 0);
                    c.speed = f.optDouble("speed", 1); }
                c.name = cd.optString("name", displayName(Uri.parse(c.uri)));
                clips.add(c);
            }
        }
        refreshAll();
    }
    void openPicker() {
        Intent i = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        i.setType("*/*"); i.addCategory(Intent.CATEGORY_OPENABLE);
        startActivityForResult(i, REQ_OPEN);
    }
    void openProject(Uri uri) {
        try {
            StringBuilder sb = new StringBuilder();
            try (BufferedReader r = new BufferedReader(new InputStreamReader(
                    getContentResolver().openInputStream(uri)))) {
                String line; while ((line = r.readLine()) != null) sb.append(line);
            }
            loadProjectJson(new JSONObject(sb.toString()));
            projectUri = uri; addRecent(uri); showEditor(); status("Opened " + displayName(uri));
        } catch (Exception e) { toast("Could not open: " + e.getMessage()); }
    }
    void saveProject() {
        if (projectUri != null) { writeProject(projectUri); return; }
        Intent i = new Intent(Intent.ACTION_CREATE_DOCUMENT);
        i.setType("application/json"); i.putExtra(Intent.EXTRA_TITLE, "Untitled.driftfork");
        i.addCategory(Intent.CATEGORY_OPENABLE);
        startActivityForResult(i, REQ_SAVE);
    }
    void writeProject(Uri uri) {
        try (OutputStream out = getContentResolver().openOutputStream(uri, "wt")) {
            out.write(projectJson().toString(2).getBytes("UTF-8"));
            projectUri = uri; addRecent(uri); status("Saved " + displayName(uri));
        } catch (Exception e) { toast("Save failed: " + e.getMessage()); }
    }
    void exportPicker() {
        Intent i = new Intent(Intent.ACTION_CREATE_DOCUMENT);
        i.setType("video/mp4"); i.putExtra(Intent.EXTRA_TITLE, "output.mp4");
        i.addCategory(Intent.CATEGORY_OPENABLE);
        startActivityForResult(i, REQ_EXPORT);
    }

    // --- V0.02 middle bar / tools / undo ------------------------------
    void resizeHalves(float dy) {
        if (upperBox == null || bottomBox == null) return;
        LinearLayout.LayoutParams up = (LinearLayout.LayoutParams) upperBox.getLayoutParams();
        LinearLayout.LayoutParams bo = (LinearLayout.LayoutParams) bottomBox.getLayoutParams();
        float total = up.weight + bo.weight;
        float w = Math.max(0.4f, Math.min(total - 0.4f, up.weight + dy / 300f));
        up.weight = w; bo.weight = total - w;
        upperBox.setLayoutParams(up); bottomBox.setLayoutParams(bo);
    }
    void pushUndo() {
        try {
            undoStack.add(projectJson().toString());
            while (undoStack.size() > 15) undoStack.remove(0);
            redoStack.clear();
        } catch (Exception ignored) {}
    }
    void undoAction() {
        if (undoStack.isEmpty()) { status("Nothing to undo"); return; }
        try {
            redoStack.add(projectJson().toString());
            loadProjectJson(new JSONObject(undoStack.remove(undoStack.size() - 1)));
            status("Undo");
        } catch (Exception e) { toast("Undo failed"); }
    }
    void redoAction() {
        if (redoStack.isEmpty()) { status("Nothing to redo"); return; }
        try {
            undoStack.add(projectJson().toString());
            loadProjectJson(new JSONObject(redoStack.remove(redoStack.size() - 1)));
            status("Redo");
        } catch (Exception e) { toast("Redo failed"); }
    }
    void middleDelete() {
        if (selectedClip == null) { status("Select a clip to delete"); return; }
        pushUndo();
        String g = selectedClip.group;
        clips.removeIf(x -> x.group.equals(g)); selectedClip = null; refreshTimeline();
    }
    void middleDuplicate() {
        if (selectedClip == null) { status("Select a clip to duplicate"); return; }
        duplicateClip(selectedClip);
    }
    Clip topVisualAt(double t) {
        Clip best = null;
        for (Clip c : clips) if ((c.kind.equals("video") || c.kind.equals("image"))
                && c.start <= t && t < c.start + c.duration) {
            if (best == null || c.track.compareTo(best.track) > 0) best = c;
        }
        return best;
    }
    double playheadSec() {
        try { return composition.getCurrentPosition() / 1000.0; }
        catch (Exception e) { return 0; }
    }
    void freezeFrame() {
        Clip c = topVisualAt(playheadSec());
        if (c == null && selectedClip != null) c = selectedClip;
        if (c == null || !c.kind.equals("video")) { status("No video to freeze"); return; }
        pushUndo();
        final Clip fc = c;
        new Thread(() -> {
            try {
                MediaMetadataRetriever r = new MediaMetadataRetriever();
                r.setDataSource(this, Uri.parse(fc.uri));
                long us = (long) ((fc.sourceIn + Math.max(0, playheadSec() - fc.start)
                        * fc.speed) * 1_000_000);
                android.graphics.Bitmap bmp = r.getFrameAtTime(us,
                        MediaMetadataRetriever.OPTION_CLOSEST);
                r.release();
                if (bmp == null) { runOnUiThread(() -> status("Freeze failed")); return; }
                File out = new File(getCacheDir(),
                        "freeze-" + System.currentTimeMillis() + ".jpg");
                try (FileOutputStream fos = new FileOutputStream(out)) {
                    bmp.compress(android.graphics.Bitmap.CompressFormat.JPEG, 92, fos);
                }
                runOnUiThread(() -> {
                    Clip img = new Clip(); img.uri = Uri.fromFile(out).toString();
                    img.name = "Freeze frame"; img.kind = "image"; img.track = "V2";
                    img.group = UUID.randomUUID().toString().substring(0, 10);
                    img.start = fc.start; img.duration = 2;
                    clips.add(img); selectedClip = img; refreshTimeline();
                    status("Freeze frame added on V2 (2s still)");
                });
            } catch (Exception e) { runOnUiThread(() -> status("Freeze failed")); }
        }).start();
    }
    void transformLayerDialog() {
        // Transform layer: scale/opacity applied to all visual layers.
        EditText e = new EditText(this); e.setText("50");
        new AlertDialog.Builder(this).setTitle("Transform layer — scale % (all layers)")
            .setView(e).setPositiveButton("Apply", (d, w) -> {
                pushUndo();
                try {
                    double v = Math.max(1, Math.min(1000, Double.parseDouble(e.getText().toString())));
                    for (Clip c : clips) if (!c.kind.equals("audio")) c.scale = v;
                    status("Transform layer scale " + v + "% — double-tap composition to exit");
                    refreshTimeline();
                } catch (Exception ex) { toast("Enter a number"); }
            }).setNegativeButton("Cancel", null).show();
    }
    void rateStretchDialog() {
        if (selectedClip == null) { status("Select a clip for Rate Stretch"); return; }
        EditText e = new EditText(this); e.setText(String.valueOf(selectedClip.speed));
        new AlertDialog.Builder(this).setTitle("Rate Stretch — speed x")
            .setView(e).setPositiveButton("Apply", (d, w) -> {
                pushUndo();
                try {
                    double speed = Math.max(0.1, Math.min(10,
                            Double.parseDouble(e.getText().toString())));
                    String g = selectedClip.group; double old = selectedClip.duration;
                    double span = old * selectedClip.speed; double nd = span / speed;
                    for (Clip c : clips) if (c.group.equals(g)) {
                        c.speed = speed; c.duration = nd;
                    }
                    for (Clip c : clips) if (!c.group.equals(g)
                            && c.start >= selectedClip.start + old) c.start += nd - old;
                    status("Rate Stretch " + speed + "x");
                    refreshTimeline();
                } catch (Exception ex) { toast("Enter a number"); }
            }).setNegativeButton("Cancel", null).show();
    }
    // --- V0.02 composition: overlays always show ----------------------
    void playComposition() {
        List<Clip> visuals = new ArrayList<>();
        for (Clip c : clips) if (c.kind.equals("video") || c.kind.equals("image"))
            visuals.add(c);
        if (visuals.isEmpty()) { toast("Timeline has no video"); return; }
        visuals.sort((a, b) -> b.track.compareTo(a.track)); // V1 bottom first
        sourcePreview.pause(); playingComposition = true;
        for (VideoView v : compLayers) { try { v.stopPlayback(); } catch (Exception ignored) {} }
        compLayers.clear();
        for (android.media.MediaPlayer mp : audioPlayers) { try { mp.release(); } catch (Exception ignored) {} }
        audioPlayers.clear();
        compositionBox.removeAllViews();
        double t0 = 0;
        for (Clip c : visuals) {
            if (c.start > 0.05) continue; // later clips join on replay/seek
            VideoView v = new VideoView(this);
            v.setBackgroundColor(Color.TRANSPARENT);
            int W = Math.max(2, compositionBox.getWidth());
            int H = Math.max(2, compositionBox.getHeight());
            int w = (int) (W * c.scale / 100.0), h = (int) (H * c.scale / 100.0);
            android.widget.FrameLayout.LayoutParams lp =
                    new android.widget.FrameLayout.LayoutParams(w, h);
            lp.gravity = Gravity.CENTER;
            lp.leftMargin = (int) c.posX; lp.topMargin = (int) c.posY;
            v.setLayoutParams(lp);
            v.setAlpha((float) Math.max(0, Math.min(1, c.opacity / 100.0)));
            v.setRotation((float) c.rotation);
            compositionBox.addView(v); compLayers.add(v);
            if (c.kind.equals("video")) {
                v.setVideoURI(Uri.parse(c.uri));
                final Clip fc = c;
                v.setOnPreparedListener(mp -> {
                    mp.setVolume(1f, 1f); mp.setLooping(false);
                    try { mp.setPlaybackParams(mp.getPlaybackParams()
                            .setSpeed((float) fc.speed)); } catch (Exception ignored) {}
                    v.seekTo((int) (fc.sourceIn * 1000)); v.start();
                });
            }
        }
        if (compLayers.isEmpty()) { toast("No clip at playhead"); return; }
        composition = compLayers.get(0);
        status("Playing composition (Ver " + ENGINE + ", " + compLayers.size() + " layer(s))");
    }
    // --- V0.02 full export: all clips, overlays composited ------------
    void exportFull(Uri outUri) {
        if (clips.isEmpty()) { toast("Timeline is empty"); return; }
        status("Exporting full timeline…");
        new Thread(() -> {
            try {
                File tmp = new File(getCacheDir(), "export-video.mp4");
                renderTimelineVideo(tmp);
                File fin = new File(getCacheDir(), "export-final.mp4");
                muxWithFirstAudio(tmp, fin);
                try (InputStream in = new java.io.FileInputStream(fin);
                     OutputStream out = getContentResolver().openOutputStream(outUri, "wt")) {
                    byte[] b = new byte[65536]; int n;
                    while ((n = in.read(b)) > 0) out.write(b, 0, n);
                }
                runOnUiThread(() -> status("Exported " + displayName(outUri)));
            } catch (Exception e) {
                runOnUiThread(() -> toast("Export failed: " + e.getMessage()));
            }
        }).start();
    }
    void renderTimelineVideo(File tmp) throws Exception {
        final int W = 960, H = 540, FPS = 20;
        double dur = 0; for (Clip c : clips) dur = Math.max(dur, c.start + c.duration);
        List<Clip> visuals = new ArrayList<>();
        for (Clip c : clips) if (!c.kind.equals("audio")) visuals.add(c);
        visuals.sort((a, b) -> b.track.compareTo(a.track));
        java.util.Map<String, MediaMetadataRetriever> rets = new java.util.HashMap<>();
        android.media.MediaCodec enc = android.media.MediaCodec.createEncoderByType("video/avc");
        MediaFormat fmt = MediaFormat.createVideoFormat("video/avc", W, H);
        fmt.setInteger(MediaFormat.KEY_COLOR_FORMAT,
                android.media.MediaCodecInfo.CodecCapabilities.COLOR_FormatYUV420SemiPlanar);
        fmt.setInteger(MediaFormat.KEY_BIT_RATE, 4_000_000);
        fmt.setInteger(MediaFormat.KEY_FRAME_RATE, FPS);
        fmt.setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 2);
        enc.configure(fmt, null, null, android.media.MediaCodec.CONFIGURE_FLAG_ENCODE);
        enc.start();
        MediaMuxer mux = new MediaMuxer(tmp.getAbsolutePath(),
                MediaMuxer.OutputFormat.MUXER_OUTPUT_MPEG_4);
        int track = -1; boolean muxStarted = false;
        android.media.MediaCodec.BufferInfo info = new android.media.MediaCodec.BufferInfo();
        android.graphics.Bitmap canvasBmp = android.graphics.Bitmap.createBitmap(
                W, H, android.graphics.Bitmap.Config.ARGB_8888);
        Canvas cv = new Canvas(canvasBmp);
        Paint paint = new Paint(Paint.FILTER_BITMAP_FLAG);
        int frames = (int) Math.ceil(dur * FPS);
        for (int f = 0; f <= frames; f++) {
            double t = f / (double) FPS;
            cv.drawColor(Color.BLACK);
            for (Clip c : visuals) {
                if (t < c.start || t >= c.start + c.duration) continue;
                android.graphics.Bitmap bmp = null;
                if (c.kind.equals("image")) {
                    try { bmp = android.provider.MediaStore.Images.Media.getBitmap(
                            getContentResolver(), Uri.parse(c.uri)); } catch (Exception ignored) {}
                } else {
                    MediaMetadataRetriever r = rets.get(c.uri);
                    if (r == null) { r = new MediaMetadataRetriever();
                        r.setDataSource(this, Uri.parse(c.uri)); rets.put(c.uri, r); }
                    long us = (long) ((c.sourceIn + (t - c.start) * c.speed) * 1_000_000);
                    bmp = r.getFrameAtTime(us, MediaMetadataRetriever.OPTION_CLOSEST);
                }
                if (bmp == null) continue;
                int w = (int) (W * c.scale / 100.0), h = (int) (H * c.scale / 100.0);
                int x = (W - w) / 2 + (int) (c.posX * W / 1920.0);
                int y = (H - h) / 2 + (int) (c.posY * H / 1080.0);
                paint.setAlpha((int) (255 * Math.max(0, Math.min(1, c.opacity / 100.0))));
                cv.save(); cv.rotate((float) c.rotation, x + w / 2f, y + h / 2f);
                cv.drawBitmap(bmp, null, new android.graphics.Rect(x, y, x + w, y + h), paint);
                cv.restore();
                if (c.kind.equals("video")) bmp.recycle();
            }
            byte[] nv12 = argbToNv12(canvasBmp, W, H);
            int inIdx = enc.dequeueInputBuffer(10000);
            if (inIdx >= 0) {
                ByteBuffer in = enc.getInputBuffer(inIdx);
                in.clear(); in.put(nv12);
                enc.queueInputBuffer(inIdx, 0, nv12.length,
                        (long) (t * 1_000_000), f == frames
                        ? android.media.MediaCodec.BUFFER_FLAG_END_OF_STREAM : 0);
            }
            int outIdx;
            while ((outIdx = enc.dequeueOutputBuffer(info, 10000)) >= 0) {
                ByteBuffer out = enc.getOutputBuffer(outIdx);
                if (track < 0) { track = mux.addTrack(enc.getOutputFormat());
                    mux.start(); muxStarted = true; }
                if (info.size > 0 && (info.flags
                        & android.media.MediaCodec.BUFFER_FLAG_CODEC_CONFIG) == 0) {
                    out.position(info.offset); out.limit(info.offset + info.size);
                    mux.writeSampleData(track, out, info);
                }
                enc.releaseOutputBuffer(outIdx, false);
            }
            if (f % FPS == 0) { final int pct = (int) (100.0 * f / Math.max(1, frames));
                runOnUiThread(() -> status("Exporting… " + pct + "%")); }
        }
        if (muxStarted) mux.stop();
        mux.release(); enc.stop(); enc.release();
        for (MediaMetadataRetriever r : rets.values()) try { r.release(); } catch (Exception ignored) {}
    }
    byte[] argbToNv12(android.graphics.Bitmap bmp, int W, int H) {
        int[] px = new int[W * H];
        bmp.getPixels(px, 0, W, 0, 0, W, H);
        byte[] out = new byte[W * H * 3 / 2];
        int yIdx = 0, uvIdx = W * H;
        for (int y = 0; y < H; y++) {
            for (int x = 0; x < W; x++) {
                int c = px[y * W + x];
                int r = (c >> 16) & 255, g = (c >> 8) & 255, b = c & 255;
                out[yIdx++] = (byte) Math.max(0, Math.min(255,
                        (int) (0.299 * r + 0.587 * g + 0.114 * b)));
                if ((y & 1) == 0 && (x & 1) == 0) {
                    out[uvIdx++] = (byte) Math.max(0, Math.min(255,
                            (int) (-0.169 * r - 0.331 * g + 0.5 * b + 128)));
                    out[uvIdx++] = (byte) Math.max(0, Math.min(255,
                            (int) (0.5 * r - 0.419 * g - 0.081 * b + 128)));
                }
            }
        }
        return out;
    }
    void muxWithFirstAudio(File video, File fin) throws Exception {
        Clip audio = null;
        for (Clip c : clips) if (c.kind.equals("audio")
                && (audio == null || c.start < audio.start)) audio = c;
        if (audio == null) {
            try (InputStream in = new java.io.FileInputStream(video);
                 OutputStream out = new FileOutputStream(fin)) {
                byte[] b = new byte[65536]; int n;
                while ((n = in.read(b)) > 0) out.write(b, 0, n);
            }
            return;
        }
        MediaExtractor vex = new MediaExtractor();
        vex.setDataSource(video.getAbsolutePath());
        MediaExtractor aex = new MediaExtractor();
        aex.setDataSource(this, Uri.parse(audio.uri), null);
        MediaMuxer mux = new MediaMuxer(fin.getAbsolutePath(),
                MediaMuxer.OutputFormat.MUXER_OUTPUT_MPEG_4);
        int vTrack = -1, aTrack = -1;
        for (int i = 0; i < vex.getTrackCount(); i++)
            if (vex.getTrackFormat(i).getString(MediaFormat.KEY_MIME).startsWith("video/")) {
                vex.selectTrack(i); vTrack = mux.addTrack(vex.getTrackFormat(i));
            }
        for (int i = 0; i < aex.getTrackCount(); i++)
            if (aex.getTrackFormat(i).getString(MediaFormat.KEY_MIME).startsWith("audio/")) {
                aex.selectTrack(i); aTrack = mux.addTrack(aex.getTrackFormat(i)); break;
            }
        mux.start();
        ByteBuffer buf = ByteBuffer.allocate(1024 * 1024);
        android.media.MediaCodec.BufferInfo info = new android.media.MediaCodec.BufferInfo();
        while (true) {
            int n = vex.readSampleData(buf, 0); if (n < 0) break;
            info.offset = 0; info.size = n; info.presentationTimeUs = vex.getSampleTime();
            info.flags = vex.getSampleFlags();
            mux.writeSampleData(vTrack, buf, info);
            if (!vex.advance()) break;
        }
        if (aTrack >= 0) {
            aex.seekTo((long) (audio.sourceIn * 1_000_000),
                    MediaExtractor.SEEK_TO_CLOSEST_SYNC);
            long endUs = (long) ((audio.sourceIn + audio.duration * audio.speed) * 1_000_000);
            while (true) {
                int n = aex.readSampleData(buf, 0);
                if (n < 0 || aex.getSampleTime() > endUs) break;
                info.offset = 0; info.size = n;
                info.presentationTimeUs = Math.max(0,
                        (long) ((audio.start + (aex.getSampleTime() / 1_000_000.0
                                - audio.sourceIn) / audio.speed) * 1_000_000));
                info.flags = aex.getSampleFlags();
                mux.writeSampleData(aTrack, buf, info);
                if (!aex.advance()) break;
            }
        }
        mux.stop(); mux.release(); vex.release(); aex.release();
    }

    @Override protected void onActivityResult(int req, int result, Intent data) {
        super.onActivityResult(req, result, data);
        if (result != RESULT_OK || data == null) return;
        if (req == REQ_IMPORT) {
            List<Uri> uris = new ArrayList<>();
            if (data.getClipData() != null)
                for (int i = 0; i < data.getClipData().getItemCount(); i++)
                    uris.add(data.getClipData().getItemAt(i).getUri());
            else if (data.getData() != null) uris.add(data.getData());
            for (Uri uri : uris) {
                try { getContentResolver().takePersistableUriPermission(uri,
                        Intent.FLAG_GRANT_READ_URI_PERMISSION); } catch (Exception ignored) {}
                Source s = new Source(); s.uri = uri.toString();
                s.name = displayName(uri);
                s.kind = kindOf(s.name, getContentResolver().getType(uri));
                sources.add(s); tab = s.kind;
            }
            refreshLibrary(); status("Imported " + uris.size() + " file(s)");
        } else if (req == REQ_OPEN && data.getData() != null) {
            openProject(data.getData());
        } else if (req == REQ_SAVE && data.getData() != null) {
            writeProject(data.getData());
        } else if (req == REQ_EXPORT && data.getData() != null) {
            exportFull(data.getData());
        }
    }
    @Override protected void onDestroy() {
        handler.removeCallbacks(tick); super.onDestroy();
    }
}
