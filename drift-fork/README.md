# Drift Fork V0.02 Type D (Windows horizontal Ver A + Ver B, Android APK Ver A/B)

Watered-down Drift behaviour on Cat's Editor base. Cat colours, rounded
buttons/tabs. No transitions/effects. Same UI/features in Ver A and
Ver B — only the player/composition engine differs:

- **Ver A** — stacked hardware-decode libmpv layers (one per visual,
  upper on top, audio from each clip). No per-frame extraction, no
  tick-path player resets. Smoothest / lowest CPU.
- **Ver B** — Drift-style single compositor: preview and export share
  the same compositor graph (preview at half size, composited off the
  GUI thread, late frames dropped, audio-master clock). Behaviour/
  architecture reimplemented from studying Drift — no Drift source
  code copied, so no GPL obligations from copied code. If Drift code
  is ever pulled in, the result must be GPL-3.0 with source.

Layout: Library top-left (Videos/Images/Music/Templates/Library,
drag-drop auto-split), Preview middle, Properties below Preview
(draggable border), Timeline Preview/Composition right, middle bar
(Undo/Redo/Delete/Freeze/Duplicate/Transform layer, drag ↕ arrow at
extreme left resizes halves), timeline bottom half, tools left of
timeline (Select, Cut with Premiere capital-I cursor, Rate Stretch,
Ripple). Startup New/Open/Recent, `.driftfork` bundle + `.driftproj/`
folder saving, Drift-style right-click timeline menus, waveforms on
all audio tracks, undo 15 actions incl. Transform (each
click-release = 1), double-click exits Transform.

Android: same layout/features, horizontal, Ver A/B side-by-side
packages. Overlay composition preview, full-timeline export
(960x540 composited + first audio track). Not device-tested.
