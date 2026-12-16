"""Embedded libmpv preview player (V0.07).

Replaces QtMultimedia for editor preview playback. QtMultimedia on
Windows delivered ~1 frame per 20 seconds in Cat's testing (V0.04
QVideoSink->QLabel and V0.05 native QVideoWidget both failed), so
preview now renders through libmpv -- the mpv playback engine --
embedded into a Qt widget via mpv's ``wid`` option with hardware
decoding (``hwdec=auto-safe``). mpv plays the ORIGINAL file directly:
no proxy transcode is needed before smooth playback/scrubbing.

The Windows portable bundle ships ``tools/libmpv-2.dll`` (official
mpv-player-windows libmpv build, see licenses/). If libmpv cannot be
found or fails to initialise, ``MpvPlayer.create`` raises
``MpvUnavailable`` and the editor falls back to the QtMultimedia /
poster-frame preview, so the app never hard-fails.

Only the small, stable slice of the libmpv client API is used, via
ctypes (no extra Python dependency): create/initialize, options,
commands (loadfile/seek), properties (pause/volume/time-pos) and
property-change events delivered on a daemon thread.
"""

from __future__ import annotations

import ctypes
import os
import sys
import threading
from pathlib import Path

# mpv_format
_FMT_NONE = 0
_FMT_FLAG = 3
_FMT_DOUBLE = 5

# mpv_event_id
_EV_NONE = 0
_EV_SHUTDOWN = 1
_EV_END_FILE = 7
_EV_FILE_LOADED = 8
_EV_SEEK = 20
_EV_PLAYBACK_RESTART = 21
_EV_PROPERTY_CHANGE = 22

# mpv_end_file_reason
_END_EOF = 0
_END_STOP = 2
_END_ERROR = 4


class MpvUnavailable(RuntimeError):
    """libmpv missing or failed to initialise; caller falls back."""


class _MpvEvent(ctypes.Structure):
    _fields_ = [("event_id", ctypes.c_int),
                ("error", ctypes.c_int),
                ("reply_userdata", ctypes.c_uint64),
                ("data", ctypes.c_void_p)]


class _MpvEventProperty(ctypes.Structure):
    _fields_ = [("name", ctypes.c_char_p),
                ("format", ctypes.c_int),
                ("data", ctypes.c_void_p)]


class _MpvEventEndFile(ctypes.Structure):
    _fields_ = [("reason", ctypes.c_int),
                ("error", ctypes.c_int),
                ("playlist_entry_id", ctypes.c_int64),
                ("playlist_insert_id", ctypes.c_int64),
                ("playlist_insert_num_entries", ctypes.c_int)]


def libmpv_candidates(main_dir=None):
    """Where to look for libmpv, in order. Pure (unit-testable)."""
    names = (["libmpv-2.dll", "mpv-2.dll", "libmpv.dll"]
             if sys.platform.startswith("win")
             else ["libmpv.so.2", "libmpv.so", "libmpv.dylib"])
    candidates = []
    env = os.environ.get("ETM_LIBMPV")
    if env:
        candidates.append(Path(env))
    roots = []
    if main_dir is not None:
        roots.append(Path(main_dir))
    roots.append(Path(__file__).resolve().parent)
    for root in roots:
        for sub in ("tools", ".", "runtime"):
            for name in names:
                candidates.append(root / sub / name)
    candidates.extend(Path(name) for name in names)  # system search
    return candidates


def find_libmpv(main_dir=None):
    """First existing bundled libmpv path, else a bare system name."""
    for candidate in libmpv_candidates(main_dir):
        if candidate.is_file():
            return candidate
    return None


def _load_libmpv(main_dir=None):
    bundled = find_libmpv(main_dir)
    attempts = []
    if bundled is not None:
        attempts.append(str(bundled))
        if sys.platform.startswith("win") and hasattr(os, "add_dll_directory"):
            try:
                os.add_dll_directory(str(bundled.parent))
            except OSError:
                pass
    attempts.extend(str(c) for c in libmpv_candidates(main_dir)
                    if not c.is_file())
    errors = []
    for attempt in attempts:
        try:
            return ctypes.CDLL(attempt), attempt
        except OSError as exc:
            errors.append(f"{attempt}: {exc}")
    raise MpvUnavailable(
        "libmpv not found/loadable (" + "; ".join(errors[:4]) + ")")


class MpvPlayer:
    """One embedded libmpv instance rendering into a native window.

    Callbacks (invoked on the event thread -- the GUI layer must
    marshal to its own thread, e.g. via Qt signals):
      on_position(seconds), on_pause_changed(bool),
      on_file_loaded(), on_end_file(reason), on_error(message)
    """

    def __init__(self, lib, wid, on_position=None, on_pause_changed=None,
                 on_file_loaded=None, on_end_file=None, on_error=None):
        self._lib = lib
        self._on_position = on_position
        self._on_pause_changed = on_pause_changed
        self._on_file_loaded = on_file_loaded
        self._on_end_file = on_end_file
        self._on_error = on_error
        self._handle = None
        self._thread = None
        self._closed = threading.Event()
        self._volume = 80; self._is_playing = False
        self._lock = threading.Lock()
        self._bind()
        handle = lib.mpv_create()
        if not handle:
            raise MpvUnavailable("mpv_create() returned NULL")
        self._handle = handle
        try:
            self._option("wid", str(int(wid)))
            # Hardware decode, falling back to software automatically.
            self._option("hwdec", "auto-safe")
            self._option("vo", "gpu")
            self._option("gpu-context", "auto")
            # No mpv UI chrome / input of its own: the editor drives it.
            for name, value in (
                    ("osc", "no"), ("input-default-bindings", "no"),
                    ("input-vo-keyboard", "no"), ("cursor-autohide", "no"),
                    ("terminal", "no"), ("msg-level", "all=warn"),
                    ("keep-open", "yes"), ("idle", "yes"),
                    ("pause", "yes"), ("volume", "80"), ("mute", "no"),
                    ("ao", "wasapi,auto" if sys.platform.startswith("win") else "auto"),
                    ("aid", "auto"), ("audio-device", "auto"),
                    ("audio-pitch-correction", "yes"),
                    ("video-sync", "display-resample"),
                    ("interpolation", "no"),
                    ("cache", "yes"), ("demuxer-max-bytes", "64MiB"),
                    ("hr-seek", "yes"), ("sub-auto", "no"),
                    ("audio-file-auto", "no"), ("ytdl", "no"),
                    ("config", "no"), ("load-scripts", "no")):
                self._option(name, value, required=False)
            rc = lib.mpv_initialize(handle)
            if rc < 0:
                raise MpvUnavailable(
                    f"mpv_initialize failed: {self._error(rc)}")
        except Exception:
            lib.mpv_terminate_destroy(handle)
            self._handle = None
            raise
        # Observe position + pause so the timeline/play button track
        # the engine (time-pos events are cheap; the GUI throttles).
        lib.mpv_observe_property(handle, 1, b"time-pos", _FMT_DOUBLE)
        lib.mpv_observe_property(handle, 2, b"pause", _FMT_FLAG)
        self._thread = threading.Thread(
            target=self._event_loop, name="libmpv-events", daemon=True)
        self._thread.start()

    # -- construction ----------------------------------------------------
    @classmethod
    def create(cls, wid, main_dir=None, **callbacks):
        """Load libmpv and embed it into native window ``wid``.

        Raises MpvUnavailable if the library is missing or mpv cannot
        initialise (caller falls back to the poster/Qt preview)."""
        if not wid:
            raise MpvUnavailable("no native window handle for libmpv")
        lib, _path = _load_libmpv(main_dir)
        return cls(lib, wid, **callbacks)

    def _bind(self):
        lib = self._lib
        lib.mpv_create.restype = ctypes.c_void_p
        lib.mpv_create.argtypes = []
        lib.mpv_initialize.restype = ctypes.c_int
        lib.mpv_initialize.argtypes = [ctypes.c_void_p]
        lib.mpv_terminate_destroy.restype = None
        lib.mpv_terminate_destroy.argtypes = [ctypes.c_void_p]
        lib.mpv_set_option_string.restype = ctypes.c_int
        lib.mpv_set_option_string.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
        lib.mpv_set_property_string.restype = ctypes.c_int
        lib.mpv_set_property_string.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
        lib.mpv_command.restype = ctypes.c_int
        lib.mpv_command.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_char_p)]
        lib.mpv_observe_property.restype = ctypes.c_int
        lib.mpv_observe_property.argtypes = [
            ctypes.c_void_p, ctypes.c_uint64, ctypes.c_char_p, ctypes.c_int]
        lib.mpv_wait_event.restype = ctypes.POINTER(_MpvEvent)
        lib.mpv_wait_event.argtypes = [ctypes.c_void_p, ctypes.c_double]
        lib.mpv_error_string.restype = ctypes.c_char_p
        lib.mpv_error_string.argtypes = [ctypes.c_int]
        lib.mpv_client_api_version.restype = ctypes.c_ulong
        lib.mpv_client_api_version.argtypes = []

    def api_version(self):
        version = self._lib.mpv_client_api_version()
        return (version >> 16, version & 0xFFFF)

    def _error(self, rc):
        text = self._lib.mpv_error_string(rc)
        return text.decode("utf-8", "replace") if text else f"error {rc}"

    def _option(self, name, value, required=True):
        rc = self._lib.mpv_set_option_string(
            self._handle, name.encode(), str(value).encode())
        if rc < 0 and required:
            raise MpvUnavailable(
                f"mpv option {name}={value} rejected: {self._error(rc)}")
        return rc >= 0

    def _command(self, *args):
        with self._lock:
            if self._handle is None:
                return False
            argv = (ctypes.c_char_p * (len(args) + 1))(
                *[str(a).encode("utf-8") for a in args], None)
            rc = self._lib.mpv_command(self._handle, argv)
        if rc < 0 and self._on_error is not None:
            self._on_error(f"mpv command {args[0]} failed: "
                           f"{self._error(rc)}")
        return rc >= 0

    def _set_property(self, name, value):
        with self._lock:
            if self._handle is None:
                return False
            rc = self._lib.mpv_set_property_string(
                self._handle, name.encode(), str(value).encode())
        return rc >= 0

    # -- transport ---------------------------------------------------------
    def load(self, path, start_seconds=0.0, paused=True):
        """Load a file paused (poster/first frame) or playing.
        Audio fix (Cat: playback had no audio): mute/volume/pause are
        (re)applied AFTER loadfile -- setting them only before load
        left the new file muted/silent on Windows."""
        args = ["loadfile", str(path), "replace"]
        if start_seconds:
            args.append(f"start={float(start_seconds):.3f}")
        ok = self._command(*args)
        self._set_property("aid", "auto")
        self._set_property("mute", "no")
        self._set_property("volume", str(self._volume))
        self._set_property("pause", "yes" if paused else "no")
        self._is_playing = not paused
        return ok

    def play(self):
        if self._is_playing:
            return True  # repeated play() resets audio on Windows
        self._set_property("aid", "auto")
        self._set_property("mute", "no" if self._volume > 0 else "yes")
        self._set_property("volume", str(self._volume))
        ok = self._set_property("pause", "no")
        self._is_playing = bool(ok)
        return ok

    def pause(self):
        self._is_playing = False
        return self._set_property("pause", "yes")

    def stop(self):
        return self._command("stop")

    def seek(self, seconds, exact=True):
        """Seek; exact frame when paused/scrubbing, keyframe-fast while
        dragging (the editor lands exact on release)."""
        mode = "absolute+exact" if exact else "absolute+keyframes"
        return self._command("seek", f"{max(0.0, float(seconds)):.3f}", mode)

    def set_property(self, name, value):
        return self._set_property(name, value)

    def set_speed(self, speed):
        return self._set_property("speed", f"{max(0.1,min(10.0,float(speed))):.4f}")

    def set_mute(self, muted):
        return self._set_property("mute", "yes" if muted else "no")

    def set_volume(self, percent):
        percent = max(0, min(100, int(percent)))
        if percent == self._volume and self._is_playing:
            return True
        self._volume = percent
        if self._volume > 0:
            self._set_property("mute", "no")
        return self._set_property("volume", str(self._volume))

    def close(self):
        if self._closed.is_set():
            return
        self._closed.set()
        with self._lock:
            handle, self._handle = self._handle, None
        if handle is not None:
            # terminate_destroy wakes the event thread with SHUTDOWN.
            self._lib.mpv_terminate_destroy(handle)
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    # -- events ------------------------------------------------------------
    def _event_loop(self):
        lib = self._lib
        while not self._closed.is_set():
            with self._lock:
                handle = self._handle
            if handle is None:
                return
            event = lib.mpv_wait_event(handle, 0.5)
            if not event:
                continue
            event_id = event.contents.event_id
            if event_id == _EV_NONE:
                continue
            if event_id == _EV_SHUTDOWN:
                return
            if event_id == _EV_FILE_LOADED:
                if self._on_file_loaded is not None:
                    self._on_file_loaded()
            elif event_id == _EV_END_FILE:
                reason = _END_STOP
                if event.contents.data:
                    end = ctypes.cast(
                        event.contents.data,
                        ctypes.POINTER(_MpvEventEndFile)).contents
                    reason = end.reason
                    if reason == _END_ERROR and self._on_error is not None:
                        self._on_error(
                            f"mpv could not play this file: "
                            f"{self._error(end.error)}")
                if self._on_end_file is not None:
                    self._on_end_file(reason)
            elif event_id == _EV_PROPERTY_CHANGE and event.contents.data:
                prop = ctypes.cast(
                    event.contents.data,
                    ctypes.POINTER(_MpvEventProperty)).contents
                if prop.format == _FMT_NONE or not prop.data:
                    continue
                name = (prop.name or b"").decode("utf-8", "replace")
                if name == "time-pos" and prop.format == _FMT_DOUBLE:
                    value = ctypes.cast(
                        prop.data, ctypes.POINTER(ctypes.c_double)).contents.value
                    if self._on_position is not None and value is not None:
                        self._on_position(float(value))
                elif name == "pause" and prop.format == _FMT_FLAG:
                    value = ctypes.cast(
                        prop.data, ctypes.POINTER(ctypes.c_int)).contents.value
                    if self._on_pause_changed is not None:
                        self._on_pause_changed(bool(value))
