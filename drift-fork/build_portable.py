"""Build Drift Fork V0.02 Type D Windows horizontal zip: Ver A + Ver B. Chat only."""
import shutil, subprocess, sys, zipfile, json
from pathlib import Path
ROOT=Path(__file__).resolve().parent
DL=Path.home()/"workspace/episode-to-montage/build/downloads"
BUILDS=[("Dev/Ver A","Drift Fork Type D Ver A","A"),("Dev/Ver B","Drift Fork Type D Ver B","B")]
ZIP=Path.home()/"workspace/goals/offline-video-editing-software-for-windows-and-android/files/Drift-Fork-V0.02-Type-D-Windows-Portable.zip"
def extract(z,d):
    d.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(z) as zf: zf.extractall(d)
def build(arc,name,engine):
    dist=ROOT/"dist"/arc
    if dist.exists(): shutil.rmtree(dist)
    dist.mkdir(parents=True)
    for f in ("app.py","editor_core.py","mpv_player.py","launcher.c"):
        shutil.copy2(ROOT/"src"/f,dist/f)
    shutil.copy2(ROOT/"README.md",dist/"README.md")
    (dist/"instance.json").write_text(json.dumps({"name":name,"engine":engine}),encoding="utf-8")
    (dist/"assets").mkdir()
    for f in ("app-icon.ico","app-icon.png"): shutil.copy2(ROOT/"assets"/f,dist/"assets"/f)
    for sub in ("PNGtuber","Image","Music"):
        d=dist/"library"/sub; d.mkdir(parents=True)
        (d/"README.txt").write_text(f"Put {sub} library files here.\n")
    # python runtime
    py=dist/"runtime/python"; extract(DL/"python-embed.zip",py)
    for pth in py.glob("python*._pth"):
        lines=[l for l in pth.read_text().splitlines() if l.strip() not in ("#import site","import site")]
        pth.write_text("\n".join(lines+["Lib\\site-packages","import site"])+"\n")
    sp=py/"Lib/site-packages"; sp.mkdir(parents=True)
    for whl in sorted(DL.glob("*.whl")):
        if "addons" in whl.name:
            keep_mm=("PySide6/QtMultimedia.pyd","PySide6/QtMultimediaWidgets.pyd",
                     "PySide6/Qt6Multimedia.dll","PySide6/Qt6MultimediaWidgets.dll",
                     "PySide6/avcodec-63.dll","PySide6/avformat-63.dll",
                     "PySide6/avutil-61.dll","PySide6/swresample-7.dll",
                     "PySide6/swscale-10.dll",
                     "PySide6/plugins/multimedia/ffmpegmediaplugin.dll",
                     "PySide6/plugins/multimedia/windowsmediaplugin.dll")
            with zipfile.ZipFile(whl) as zf:
                for n in keep_mm:
                    dest=sp/n; dest.parent.mkdir(parents=True,exist_ok=True)
                    dest.write_bytes(zf.read(n))
            continue
        extract(whl,sp)
    pyside=sp/"PySide6"
    for junk in ("translations","examples","qml","resources","include","typesystems"):
        shutil.rmtree(pyside/junk,ignore_errors=True)
    keep={"QtCore","QtGui","QtWidgets","QtMultimedia","QtMultimediaWidgets"}
    drop=("Qt6MultimediaQuick","Qt6Qml","Qt6Quick","Qt6Designer","Qt6Pdf","Qt6Sql","Qt6Test","Qt6Help","Qt6Svg",
          "Qt6Concurrent","Qt6Xml","Qt6PrintSupport","Qt6UiTools","Qt6Labs","Qt6ShaderTools",
          "Qt6DBus","Qt6MultimediaQuick","Qt6Web","Qt6Charts","Qt6DataVisualization",
          "Qt6Positioning","Qt6Sensors","Qt6Serial","Qt6Bluetooth","Qt6Nfc","Qt6RemoteObjects",
          "Qt6Scxml","Qt6StateMachine","Qt6TextToSpeech","Qt6VirtualKeyboard","Qt6Wayland",
          "Qt6SpatialAudio")
    for path in list(pyside.iterdir()):
        if not path.is_file(): continue
        if (path.suffix==".pyd" and path.name.split(".")[0] not in keep) or \
           (path.suffix==".dll" and path.name.startswith(drop)) or path.suffix==".exe":
            path.unlink()
    plugins=pyside/"plugins"
    if plugins.is_dir():
        for sub in plugins.iterdir():
            if sub.is_dir() and sub.name not in ("platforms","imageformats","styles","iconengines","multimedia"):
                shutil.rmtree(sub,ignore_errors=True)
    # ffmpeg
    tools=dist/"tools"; tools.mkdir(); lic=dist/"licenses"; lic.mkdir()
    with zipfile.ZipFile(DL/"ffmpeg-win.zip") as zf:
        for n in zf.namelist():
            b=Path(n).name
            if b in ("ffmpeg.exe","ffprobe.exe"): (tools/b).write_bytes(zf.read(n))
            elif b=="LICENSE": (lic/"FFmpeg-LICENSE.txt").write_bytes(zf.read(n))
    # bundled libmpv for smooth Preview + Source Preview (as Nip/Remix)
    mpv_dll=Path.home()/"workspace/episode-to-montage/build/mpv-win/libmpv-2.dll"
    assert mpv_dll.is_file(), "libmpv-2.dll missing"
    shutil.copy2(mpv_dll,tools/"libmpv-2.dll")
    for src_name,dst_name in (("mpv-LICENSE.txt","mpv-LICENSE-GPL-2.0.txt"),
                              ("mpv-Copyright.txt","mpv-Copyright.txt")):
        src=DL/src_name
        if src.is_file(): shutil.copy2(src,lic/dst_name)
    if (py/"LICENSE.txt").is_file(): shutil.copy2(py/"LICENSE.txt",lic/"Python-LICENSE.txt")
    if (DL/"LGPL-3.0.txt").is_file(): shutil.copy2(DL/"LGPL-3.0.txt",lic/"Qt-PySide6-LGPL-3.0.txt")
    # launcher with orange cat icon
    zig=Path.home()/"workspace/episode-to-montage/build/tools/zig/zig"
    exe_name=f"{name} Horizontal.exe"
    rc=dist/"app.rc"; rc.write_text('1 ICON "assets/app-icon.ico"\n')
    cmd=[str(zig),"cc","-target","x86_64-windows-gnu","-O2","-municode",
         "-Wl,--subsystem,windows",f'-DAPP_TITLE=L"{name}"',
         "-o",str(dist/exe_name),str(ROOT/"src/launcher.c"),str(rc)]
    subprocess.run(cmd,check=True,cwd=dist)
    rc.unlink(); (dist/exe_name).with_suffix(".pdb").unlink(missing_ok=True)
    total=sum(p.stat().st_size for p in dist.rglob("*") if p.is_file())
    print(arc,f"{total/1e6:.0f} MB"); return arc,dist
def main():
    dists=[build(*b) for b in BUILDS]
    ZIP.parent.mkdir(parents=True,exist_ok=True); ZIP.unlink(missing_ok=True)
    with zipfile.ZipFile(ZIP,"w",zipfile.ZIP_DEFLATED,compresslevel=6) as zf:
        for arc,dist in dists:
            for p in sorted(dist.rglob("*")):
                if p.is_file(): zf.write(p,Path(arc)/p.relative_to(dist))
    print("zip",ZIP,ZIP.stat().st_size)
if __name__=="__main__": main()
