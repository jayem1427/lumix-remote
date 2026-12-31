# lumix-remote

Control a Panasonic Lumix G7 over Wi-Fi from a browser: live view, power zoom, manual focus,
touch AF, record, photo, and copying files off the card.

![Shoot tab: live view with zoom, focus, shutter and view controls](docs/shoot.png)

- **No installs.** Python standard library only: one server script, one camera module, one HTML page.
- **Runs anywhere Python runs.** Windows, macOS and Linux; any browser on the same machine.
- **Built for rigs.** Hold-to-zoom and hold-to-focus controls, keyboard shortcuts, and view rotation for
  cameras mounted sideways or upside down on a gimbal.

It speaks the same HTTP API as the Panasonic Image App, so other Wi-Fi Lumix bodies of the same era
(GH4, G80/G85, GX85 and similar) will probably work. Only the G7 has been tested.

---

## Contents

- [Requirements](#requirements)
- [Quick start](#quick-start)
- [Using the GUI](#using-the-gui)
- [Camera settings and video preview](#camera-settings-and-video-preview)
- [Gimbal and person tracking](#gimbal-and-person-tracking)
- [Transferring files](#transferring-files)
- [Command line](#command-line)
- [How it works](#how-it-works)
- [cam.cgi reference](#camcgi-reference)
- [Using it from your own code](#using-it-from-your-own-code)
- [Troubleshooting](#troubleshooting)
- [Status](#status)
- [Roadmap](#roadmap)

## Requirements

| | |
|---|---|
| Python | 3.9 or newer |
| Camera | Lumix with Wi-Fi (tested on G7, firmware 2.8) |
| Zoom | A **power zoom** lens, e.g. Lumix 14-42 PZ or 45-175 PZ. A manual zoom ring can't be driven. |
| Focus | Any focus-by-wire Micro Four Thirds lens, with the camera's focus mode set to **MF** |
| Firewall | Incoming UDP on port **49199** allowed for Python (live view) |
| Gimbal (optional) | DJI RS 3 Mini, and a PC with Bluetooth LE. `pip install bleak` |
| Tracking (optional) | `pip install ultralytics` (pulls in PyTorch, about 1 GB). Runs on the CPU at about 15 fps |

For the gimbal and tracking, a virtual environment keeps those packages apart:

```
python -m venv .venv
.venv\Scripts\python -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
.venv\Scripts\python -m pip install ultralytics bleak lap
.venv\Scripts\python app.py
```

## Quick start

1. **Put the camera in remote mode.** On the G7: **Wi-Fi > New Connection > Remote Shooting & View**.
2. **Get the camera and computer on one network.** Either way works:
   - **Your home Wi-Fi (recommended).** On the screen that asks you to connect a smartphone, press
     **DISP.**, choose **Via Network**, then pick your network from the list and enter its password
     (DISP. also switches the keyboard between letters, numbers and symbols). The G7 joins 2.4 GHz
     networks only. Your computer keeps its internet connection.
   - **The camera's own network.** Join the network named after the camera, e.g. `G7-1A2B3C`. The
     camera is then at `192.168.54.1`, and your computer has no internet while connected.

   To see where the camera is:

   ```
   python lumix.py find
   ```

   ```
   10.0.0.25        G7-1A2B3C  batt=3/3
   ```

3. **Run the smoke test.** The first time, the camera asks whether to allow **G7Remote**; choose Yes.
   Add `--ip` with the address from `find` if the camera is on your home network.

   ```
   python lumix.py --ip 10.0.0.25 test
   ```

   Each step prints PASS or FAIL with its timing:

   ```
   PASS  connect                         694 ms  ok
   PASS  getstate                         14 ms  batt=2/3, cammode=rec, ...
   PASS  zoom in 1s                     1282 ms
   PASS  zoom out 1s                    1025 ms
   ...
   PASS  touch AF center                  32 ms
   PASS  live view frame                1592 ms  saved liveview.jpg (22344 bytes)
   ```

4. **Start the GUI.** It opens http://localhost:8754 in your browser and searches for cameras. Pick
   yours and press **Connect**. The last address you connected to is remembered.

   ```
   python app.py
   ```

   ![Connect screen](docs/connect.png)

To try the interface without a camera, run `python app.py --demo`. It simulates the camera's replies,
plays a test image as live view and fills the card with sample files. The screenshots here are from
demo mode.

## Using the GUI

The **Shoot** tab is live view plus controls. Buttons act while held, and so do their keys, so a zoom
or focus move stops the moment you let go (or the window loses focus).

| Action | Control | Key |
|---|---|---|
| Zoom tele / wide | hold **T** / **W** | hold **E** / **Q** |
| Focus near / far | hold **Near** / **Far** | hold **A** / **D** |
| Autofocus at center | **AF center** | **F** |
| Autofocus at a point | click the live view | |
| Fast zoom and focus | **Speed: Fast** | hold **Shift** |
| Start / stop recording | red button | **R** |
| Take a photo | **Photo** | **P** |
| Show a photo as a 4K video frame | **Video preview** | **L** |
| Rotate view 90 deg | **Rotate** | **V** (Shift+V turns back) |
| Mirror view | **Mirror** | **M** |
| Thirds grid | | **G** |

The header shows battery, recording time left on the card, and the link state. The footer shows the
last command, the camera's reply and the round-trip time, which is handy when something misbehaves.

**Rotate and Mirror** change only what you see, never the recording. Click-to-focus is mapped back to
the sensor, so it still lands where you click. Both settings are remembered by the browser.

## Camera settings and video preview

Live view is only 640x480, the most the G7 sends, so it can't show how a shot will really look.
**Video preview** (key **L**) takes a photo, copies it here and shows it full screen, cropped and sized
like a video frame. It takes about 12 seconds, plus the exposure if the scene is dark. The photo stays on the
card and is also saved in the download folder.

- **Too dark for video?** Video can't expose for longer than one frame. If the photo did, the preview is
  darkened to match and says by how much. **Video brightness** switches that off.
- **Blown highlights** (**H**) paints areas with no detail left in red; useful on shiny metal.
- **Compare last** (**C**) puts the previous shot next to this one; move the mouse to slide the divider.
- Click the picture for actual size, click again to fit.

It is a close estimate, not a recording: video is compressed harder, a still can't show motion blur, and the 4K
crop is approximate.

The **Exposure** panel sets aperture, ISO, brightness (EV), white balance, color profile, video format and the
focus marks in live view. It lists only what the camera allows in its current mode, so shutter speed appears only
in modes that let you set it. **Looks** saves those settings under a name, in this browser, so later shots match.

To make recordings follow the aperture and ISO you pick, turn the camera's mode dial to Creative Video and
choose the exposure mode in its Motion Picture menu.

## Gimbal and person tracking

The **Gimbal** panel drives a DJI RS 3 Mini over Bluetooth LE, with no phone and no extra hardware.
Close the Ronin app first, because the gimbal accepts one connection at a time.

| Action | Control | Key |
|---|---|---|
| Connect the gimbal | **Connect gimbal** | **B** |
| Pan and tilt | hold the arrow pad | hold the arrow keys (Shift doubles the speed) |
| Stop | **STOP** | **Esc** |
| Follow a person | **Track person** | **T** |
| Follow up and down as well | **Tilt** | |

**Track person** finds people in the live view with YOLO (`yolo11n`, downloaded on first use, 5 MB).
It draws a box around each person and follows whoever is in frame: the same person while they stay
visible, otherwise the nearest or biggest one. The gimbal pans to keep that person's upper body near the centre of the frame, and **Speed** sets
how fast it may turn. Rotate and Mirror are taken into account, so it works with a portrait-mounted
camera.

**First use.** Nobody records which way the gimbal turns for a positive command, so the tracker
learns it. In the first second or two of following someone, it checks whether the person moves toward
the centre or away from it, and reverses the direction if needed. The result is saved in
`~/.g7remote.json`, and the arrow keys use it too. Delete that file to learn again.

**Safety.** The gimbal moves only while commands keep arriving. The server stops it 0.6 s after the
last one, so a closed tab, a crashed browser or a lost connection all leave it still. Using the arrow
pad pauses tracking until you let go.

The gimbal can also be driven from the command line:

```
python gimbal.py scan                 # is it there?
python gimbal.py listen 10            # print what it sends
python gimbal.py move yaw 300 1.5     # pan at speed 300 for 1.5 s
python gimbal.py selftest             # protocol checks, no gimbal needed
```

## Transferring files

The **Files** tab switches the camera to playback, which pauses live view, and lists the card.

![Files tab: thumbnail grid with filters and download](docs/files.png)

- Click tiles to select, Shift-click for a range. **Select new** picks everything not yet downloaded.
- Filter by **All / Photos / Videos**.
- **Download** saves to `~/Pictures/G7` (on Windows, `C:\Users\<you>\Pictures\G7`) with a progress bar.
  Files already there at the same size are marked **SAVED** and skipped, so repeat downloads are cheap.
- **Open folder** opens the download folder in your file manager.
- Switching back to **Shoot** returns the camera to record mode and restarts live view.

Choose another folder with `python app.py --dest D:\footage`.

Wi-Fi transfer is much slower than a card reader, so it suits photos and short clips better than an
hour of footage.

## Command line

```
python lumix.py find                            # search the network for cameras
python lumix.py test [--record]                 # smoke test; --record also shoots a 3 s clip
python lumix.py files                           # list every file and resource URL on the card
python lumix.py raw mode=camcmd value=zoomstop  # send any cam.cgi request, print the raw reply
python lumix.py --ip 192.168.54.1 ...           # camera address (that's the default)

python app.py [--ip IP] [--port 8754] [--dest DIR] [--demo] [--no-browser]
python gimbal.py scan | listen [s] | move <yaw|roll|pitch> <speed> <s> | raw <set> <id> <hex> | selftest
```

## How it works

```
 Browser (index.html)          app.py (localhost:8754)                 Camera (192.168.54.1)
 ---------------------         -----------------------                 ---------------------
 POST /api/cmd  ------------>  Lumix.zoom/focus/...   -- HTTP GET -->  cam.cgi           :80
 GET  /stream   <-- MJPEG ---  LiveView               <-- UDP JPEG --  live view    -> :49199
 POST /api/files/* -------->   MediaServer.list       -- SOAP ------>  UPnP ContentDirectory
                               download()             <-- HTTP ------  original files
```

The camera runs its own Wi-Fi access point and serves three things:

1. **`cam.cgi` (HTTP, port 80).** Every control is a GET request such as
   `/cam.cgi?mode=camcmd&value=tele-fast`. Replies are XML (`<camrply><result>ok</result>...`), except
   focus, which replies with comma-separated text (`ok,512,1024`).
2. **Live view (UDP).** After `mode=startstream&value=49199` the camera sends a stream of UDP packets
   to the requesting host, each holding a small header and then one JPEG frame. The stream stops unless
   it is polled, so `LiveView` calls `getstate` every 2 s and restarts the stream if frames stall.
   `app.py` re-serves the frames to the browser as MJPEG.
3. **File server (UPnP, playback mode only).** After `mode=camcmd&value=playmode` the camera exposes a
   UPnP ContentDirectory. `MediaServer` finds it through SSDP discovery (falling back to
   `:60606/Server0/CDS_control`) and pages through it with SOAP `Browse` calls. Each file comes with
   several resources: the original, a large preview and a thumbnail.

**Finding the camera.** `discover()` sends an SSDP search out of every network interface, keeps the
devices whose reply names Panasonic, adds `192.168.54.1` for the direct-connection case, and keeps
only those that answer `getstate`. The camera's name comes from its UPnP device description.

**Connecting.** The client first sends `mode=accctrl&type=req_acc` with a device ID and the name
`G7Remote`. If the camera answers `ok_under_research`, it is showing an approval prompt and the client
keeps asking until you accept. Then it confirms with `getstate` and switches to record mode.

**The gimbal.** The RS 3 Mini speaks DJI's DUML framing over a Bluetooth LE service (`fff0`):
commands go to characteristic `fff5` and status frames arrive on `fff4`. A frame is `0x55`, a length
and version, a CRC-8 of that header, sender and receiver IDs, a sequence number, a command set and ID,
the payload and a CRC-16. Both CRCs were checked against frames captured from the gimbal. Movement is
set `0x04`, ID `0x0C`: three 16-bit speeds (yaw, roll, pitch) and a flag byte. The gimbal keeps
moving only while the command is repeated, so it is sent 10 times a second.

**Tracking.** `tracker.py` reads each live-view frame, runs YOLO with ByteTrack so every person keeps
an ID, and turns the target's distance from the centre into a pan speed (proportional, with a little
damping for the live-view lag of about 0.2 s).

**Safety.** Hold controls send a stop on release, on pointer cancel, on window blur and when the tab is
hidden. Focus repeats only after the previous request has returned, so slow replies don't pile up.

## cam.cgi reference

The requests this project uses. All are `http://192.168.54.1/cam.cgi?` plus the query.

| Purpose | Query |
|---|---|
| Request access | `mode=accctrl&type=req_acc&value=<uuid>&value2=<name>` |
| Status | `mode=getstate` |
| Record / playback mode | `mode=camcmd&value=recmode` / `playmode` |
| Zoom | `mode=camcmd&value=tele-fast` / `tele-normal` / `wide-normal` / `wide-fast` |
| Stop zoom | `mode=camcmd&value=zoomstop` |
| Focus step | `mode=camctrl&type=focus&value=wide-normal` (near), `tele-normal` (far); `-fast` for big steps |
| Touch AF | `mode=camctrl&type=touch&value=<x>/<y>&value2=on` (x, y in 0..1000) |
| Record | `mode=camcmd&value=video_recstart` / `video_recstop` |
| Photo | `mode=camcmd&value=capture`, then `capture_cancel` |
| Read a setting | `mode=getsetting&type=iso` (also `focal`, `shtrspeed`, `whitebalance`, `colormode`, `exposure`, `peaking`, `videoquality`) |
| Change a setting | `mode=setsetting&type=iso&value=3200`; aperture is `type=focal&value=<256 x Av>/256`, e.g. `2048/256` for f/16 |
| Available options | `mode=getinfo&type=curmenu` (`allmenu` for every value, `lens` for the aperture range) |
| Live view | `mode=startstream&value=<udp port>` / `mode=stopstream` |

`getstate` fields seen on the G7 include `batt` (`2/3`), `cammode`, `rec` (`on`/`off`),
`remaincapacity` (photos left), `video_remaincapacity` (seconds left), `sd_memory`, `temperature`,
`lens` and `version`.

## Using it from your own code

`lumix.py` is importable:

```python
from lumix import Lumix, LiveView

cam = Lumix("192.168.54.1")
cam.connect()                    # waits for approval on the camera if needed
print(cam.state()["batt"])

cam.zoom("in", fast=True)
cam.zoom_stop()
cam.focus("near")
cam.touch_af(0.5, 0.5)
cam.record(True)

live = LiveView(cam)
live.start()
seq, jpeg = live.wait_frame(0, timeout=3)
live.stop()
```

Failures raise `CameraError` with the request and the camera's reply, e.g.
`mode=camctrl&type=focus&value=wide-normal -> 'err_reject'`.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `err_reject` on connect | The camera hasn't approved this device. Accept the prompt on the camera; the client waits up to 45 s. |
| `no reply from 192.168.54.1` | The computer isn't on the camera's Wi-Fi, or the camera has left remote mode. Rejoin the network. |
| `find` shows nothing | The camera isn't waiting in Remote Shooting & View, or it's on another network. A VPN can also hide local devices; enable its LAN access option. |
| The camera's address changed | Your router assigned a new one. Run `find`, or reserve an address for the camera in the router. |
| Connect works, no live view | The firewall is blocking UDP 49199. Allow Python on private networks. |
| Focus says `err_reject` | Set the focus mode lever to **MF**. |
| Zoom says `needs a power zoom lens` | The lens has a manual zoom ring. |
| Near and Far are reversed | Swap the two values of `FOCUS_WORD` at the top of `lumix.py`. |
| Phone app disconnects | The camera takes one Wi-Fi client at a time. Disconnect the other device first. |
| Page shows "Connect to the camera" and nothing works | You opened `index.html` straight from disk. Run `python app.py` and use http://localhost:8754. |
| `Address already in use` | Another copy of `app.py` is running. Close it, or pass `--port`. |

## Status

| Feature | G7, tested |
|---|---|
| Connect and approval prompt | yes |
| Camera on home Wi-Fi (Via Network) and discovery | yes |
| Status readout | yes |
| Power zoom | yes |
| Touch AF | yes |
| Live view | yes |
| Manual focus | not yet (needs MF mode) |
| Photo | yes |
| Record | not yet |
| Camera settings and video preview | yes (shutter speed not yet) |
| Copying a photo off the card | yes |
| Files tab listing | yes |
| Files tab download | not yet (works in `--demo`) |
| Gimbal pan (RS 3 Mini, Bluetooth) | yes |
| Gimbal tilt | not yet (speed slot assumed) |
| Person tracking (pan, portrait-mounted camera) | yes |

## Roadmap

- **Gimbal buttons.** The RS 3 Mini's record and trigger buttons don't send anything over this
  link. Mapping them to the camera would need the PC to pose as a supported camera.
- Confirm the tilt and roll speed slots, and the speed unit.
- Serve the GUI from the bridge so a phone can be the monitor.

## Disclaimer

An independent project, not affiliated with or endorsed by Panasonic or DJI. Lumix is a trademark of
Panasonic. The API was learned from how the camera answers its own app; use at your own risk.
