"""Core model/export for Editor (no GUI).

V0.03: Editor split from Shorts (Shorts is separate, not built here).
Linked video+audio move horizontally together only -- changing the video
channel does not change the audio channel and vice versa. Overlapping
clips on a track are not allowed: a clip dropped/moved into an overlap
snaps to the end of the clip below it (adjacent, no overlap). Channels
have lock / visibility (video) / mute (audio). Timeline clips carry
name (separate from Sources), opacity, resize X/Y %, rotation, position
and audio gain dB; export applies all of them.
"""
from __future__ import annotations
import json, math, shutil, struct, subprocess, uuid
from dataclasses import dataclass, field, asdict, replace
from pathlib import Path

VIDEO_EXT={".mp4",".mkv",".mov",".webm",".avi",".m4v",".ts"}
IMAGE_EXT={".png",".jpg",".jpeg",".webp",".bmp",".gif"}
AUDIO_EXT={".mp3",".wav",".m4a",".aac",".ogg",".flac"}

def classify(path):
    e=Path(path).suffix.lower()
    return "video" if e in VIDEO_EXT else "image" if e in IMAGE_EXT else "audio" if e in AUDIO_EXT else None


CREATE_NO_WINDOW = 0x08000000

def hidden_subprocess_kwargs(platform_name=None):
    """Suppress black console windows on Windows for EVERY subprocess
    (ffmpeg/ffprobe thumbnails, posters, waveform, probe, export).
    Cat V0.05: many ffmpeg.exe console windows stacked up, making both
    builds impossible to run. Same helper as Orange Cat Nip/Remix."""
    name = platform_name if platform_name is not None else __import__("os").name
    if name != "nt":
        return {}
    kwargs = {"creationflags": CREATE_NO_WINDOW}
    startupinfo = getattr(subprocess, "STARTUPINFO", None)
    if startupinfo is not None:
        info = startupinfo()
        info.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
        info.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
        kwargs["startupinfo"] = info
    return kwargs

def run_hidden(cmd, **kwargs):
    kwargs.update(hidden_subprocess_kwargs())
    return subprocess.run(cmd, **kwargs)

def popen_hidden(cmd, **kwargs):
    kwargs.update(hidden_subprocess_kwargs())
    return subprocess.Popen(cmd, **kwargs)

def find_tool(name):
    here=Path(__file__).resolve().parent
    for c in (here/"tools"/f"{name}.exe", here/"tools"/name):
        if c.is_file(): return str(c)
    return shutil.which(name) or name

def probe(path, ffprobe=None):
    ffprobe=ffprobe or find_tool("ffprobe")
    try:
        r=run_hidden([ffprobe,"-v","error","-show_entries",
          "stream=codec_type,width,height,r_frame_rate:format=duration",
          "-of","json",str(path)],capture_output=True,text=True,timeout=30)
        d=json.loads(r.stdout or "{}")
    except Exception:
        return {"duration":5.0,"has_audio":False,"has_video":classify(path)=="video","width":0,"height":0,"fps":30.0}
    dur=float(d.get("format",{}).get("duration") or 5.0)
    vs=[s for s in d.get("streams",[]) if s.get("codec_type")=="video"]
    au=any(s.get("codec_type")=="audio" for s in d.get("streams",[]))
    fps=30.0
    if vs:
        try:
            a,b=vs[0].get("r_frame_rate","30/1").split("/"); fps=float(a)/float(b or 1)
        except Exception: pass
    return {"duration":max(.1,dur),"has_audio":au,"has_video":bool(vs),
            "width":int(vs[0].get("width") or 0) if vs else 0,
            "height":int(vs[0].get("height") or 0) if vs else 0,"fps":fps or 30.0}

def waveform_peaks(path, buckets=600, ffmpeg=None):
    """Mono peak envelope (0..1 per bucket) for timeline waveform."""
    ffmpeg=ffmpeg or find_tool("ffmpeg")
    try:
        r=run_hidden([ffmpeg,"-v","error","-i",str(path),"-vn","-ac","1",
                          "-ar","8000","-f","s16le","-"],
                         capture_output=True,timeout=120)
        raw=r.stdout
    except Exception:
        return []
    n=len(raw)//2
    if not n: return []
    samples=struct.unpack(f"<{n}h",raw[:n*2])
    per=max(1,n//max(1,buckets)); peaks=[]
    for i in range(0,n,per):
        chunk=samples[i:i+per]
        peaks.append(max(abs(s) for s in chunk)/32768.0 if chunk else 0.0)
    return peaks

@dataclass
class Clip:
    path:str; kind:str; track:str; start:float=0.0; duration:float=5.0
    source_in:float=0.0; group:str=""; id:str=field(default_factory=lambda:uuid.uuid4().hex[:10])
    display_name:str=""          # timeline rename, separate from Sources
    opacity:float=100.0          # %
    scale_x:float=100.0          # resize X %
    scale_y:float=100.0          # resize Y %
    rotation:float=0.0           # degrees, clockwise
    pos_x:float=0.0              # offset from centre, project pixels
    pos_y:float=0.0
    gain_db:float=0.0            # audio dB +/-
    flip_h:bool=False; flip_v:bool=False
    source_duration:float=0.0  # full source length for trim handles (0=unknown)
    anchor_x:float=0.0; anchor_y:float=0.0  # pivot offset, fraction of layer size
    speed:float=1.0              # Rate Stretch: >1 faster/shorter, <1 slower/longer
    @property
    def end(self): return self.start+self.duration
    @property
    def name(self): return self.display_name or Path(self.path).name
    def reset_transform(self):
        self.opacity=self.scale_x=self.scale_y=100.0
        self.rotation=self.pos_x=self.pos_y=self.gain_db=0.0
        self.flip_h=self.flip_v=False; self.anchor_x=self.anchor_y=0.0; self.speed=1.0

@dataclass
class Track:
    id:str; kind:str; height:int=52  # kind V/A; list order top->bottom
    locked:bool=False; visible:bool=True; muted:bool=False

class Project:
    def __init__(self,name="Editor",width=1920,height=1080):
        self.name=name; self.width=width; self.height=height; self.fps=30
        self.background="#000000"  # canvas backing colour (export)
        self.sources={"video":[],"image":[],"audio":[]}
        self.source_names={}     # path -> renamed display name in Sources
        self.tracks=[Track("V3","V"),Track("V2","V"),Track("V1","V"),
                     Track("A1","A"),Track("A2","A"),Track("A3","A")]
        self.clips=[]; self.playhead=0.0
    @property
    def duration(self): return max([c.end for c in self.clips],default=0.0)
    def track(self,tid):
        return next((t for t in self.tracks if t.id==tid),None)
    def add_source(self,path):
        k=classify(path)
        if k and str(path) not in self.sources[k]: self.sources[k].append(str(path))
        return k
    def source_display(self,path):
        return self.source_names.get(str(path)) or Path(path).name
    def rename_source(self,path,name):
        if name and name.strip() and name.strip()!=Path(path).name:
            self.source_names[str(path)]=name.strip()
        else:
            self.source_names.pop(str(path),None)
    def replace_source(self,old,new):
        """Replace footage: Sources entry + every timeline clip using it."""
        k=classify(new)
        if not k: return False
        old=str(old); new=str(new)
        for kind in self.sources:
            self.sources[kind]=[new if p==old else p for p in self.sources[kind]]
        if new not in self.sources[k]: self.sources[k].append(new)
        if old in self.source_names:
            self.source_names[new]=self.source_names.pop(old)
        for c in self.clips:
            if c.path==old: c.path=new
        return True
    def _new_track(self,kind,above=True):
        nums=[int(t.id[1:]) for t in self.tracks if t.kind==kind]
        t=Track(f"{kind}{max(nums,default=0)+1}",kind)
        if kind=="V": self.tracks.insert(0,t)
        else: self.tracks.append(t)
        return t
    def _free_track(self,kind,wanted=None):
        """Wanted track if usable (right kind, unlocked), else first
        unlocked track of that kind (V: lowest first), else a new one."""
        if wanted:
            t=self.track(wanted)
            if t and t.kind==kind and not t.locked: return t
        cands=[t for t in self.tracks if t.kind==kind and not t.locked]
        if cands:
            return cands[-1] if kind=="V" else cands[0]
        return self._new_track(kind)
    def _overlap_shift(self,members,starts):
        """Extra seconds to shift the whole group so no member overlaps
        another clip on its track (snap to end of the clip below)."""
        shift=0.0
        for _ in range(64):
            moved=False
            for c,s in zip(members,starts):
                s+=shift
                for o in self.clips:
                    if o in members or o.track!=c.track: continue
                    if s < o.end-1e-6 and o.start < s+c.duration-1e-6:
                        shift+=o.end-s; moved=True; break
                if moved: break
            if not moved: break
        return shift
    def add_clip(self,path,start=None,track_id=None,info=None):
        """Add media; video with audio creates linked V+A clips.
        Locked target channel: reroutes to a free channel (nothing can
        enter a locked channel). Overlap snaps adjacent after."""
        k=classify(path)
        if not k: return []
        self.add_source(path)
        info=info or probe(path)
        dur=5.0 if k=="image" else float(info["duration"])
        if start is None:
            start=max([c.end for c in self.clips if c.kind in ("video","image")],default=0.0)
        start=max(0.0,start)
        group=uuid.uuid4().hex[:10]; made=[]
        if k in ("video","image"):
            t=self._free_track("V",track_id)
            c=Clip(str(path),k,t.id,start,dur,0.0,group,source_duration=float(info.get("duration") or 0)); made.append(c)
            if k=="video" and info.get("has_audio"):
                a=self._free_track("A","A"+t.id[1:] if self.track("A"+t.id[1:]) else "A1")
                made.append(Clip(str(path),"audio",a.id,start,dur,0.0,group,source_duration=float(info.get("duration") or 0)))
        else:
            t=self._free_track("A",track_id)
            made.append(Clip(str(path),"audio",t.id,start,dur,0.0,group,source_duration=float(info.get("duration") or 0)))
        shift=self._overlap_shift(made,[c.start for c in made])
        for c in made: c.start+=shift
        self.clips.extend(made)
        return made
    def move_group(self,clip,new_start,new_track_id=None):
        """Linked horizontal movement only: the whole group shifts in
        time, but ONLY the dragged clip may change channel -- video
        channel change leaves audio channel unchanged and vice versa.
        Locked channels: clip on one cannot move; nothing enters one.
        Overlap snaps the group adjacent after the clip below."""
        src=self.track(clip.track)
        if src and src.locked: return False
        delta=max(0.0,new_start)-clip.start
        members=[c for c in self.clips if c.group==clip.group]
        if new_track_id and new_track_id!=clip.track:
            nt=self.track(new_track_id)
            if nt and nt.kind==src.kind and not nt.locked:
                clip.track=nt.id
        starts=[max(0.0,c.start+delta) for c in members]
        # Linked move: if the AUDIO member would overlap another audio
        # clip at the target time, move it to the next audio channel
        # below with empty space fitting its length at that time
        # (not a wholly empty channel), creating a new channel if
        # none fits -- never block the movement.
        for c,s0 in zip(members,starts):
            if c.kind!="audio": continue
            def overlaps(tid):
                return any(o not in members and o.track==tid and
                           s0 < o.end-1e-6 and o.start < s0+c.duration-1e-6
                           for o in self.clips)
            if overlaps(c.track):
                audios=[t for t in self.tracks if t.kind=="A"]
                idx=[t.id for t in audios].index(c.track) if c.track in [t.id for t in audios] else -1
                placed=False
                for t in audios[idx+1:]:
                    if not t.locked and not overlaps(t.id):
                        c.track=t.id; placed=True; break
                if not placed:
                    c.track=self._new_track("A").id
        shift=self._overlap_shift(members,starts)
        for c,s in zip(members,starts): c.start=s+shift
        return True
    def split_at(self,time,group=None):
        """Razor/Add Edit: cut through linked pair. Right pieces get a
        NEW group, so the two resulting pairs move separately (Cat /
        Premiere). group=None cuts every track; else only that group."""
        made=[]; new_groups={}
        for c in list(self.clips):
            if group is not None and c.group!=group: continue
            tr=self.track(c.track)
            if tr and tr.locked: continue
            if c.start+0.05<time<c.end-0.05:
                if c.group not in new_groups:
                    new_groups[c.group]=uuid.uuid4().hex[:10]
                right=replace(c,id=uuid.uuid4().hex[:10],start=time,
                              duration=c.end-time,group=new_groups[c.group],
                              source_in=c.source_in+(time-c.start)*getattr(c,'speed',1.0))
                c.duration=time-c.start; self.clips.append(right); made.append(right)
        return made
    def delete_group(self,clip):
        if any((self.track(c.track) and self.track(c.track).locked)
               for c in self.clips if c.group==clip.group):
            return False
        self.clips=[c for c in self.clips if c.group!=clip.group]
        return True
    def _shift_downstream(self,from_time,delta,exclude_groups=()):
        for c in self.clips:
            if c.group in exclude_groups: continue
            tr=self.track(c.track)
            if tr and tr.locked: continue
            if c.start>=from_time-1e-6:
                c.start=max(0.0,c.start+delta)
    def ripple_delete_group(self,clip):
        """Shift+Delete: remove group and close the gap (all tracks
        downstream pull left by the group duration)."""
        members=[c for c in self.clips if c.group==clip.group]
        if not members: return False
        if any((self.track(c.track) and self.track(c.track).locked) for c in members):
            return False
        start=min(c.start for c in members); dur=max(c.end for c in members)-start
        self.clips=[c for c in self.clips if c.group!=clip.group]
        self._shift_downstream(start+dur-1e-6,-dur)
        return True
    def trim_group(self,clip,edge,new_time,ripple=False):
        """Premiere edge trim of the linked pair.
        edge='start'|'end'. Normal trim leaves a gap; ripple shifts
        downstream clips so no gap. Limited by source handles and by
        neighbours on the same tracks (no overlap). Returns applied
        delta (seconds the edge moved) or 0."""
        members=[c for c in self.clips if c.group==clip.group]
        if not members: return 0.0
        if any((self.track(c.track) and self.track(c.track).locked) for c in members):
            return 0.0
        old_start=min(c.start for c in members); old_end=max(c.end for c in members)
        if edge=="start":
            delta=new_time-old_start
            # source handle: cannot go before source 0
            delta=max(delta,-min(c.source_in for c in members))
            # keep at least 0.05s
            delta=min(delta,min(c.duration for c in members)-0.05)
            if not ripple:
                # neighbour before on any member track
                for c in members:
                    for o in self.clips:
                        if o.group==clip.group or o.track!=c.track: continue
                        if o.end<=c.start+1e-6:
                            delta=max(delta,o.end-c.start)
            if abs(delta)<1e-9: return 0.0
            for c in members:
                c.source_in+=delta*getattr(c,'speed',1.0); c.duration-=delta
                if not ripple: c.start+=delta
            if ripple:
                self._shift_downstream(old_end-1e-6,-delta,(clip.group,))
            return delta
        else:
            delta=new_time-old_end
            # source handle: cannot extend past source end (if known)
            for c in members:
                if c.source_duration:
                    delta=min(delta,c.source_duration-(c.source_in+c.duration))
            delta=max(delta,-(min(c.duration for c in members)-0.05))
            if not ripple:
                for c in members:
                    for o in self.clips:
                        if o.group==clip.group or o.track!=c.track: continue
                        if o.start>=c.end-1e-6:
                            delta=min(delta,o.start-c.end)
            if abs(delta)<1e-9: return 0.0
            for c in members:
                c.duration+=delta
            if ripple:
                self._shift_downstream(old_end-1e-6,delta,(clip.group,))
            return delta
    def ripple_trim_to_playhead(self,clip,side,playhead):
        """Q (side='start') / W (side='end') ripple trim to playhead."""
        if side=="start" and clip.start<playhead<clip.end:
            return self.trim_group(clip,"start",playhead,ripple=True)
        if side=="end" and clip.start<playhead<clip.end:
            return self.trim_group(clip,"end",playhead,ripple=True)
        return 0.0
    def rate_stretch_group(self,clip,new_duration):
        """Premiere Rate Stretch: drag clip edge, same source span plays
        faster/slower. Linked pair stretches together; downstream ripple
        shift keeps timeline closed. Speed clamped 0.1x..10x."""
        members=[c for c in self.clips if c.group==clip.group]
        if not members: return 0.0
        if any((self.track(c.track) and self.track(c.track).locked) for c in members):
            return 0.0
        old=max(c.duration for c in members)
        new=max(0.1,float(new_duration))
        # clamp by speed limits using the dragged clip's source span
        span=clip.duration*getattr(clip,'speed',1.0)
        new=max(span/10.0,min(span/0.1,new))
        if abs(new-old)<1e-6: return 0.0
        for c in members:
            c.speed=max(0.1,min(10.0,(c.duration*getattr(c,'speed',1.0))/new))
            c.duration=new
        self._shift_downstream(clip.start+old-1e-6,new-old,(clip.group,))
        return new-old
    def audios_at(self,time):
        return [c for c in self.clips if c.kind=="audio" and c.start<=time<c.end
                and not (self.track(c.track) and self.track(c.track).muted)]
    def visuals_at(self,time):
        """Visible visual clips at time, bottom track first (compositing:
        upper channel drawn on top)."""
        order={t.id:i for i,t in enumerate(self.tracks)}
        cand=[c for c in self.clips if c.kind in ("video","image")
              and c.start<=time<c.end
              and not (self.track(c.track) and not self.track(c.track).visible)]
        return sorted(cand,key=lambda c:-order.get(c.track,0))
    def set_canvas(self,width,height):
        self.width=int(width); self.height=int(height)
    def duplicate_group(self,clip,at=None):
        if at is None: at=clip.end
        delta=max(0.0,at)-clip.start; g=uuid.uuid4().hex[:10]; out=[]
        for c in [x for x in self.clips if x.group==clip.group]:
            tr=self.track(c.track)
            if tr and tr.locked: continue
            out.append(replace(c,id=uuid.uuid4().hex[:10],group=g,
                               start=c.start+delta))
        if out:
            shift=self._overlap_shift(out,[c.start for c in out])
            for c in out: c.start+=shift
            self.clips.extend(out)
        return out
    def top_visual_at(self,time):
        cand=[]
        for c in self.clips:
            if c.kind not in ("video","image") or not (c.start<=time<c.end):
                continue
            tr=self.track(c.track)
            if tr and not tr.visible: continue
            cand.append(c)
        if not cand: return None
        order={t.id:i for i,t in enumerate(self.tracks)}
        return min(cand,key=lambda c:order.get(c.track,99))
    def to_dict(self):
        return {"name":self.name,"width":self.width,"height":self.height,"fps":self.fps,
                "background":self.background,
                "sources":self.sources,"source_names":self.source_names,
                "tracks":[asdict(t) for t in self.tracks],
                "clips":[asdict(c) for c in self.clips],"playhead":self.playhead}
    @classmethod
    def from_dict(cls,d):
        p=cls(d.get("name","Editor"),d.get("width",1920),d.get("height",1080))
        p.fps=d.get("fps",30); p.background=d.get("background","#000000")
        p.sources=d.get("sources",p.sources)
        p.source_names=d.get("source_names",{})
        tkeys=set(Track.__dataclass_fields__); ckeys=set(Clip.__dataclass_fields__)
        p.tracks=[Track(**{k:v for k,v in t.items() if k in tkeys})
                  for t in d.get("tracks",[])] or p.tracks
        p.clips=[Clip(**{k:v for k,v in c.items() if k in ckeys})
                 for c in d.get("clips",[])]
        p.playhead=d.get("playhead",0.0)
        return p
    # --- Drift-style project format (behaviour/format study only; ---
    # --- no Drift GPL code copied). Single .driftfork bundle, or a
    # --- .driftproj/ folder of small pretty JSON files like Drift:
    # --- project.json + bin.json + timeline/tracks/NN-*.json, times
    # --- in integer microseconds (timelineStartUs etc.).
    FORMAT="drift-fork"; FORMAT_VERSION=1
    def _clip_drift(self,c):
        d=asdict(c)
        return {"id":c.id,"type":c.kind,"name":c.name,"path":c.path,
                "timelineStartUs":int(round(c.start*1_000_000)),
                "timelineDurationUs":int(round(c.duration*1_000_000)),
                "srcInUs":int(round(c.source_in*1_000_000)),
                "opacity":c.opacity/100.0,"rotation":c.rotation,
                "gainDb":c.gain_db,"fork":d}
    def to_drift_dict(self):
        tracks=[]
        for t in self.tracks:
            clips=sorted([c for c in self.clips if c.track==t.id],
                         key=lambda c:c.start)
            tracks.append({"id":t.id,"type":"video" if t.kind=="V" else "audio",
                           "name":t.id,"locked":t.locked,"visible":t.visible,
                           "muted":t.muted,"height":t.height,
                           "clips":[self._clip_drift(c) for c in clips]})
        return {"format":self.FORMAT,"formatVersion":self.FORMAT_VERSION,
                "name":self.name,
                "canvas":{"width":self.width,"height":self.height,
                          "fps":self.fps,"background":self.background},
                "bin":{"sources":self.sources,"sourceNames":self.source_names},
                "tracks":tracks,"playheadUs":int(round(self.playhead*1_000_000))}
    @classmethod
    def from_drift_dict(cls,d):
        cv=d.get("canvas",{})
        p=cls(d.get("name","Drift Fork Type D"),cv.get("width",1920),cv.get("height",1080))
        p.fps=cv.get("fps",30); p.background=cv.get("background","#000000")
        bin_=d.get("bin",{}); p.sources=bin_.get("sources",p.sources)
        p.source_names=bin_.get("sourceNames",{})
        ckeys=set(Clip.__dataclass_fields__); tracks=[]; clips=[]
        for t in d.get("tracks",[]):
            kind="V" if t.get("type") in ("video","V") else "A"
            tracks.append(Track(t.get("id",f"{kind}1"),kind,
                                height=t.get("height",52),locked=t.get("locked",False),
                                visible=t.get("visible",True),muted=t.get("muted",False)))
            for cd in t.get("clips",[]):
                if isinstance(cd.get("fork"),dict):
                    clips.append(Clip(**{k:v for k,v in cd["fork"].items() if k in ckeys}))
                else:
                    clips.append(Clip(path=cd.get("path",""),kind=cd.get("type","video"),
                        track=t.get("id","V1"),
                        start=cd.get("timelineStartUs",0)/1_000_000,
                        duration=cd.get("timelineDurationUs",5_000_000)/1_000_000,
                        source_in=cd.get("srcInUs",0)/1_000_000,
                        id=cd.get("id") or uuid.uuid4().hex[:10],
                        display_name=cd.get("name","")))
        if tracks: p.tracks=tracks
        p.clips=clips; p.playhead=d.get("playheadUs",0)/1_000_000
        return p
    def save(self,path):
        path=Path(path)
        if path.suffix==".driftproj" or (path.is_dir()):
            d=self.to_drift_dict(); path.mkdir(parents=True,exist_ok=True)
            (path/"timeline"/"tracks").mkdir(parents=True,exist_ok=True)
            proj={k:d[k] for k in ("format","formatVersion","name","canvas","playheadUs")}
            (path/"project.json").write_text(json.dumps(proj,indent=2)+"\n",encoding="utf-8")
            (path/"bin.json").write_text(json.dumps(d["bin"],indent=2)+"\n",encoding="utf-8")
            for old in (path/"timeline"/"tracks").glob("*.json"): old.unlink()
            for i,t in enumerate(d["tracks"],1):
                fn=f"{i:02d}-{t['type']}-{t['name'].lower()}.json"
                (path/"timeline"/"tracks"/fn).write_text(
                    json.dumps(t,indent=2)+"\n",encoding="utf-8")
            (path/"README.txt").write_text(
                "Drift Fork Type D project folder (Drift-style layout).\n"
                "project.json = canvas, bin.json = library, timeline/tracks/*.json = channels/clips (microseconds).\n",
                encoding="utf-8")
            return path
        if path.suffix=="": path=path.with_suffix(".driftfork")
        path.write_text(json.dumps(self.to_drift_dict(),indent=2)+"\n",encoding="utf-8")
        return path
    @classmethod
    def load(cls,path):
        path=Path(path)
        if path.is_dir():
            proj=json.loads((path/"project.json").read_text(encoding="utf-8"))
            binf=path/"bin.json"
            tracks=[]
            for f in sorted((path/"timeline"/"tracks").glob("*.json")):
                tracks.append(json.loads(f.read_text(encoding="utf-8")))
            d=dict(proj); d["tracks"]=tracks
            d["bin"]=json.loads(binf.read_text(encoding="utf-8")) if binf.is_file() else {}
            return cls.from_drift_dict(d)
        d=json.loads(path.read_text(encoding="utf-8"))
        if d.get("format")==cls.FORMAT or "canvas" in d:
            return cls.from_drift_dict(d)
        return cls.from_dict(d)  # old Editor working file

def _even(v): return max(2,int(round(v/2.0))*2)

def _atempo_chain(speed):
    """ffmpeg atempo only accepts 0.5..100 per instance in modern builds,
    but chain anyway for old builds / extreme speeds."""
    out=[]; v=float(speed)
    while v>2.0: out.append("atempo=2.0"); v/=2.0
    while v<0.5: out.append("atempo=0.5"); v/=0.5
    if abs(v-1.0)>0.001: out.append(f"atempo={v:.4f}")
    return out

def build_filtergraph(project,W,H,fps,start=0.0,dur=None,
                      thumbnail_text="",thumbnail_seconds=0.0,include_audio=True):
    """THE compositor graph, shared by export and Ver B preview
    (Drift behaviour: preview and export share one compositor, layers
    in track order, upper on top; preview is the same graph at a
    smaller size). Returns (input_args, filter_complex, video_label,
    audio_label_or_None). Times in the graph are relative to `start`."""
    if dur is None: dur=max(project.duration-start,0.1)
    order={t.id:i for i,t in enumerate(project.tracks)}
    def visible(c):
        tr=project.track(c.track); return not tr or tr.visible
    def audible(c):
        tr=project.track(c.track); return not tr or not tr.muted
    visuals=sorted([c for c in project.clips
                    if c.kind in ("video","image") and visible(c)
                    and c.end>start and c.start<start+dur],
                   key=lambda c:-order.get(c.track,0))  # bottom first
    audios=[c for c in project.clips if c.kind=="audio" and audible(c)
            and c.end>start and c.start<start+dur] if include_audio else []
    bg=(getattr(project,"background","#000000") or "#000000").lstrip("#")
    if len(bg)!=6 or any(ch not in "0123456789abcdefABCDEF" for ch in bg):
        bg="000000"
    inputs=["-f","lavfi","-i",f"color=c=0x{bg}:s={W}x{H}:r={fps}:d={dur:.3f}"]
    filters=[]
    for c in visuals:
        speed=getattr(c,"speed",1.0) or 1.0
        if c.kind=="image":
            inputs+=["-loop","1","-t",f"{c.duration:.3f}","-i",c.path]
        else:
            ss=c.source_in+max(0.0,start-c.start)*speed
            inputs+=["-ss",f"{ss:.3f}","-t",f"{c.duration*speed:.3f}","-i",c.path]
    audio_input_start=1+len(visuals)
    for c in audios:
        speed=getattr(c,"speed",1.0) or 1.0
        ss=c.source_in+max(0.0,start-c.start)*speed
        inputs+=["-ss",f"{ss:.3f}","-t",f"{c.duration*speed:.3f}","-i",c.path]
    cur="[0:v]"; kx=W/max(project.width,1); ky=H/max(project.height,1)
    for i,c in enumerate(visuals):
        lab=f"[v{i}]"; out=f"[o{i}]"; speed=getattr(c,"speed",1.0) or 1.0
        info=probe(c.path)
        sw,sh=info["width"] or project.width,info["height"] or project.height
        fit=min(project.width/sw,project.height/sh)
        tw=_even(sw*fit*max(c.scale_x,1)/100.0*kx)
        th=_even(sh*fit*max(c.scale_y,1)/100.0*ky)
        chain=[f"scale={tw}:{th}","setsar=1",f"fps={fps}","format=rgba"]
        if c.kind=="video" and abs(speed-1.0)>0.001:
            chain.insert(0,f"setpts=PTS/{speed:.4f}")
        if c.flip_h: chain.append("hflip")
        if c.flip_v: chain.append("vflip")
        if c.opacity<99.5:
            chain.append(f"colorchannelmixer=aa={max(c.opacity,0)/100.0:.3f}")
        if abs(c.rotation)>0.01:
            rad=math.radians(c.rotation)
            chain.append(f"rotate={rad:.6f}:ow=rotw({rad:.6f}):oh=roth({rad:.6f}):c=none")
        rel=max(0.0,c.start-start)
        chain.append(f"setpts=PTS-STARTPTS+{rel:.3f}/TB")
        filters.append(f"[{i+1}:v]"+",".join(chain)+lab)
        filters.append(
            f"{cur}{lab}overlay=x='(W-w)/2+{c.pos_x*kx:.1f}':y='(H-h)/2+{c.pos_y*ky:.1f}'"
            f":enable='between(t,{rel:.3f},{c.end-start:.3f})'{out}")
        cur=out
    if thumbnail_text and thumbnail_seconds>0:
        txt=thumbnail_text.replace("\\","\\\\").replace(":","\\:").replace("'","\\'")
        filters.append(f"{cur}drawtext=text='{txt}':fontsize={max(36,W//12)}:fontcolor=white:"
                       f"borderw=6:bordercolor=black:x=(w-text_w)/2:y=h*0.18:"
                       f"enable='lt(t,{thumbnail_seconds:.3f})'[vout]")
        cur="[vout]"
    audio_labels=[]
    for j,c in enumerate(audios):
        lab=f"[a{j}]"; speed=getattr(c,"speed",1.0) or 1.0
        ms=int(max(0.0,c.start-start)*1000)
        chain=["aresample=48000"]+_atempo_chain(speed)
        if abs(c.gain_db)>0.01: chain.append(f"volume={c.gain_db:.2f}dB")
        chain.append(f"adelay={ms}|{ms}")
        filters.append(f"[{audio_input_start+j}:a]"+",".join(chain)+lab)
        audio_labels.append(lab)
    audio_label=None
    if audio_labels:
        filters.append("".join(audio_labels)+
                       f"amix=inputs={len(audio_labels)}:duration=first:dropout_transition=0[aout]")
        audio_label="[aout]"
    if not filters:
        filters.append("[0:v]null[vout]"); cur="[vout]"
    return inputs,";".join(filters),cur,audio_label

def export_project(project,out_path,ffmpeg=None,crf=17,progress=None,
                   thumbnail_text="",thumbnail_seconds=0.0):
    """Render timeline with the shared compositor graph (upper tracks
    overlay lower, hidden/muted skipped, transform/gain/speed applied)."""
    ffmpeg=ffmpeg or find_tool("ffmpeg")
    if not project.clips: raise ValueError("Timeline is empty")
    dur=max(project.duration,0.1); W,H,fps=project.width,project.height,project.fps
    inputs,graph,cur,audio_label=build_filtergraph(
        project,W,H,fps,0.0,dur,thumbnail_text,thumbnail_seconds)
    cmd=[ffmpeg,"-y","-nostdin"]+inputs+["-filter_complex",graph,"-map",cur]
    if audio_label: cmd+=["-map",audio_label,"-c:a","aac","-b:a","192k"]
    cmd+=["-t",f"{dur:.3f}","-c:v","libx264","-crf",str(crf),"-preset","veryfast",
          "-pix_fmt","yuv420p","-r",str(fps),"-movflags","+faststart",str(out_path)]
    r=run_hidden(cmd,capture_output=True,text=True)
    if r.returncode!=0:
        raise RuntimeError((r.stderr or "ffmpeg failed")[-2000:])
    return Path(out_path)
