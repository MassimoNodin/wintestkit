# Replay video: capture and encoding findings

Status: prototype findings (phase 2). The benchmark scripts were thrown away on purpose; this note
keeps what they showed.

Since then, window scope paints owned popups over the window (`screenshot.capture_app_frame`).
Desktop scope writes H.264 MP4 through Media Foundation's sink writer (`uia/video.py`). Two
findings from building it:

- The encoder turns a variable-rate input into a constant 30 frames a second by repeating
  frames. If two frames fall into one slot, one of them is dropped. Frames are therefore given
  their own slot on a 1/30 s grid, and each appears at exactly its stored `offset`.
- With B-frames (the default for the High profile), every frame lands one slot late. They are
  turned off.

On the 3440×1440 test machine a whole-screen recording now gets about 13 frames a second, up from
2.5. Most of each frame's time goes on `BitBlt` (about 86 ms); handing the frame to the encoder
takes about 5 ms. A recording averaged about 34 KiB a frame including key frames, against about
170 KiB as WebP.

## Question

The replay today is a series of lossless WebP stills. They come from `PrintWindow` on the main window
(window scope) or `BitBlt` of the virtual screen (desktop scope). Window scope misses popups such as
an open WPF dropdown, and desktop scope is slow on large screens. We want to know whether Windows
Graphics Capture (WGC) or a video codec fixes either problem.

## Method

The test app is a small WPF window, 746×412, with a combo box whose list opens 1.65 s after start. A
second process opens a red, borderless, topmost window that overlaps the main window. Its job is to
show whether another app's pixels leak into the capture. Each method captured for 5 s. For every
frame we recorded the time, whether the open list was visible, and how many red pixels were present.
The machine was Windows 11 build 26300 with a 3440×1440 monitor. WGC was driven through the
`windows-capture` Python package, with the border and cursor turned off.

## Capture results

| Method | Changed frames/s | Median capture | Open list visible | Other app's pixels | CPU (one core) |
| --- | --- | --- | --- | --- | --- |
| `PrintWindow`, main window (today's window scope) | 77.6 | 10.4 ms | never | none | 54 % |
| `PrintWindow`, main window plus its owned popups painted on top | 58.4 | 16.5 ms | 177/177 frames | none | 47 % |
| WGC, window | 48.5 | (callback) | never | none | 33 % |
| WGC, window + `IncludeSecondaryWindows` | 48.9 | (callback) | **never** | none | 28 % |
| WGC, window + `IncludeSecondaryWindows`, no overlapping app | 48.9 | (callback) | 179/179 frames | — | 32 % |
| WGC, monitor | 10.7 | (callback) | 39/39 frames | **41,639 px** | 91 % |
| `BitBlt` of the virtual screen (today's desktop scope) | 7.0 | 85.7 ms | 24/24 frames | **41,639 px** | 80 % |

The WGC monitor rate includes the Python analysis done on every frame, so WGC can capture faster
than that figure. The CPU column for that row is inflated for the same reason.

Findings:

- **`IncludeSecondaryWindows` is not reliable for this.** It only works on Windows 11 24H2 and
  later. Even there, it dropped the open list whenever another app's window overlapped the main
  window, and it gave no sign that anything was missing. With no overlapping window, it captured
  every frame. Window scope can't depend on it.
- **`PrintWindow` plus owned popups works and stays private.** First capture the main window. Then
  take each visible top-level window of the same process whose owner is the main window, from the
  bottom of the z-order up, and draw it on top. The open list appeared in every frame and nothing
  from the other app leaked in. It costs about 6 ms per frame over today's capture. One limit is that
  the prototype clipped popups to the main window. A list that hangs past the window's edge would
  need the frame to grow to cover both rectangles. Frames already carry their screen position, so
  this is possible.
- **Desktop and monitor capture include other apps.** This is expected, and it is why desktop scope
  stays opt-in. At 3440×1440 both methods are slow: `BitBlt` takes 86 ms per frame before any
  encoding.

## Encoding results

These encode the same captured frames as today's WebP stills or as H.264 at 15 fps. Each frame is
the size of the capture.

| Frames | Format | Encode per frame | Size per frame |
| --- | --- | --- | --- |
| 247 × 746×412 | lossless WebP (today) | 16.7 ms | 6.4 KiB |
| | H.264, Media Foundation (`h264_mf`), hardware | 4.5 ms | 1.0 KiB |
| | H.264, Media Foundation, software | 1.5 ms | 1.1 KiB |
| | H.264, x264 `veryfast` CRF 20 `stillimage` | 1.2 ms | 0.3 KiB |
| 36 × 3440×1440 | lossless WebP (today) | 316 ms | 174 KiB |
| | H.264, Media Foundation, hardware | 39.7 ms | 18.3 KiB |
| | H.264, Media Foundation, software | 24.7 ms | 18.2 KiB |
| | H.264, x264 `veryfast` CRF 20 `stillimage` | 18.8 ms | 6.3 KiB |

Findings:

- On the full desktop, H.264 is 8–17× faster to encode and 9–28× smaller than WebP. Today, WebP
  encoding (300+ ms) is what holds desktop scope to about 2.5 frames per second.
- Quality: PSNR is about 28 dB on the small window and 39 dB on the desktop. The low window figure
  comes from 4:2:0 chroma subsampling along coloured edges, not from a colour shift; mean error is
  under 0.6. Text looks the same at 2× zoom. A replay that must be pixel-exact would still need
  stills or 4:4:4.
- Playback: VS Code webviews play H.264 in MP4 from VS Code 1.71 onward, but not AAC audio, and
  replays have none. Browsers that open the saved HTML report play it too.
- Dependencies: the `av` (PyAV) wheel adds about 80 MB, and its bundled FFmpeg includes x264, which
  is GPL. Check that before shipping it. Media Foundation's H.264 encoder is part of Windows. It can
  be called through `comtypes` (`IMFSinkWriter`) with no new package, at about 3× the size of x264.

## What this suggests for later phases

- Window scope: add owned-popup compositing to today's `PrintWindow` capture. It is cheap, private
  and needs no new dependency.
- Desktop scope: video encoding is the big win. Capture speed would then become the limit, and WGC
  monitor capture is the faster path there.
- Keep stills for the Summary tab's "screen after this step" pictures. Those need to be exact, and a
  video seek is not.
