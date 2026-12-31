#!/usr/bin/env python3
"""Lumix Wi-Fi remote: cam.cgi client, live view receiver and a CLI smoke test.

Speaks the HTTP API the Panasonic Image App uses. Standard library only.

    python lumix.py test                       # run the smoke test against the camera
    python lumix.py raw mode=camcmd value=tele-fast
"""
from __future__ import annotations

import argparse
import math
import re
import select
import socket
import struct
import sys
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

DEFAULT_IP = "192.168.54.1"
STREAM_PORT = 49199
DEVICE_ID = "4D454930-0100-1000-8001-0A1B2C3D4E5F"
DEVICE_NAME = "G7Remote"

# cam.cgi word that drives focus toward each end. Swap the values if Near/Far feel reversed.
FOCUS_WORD = {"near": "wide", "far": "tele"}

# Apertures in third stops: the camera's value is 256 x Av, where f-number = 2^(Av/2).
F_STOPS = ("1", "1.1", "1.2", "1.4", "1.6", "1.8", "2", "2.2", "2.5", "2.8", "3.2", "3.5", "4", "4.5", "5", "5.6",
           "6.3", "7.1", "8", "9", "10", "11", "13", "14", "16", "18", "20", "22")
# Shutter speeds: the camera's value is 256 x Tv, where time = 2^-Tv seconds.
SHUTTERS = ("30", "40", "50", "60", "80", "100", "125", "160", "200", "250", "320", "400", "500", "640", "800",
            "1000", "1300", "1600", "2000", "2500", "3200", "4000")


def _same(*names: str) -> dict[str, str]:
    return {n: n for n in names}


# Settings chosen from a list: name -> (cam.cgi type, menu item prefix, {value: label}). The camera's menu
# lists each value as an item called prefix + value, and says which are available in its current mode.
MENU_SETTINGS = {
    "iso": ("iso", "sensitivity_", {"auto": "Auto", "i_iso": "Intelligent"} | _same(
        "100", "125", "160", "200", "250", "320", "400", "500", "640", "800", "1000", "1250", "1600", "2000",
        "2500", "3200", "4000", "5000", "6400", "8000", "10000", "12800", "16000", "20000", "25600")),
    "wb": ("whitebalance", "whitebalance_", {
        "auto": "Auto", "daylight": "Daylight", "cloudy": "Cloudy", "shade": "Shade", "halogen": "Halogen",
        "flash": "Flash", "white_set1": "Custom 1", "white_set2": "Custom 2", "white_set3": "Custom 3",
        "white_set4": "Custom 4", "color_temp": "Kelvin (set on camera)"}),
    "color": ("colormode", "ph_sty_", {
        "standard": "Standard", "vivid": "Vivid", "natural": "Natural", "bw": "Monochrome", "scenery": "Scenery",
        "portrait": "Portrait", "custom": "Custom", "cinelike_d": "Cinelike D", "cinelike_v": "Cinelike V"}),
    "peaking": ("peaking", "peaking_", {"off": "Off", "low": "Low", "high": "High"}),
    "video": ("videoquality", "v_quality_", {
        "mp4_30p_100mbps_4k": "4K 30p", "mp4_25p_100mbps_4k": "4K 25p", "mp4_24p_100mbps_4k": "4K 24p",
        "mp4_60p_28mbps": "1080 60p", "mp4_50p_28mbps": "1080 50p", "mp4_30p_20mbps": "1080 30p",
        "mp4_25p_20mbps": "1080 25p"}),
}
EXPOSURE_COMP = {(str(n // 3) if n % 3 == 0 else f"{n}/3"): f"{n / 3:+.1f}" if n else "0" for n in range(-9, 10)}

# Bypass any system proxy: the camera is a local access point with no internet.
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class CameraError(RuntimeError):
    pass


class Reply:
    """A parsed cam.cgi reply. Most are XML; a few (focus) are comma-separated text."""

    def __init__(self, raw: str):
        self.raw = raw.strip()
        self.fields: dict[str, str] = {}
        self.values: list[str] = []
        if self.raw.startswith("<"):
            root = ET.fromstring(self.raw)
            self.result = (root.findtext("result") or "").strip()
            state = root.find("state")
            if state is not None:
                self.fields = {c.tag: (c.text or "").strip() for c in state}
        else:
            parts = self.raw.split(",")
            self.result, self.values = parts[0], parts[1:]

    @property
    def ok(self) -> bool:
        return self.result.startswith("ok")


class Lumix:
    def __init__(self, ip: str = DEFAULT_IP, timeout: float = 3.0):
        self.ip = ip
        self.timeout = timeout

    def cgi(self, mode: str, check: bool = True, timeout: float | None = None, **params: str) -> Reply:
        query = urllib.parse.urlencode({"mode": mode, **params}, safe="/")
        url = f"http://{self.ip}/cam.cgi?{query}"
        # The camera drops the odd request while it applies a change. Reads are safe to repeat; actions aren't.
        for tries_left in (1, 0) if mode.startswith("get") else (0,):
            try:
                with _opener.open(url, timeout=timeout or self.timeout) as r:
                    reply = Reply(r.read().decode("utf-8", "replace"))
                break
            except (OSError, ET.ParseError) as e:
                if not tries_left:
                    raise CameraError(f"no reply from {self.ip}: {e}") from e
        if check and not reply.ok:
            raise CameraError(f"{query} -> {reply.result or reply.raw[:80]!r}")
        return reply

    # --- session -------------------------------------------------------------------------
    def connect(self, approve_timeout: float = 45.0, on_wait=None) -> dict:
        """Request access, wait for approval on the camera, then switch it to record mode."""
        deadline = time.monotonic() + approve_timeout
        while True:
            acc = self.cgi("accctrl", check=False, type="req_acc", value=DEVICE_ID, value2=DEVICE_NAME)
            # "ok_under_research" means the camera is showing an approval prompt.
            if acc.result != "ok_under_research":
                break
            if time.monotonic() > deadline:
                raise CameraError(f"no approval on the camera within {approve_timeout:.0f}s")
            if on_wait:
                on_wait()
            time.sleep(1.0)
        try:
            state = self.state()
        except CameraError as e:
            raise CameraError(f"{e} (access request said {acc.result!r})") from e
        self.cgi("camcmd", value="recmode")
        return {"access": acc.result, "state": state}

    def state(self) -> dict:
        return self.cgi("getstate").fields

    # --- lens ----------------------------------------------------------------------------
    def zoom(self, direction: str, fast: bool = False) -> Reply:
        word = {"in": "tele", "out": "wide"}[direction]
        return self.cgi("camcmd", value=f"{word}-{'fast' if fast else 'normal'}")

    def zoom_stop(self) -> Reply:
        return self.cgi("camcmd", value="zoomstop")

    def focus(self, direction: str, fast: bool = False) -> Reply:
        word = FOCUS_WORD[direction]
        return self.cgi("camctrl", type="focus", value=f"{word}-{'fast' if fast else 'normal'}")

    def touch_af(self, x: float, y: float) -> Reply:
        """Focus at a point; x and y are 0..1 across the frame."""
        px, py = (min(1000, max(0, round(v * 1000))) for v in (x, y))
        return self.cgi("camctrl", type="touch", value=f"{px}/{py}", value2="on")

    # --- shutter -------------------------------------------------------------------------
    def record(self, start: bool) -> Reply:
        return self.cgi("camcmd", value="video_recstart" if start else "video_recstop")

    def capture(self) -> Reply:
        reply = self.cgi("camcmd", value="capture")
        self.cgi("camcmd", check=False, value="capture_cancel")
        return reply

    # --- exposure settings -----------------------------------------------------------------
    def get_setting(self, name: str) -> str:
        """Read one setting, e.g. get_setting("iso") -> "200"."""
        raw = self.cgi("getsetting", type=name).raw
        node = ET.fromstring(raw).find("settingvalue") if raw.startswith("<") else None
        return (node.get(name) or "") if node is not None else ""

    def set_setting(self, name: str, value: str) -> Reply:
        """Change a setting by the names used in settings(); value is the camera's own form."""
        if name in MENU_SETTINGS:
            kind, _, labels = MENU_SETTINGS[name]
            valid = value in labels
        elif name == "ev":
            kind, valid = "exposure", value in EXPOSURE_COMP
        elif name in ("aperture", "shutter"):
            kind, valid = {"aperture": "focal", "shutter": "shtrspeed"}[name], re.fullmatch(r"-?\d{1,4}/256", value)
        else:
            raise ValueError(f"unknown setting {name!r}")
        if not valid:
            raise ValueError(f"bad {name} value {value!r}")
        return self.cgi("setsetting", type=kind, value=value)

    def settings(self) -> dict:
        """Every setting the camera will change right now: {name: {"value": v, "options": [[v, label], ...]}}."""
        menu = ET.fromstring(self.cgi("getinfo", type="curmenu").raw)
        strip = len("menu_item_id_")
        on = {i.get("id", "")[strip:] for i in menu.iter("item") if i.get("enable") == "yes"}
        out = {}

        def add(name, kind, options):
            value = self.get_setting(kind)
            if value and all(v != value for v, _ in options):
                options = [[value, value], *options]
            if len(options) > 1:
                out[name] = {"value": value, "options": options}

        if "aperture" in on:
            stops = self.apertures()
            now = self.get_setting("focal")
            if now and all(v != now for v, _ in stops):
                stops = sorted([*stops, [now, "f/" + f_number(int(now.split("/")[0]))]],
                               key=lambda s: int(s[0].split("/")[0]))
            add("aperture", "focal", stops)
        if "shutter_speed" in on:
            add("shutter", "shtrspeed", [[f"{round(256 * math.log2(int(t)))}/256", f"1/{t}"] for t in SHUTTERS])
        if "exposure2" in on:
            add("ev", "exposure", [[v, label] for v, label in EXPOSURE_COMP.items()])
        for name, (kind, prefix, labels) in MENU_SETTINGS.items():
            add(name, kind, [[v, label] for v, label in labels.items() if prefix + v in on])
        return out

    def apertures(self) -> list[list[str]]:
        """Third-stop apertures the lens can do, widest first: [["925/256", "f/3.5"], ...]."""
        limits = self.cgi("getinfo", type="lens").values  # smallest opening, widest opening, ...
        hi, lo = (int(v.split("/")[0]) for v in limits[:2])
        out = [[f"{lo}/256", "f/" + f_number(lo)]]
        for i, f in enumerate(F_STOPS):
            av = round(i * 256 / 3)
            if lo + 43 < av <= hi:  # more than half a third-stop above the widest
                out.append([f"{av}/256", "f/" + f])
        return out

    # --- files ---------------------------------------------------------------------------
    # Changing mode is slow while the camera is still writing to the card, so allow it extra time.
    def play_mode(self) -> None:
        self.cgi("camcmd", timeout=15, value="playmode")

    def rec_mode(self) -> None:
        self.cgi("camcmd", timeout=15, value="recmode")

    def capture_and_wait(self, settle: float = 5.0) -> None:
        """Take a photo and wait for it to be written. Returns when the photos-left count drops, or after
        settle seconds: the count is the camera's estimate and doesn't move for every photo."""
        before = self.state().get("remaincapacity")
        self.capture()
        deadline = time.monotonic() + settle
        while time.monotonic() < deadline:
            time.sleep(0.4)
            try:
                if self.state().get("remaincapacity") != before:
                    return
            except CameraError:
                pass  # it can miss a poll while busy

    def newest_photo(self) -> CamFile:
        """The last photo on the card, without listing everything. The camera must be in play mode."""
        photo = MediaServer(self.ip).newest_photo()
        if photo is None:
            raise CameraError("no photo found on the card")
        return photo

    def files(self) -> list[CamFile]:
        """List the card's contents. The camera must be in play mode."""
        return MediaServer(self.ip).list()


# --- file server (UPnP ContentDirectory, available in play mode) ---------------------------
DIDL = {
    "didl": "urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/",
    "dc": "http://purl.org/dc/elements/1.1/",
    "upnp": "urn:schemas-upnp-org:metadata-1-0/upnp/",
}
BROWSE = """<?xml version="1.0" encoding="utf-8"?>
<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">
<s:Body><u:Browse xmlns:u="urn:schemas-upnp-org:service:ContentDirectory:1" xmlns:pana="urn:schemas-panasonic-com:pana">
<ObjectID>{oid}</ObjectID><BrowseFlag>BrowseDirectChildren</BrowseFlag><Filter>*</Filter>
<StartingIndex>{start}</StartingIndex><RequestedCount>{count}</RequestedCount><SortCriteria></SortCriteria>
<pana:X_FromCP>LumixLink2.0PC</pana:X_FromCP>
</u:Browse></s:Body></s:Envelope>"""


class CamFile:
    def __init__(self, oid: str, title: str, upnp_class: str, date: str, res: list[dict]):
        self.id, self.title, self.date, self.res = oid, title, date, res
        mime = " ".join(r["protocol"] for r in res).lower()
        self.kind = "video" if "video" in upnp_class or "video/" in mime else "photo"
        self.original = self._pick(lambda r: "/DO" in r["url"]) or (max(res, key=lambda r: r["size"]) if res else None)
        self.thumb = self._pick(lambda r: "/DT" in r["url"] or "JPEG_TN" in r["protocol"])
        self.preview = self._pick(lambda r: "/DL" in r["url"] or "JPEG_LRG" in r["protocol"])

    def _pick(self, test):
        return next((r for r in self.res if test(r)), None)

    @property
    def filename(self) -> str:
        url = self.original["url"] if self.original else ""
        name = urllib.parse.urlparse(url).path.rsplit("/", 1)[-1]
        # Original URLs look like /DO1000123.JPG; the camera's own name is the part after the prefix.
        return name[2:] if name[:2] in ("DO", "DT", "DL") else (name or self.title)

    def to_json(self) -> dict:
        return {
            "id": self.id, "title": self.title, "name": self.filename, "kind": self.kind, "date": self.date,
            "size": self.original["size"] if self.original else 0, "has_thumb": bool(self.thumb or self.preview),
        }


class MediaServer:
    def __init__(self, ip: str):
        self.ip = ip
        self._control: str | None = None

    def control_url(self) -> str:
        if self._control:
            return self._control
        loc = self._ssdp_location()
        if loc:
            desc = ET.fromstring(_opener.open(loc, timeout=5).read())
            for svc in desc.iter("{urn:schemas-upnp-org:device-1-0}service"):
                if "ContentDirectory" in (svc.findtext("{urn:schemas-upnp-org:device-1-0}serviceType") or ""):
                    path = svc.findtext("{urn:schemas-upnp-org:device-1-0}controlURL") or ""
                    self._control = urllib.parse.urljoin(loc, path)
                    return self._control
        self._control = f"http://{self.ip}:60606/Server0/CDS_control"
        return self._control

    def _ssdp_location(self) -> str | None:
        msg = (
            "M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 2\r\n"
            "ST: urn:schemas-upnp-org:service:ContentDirectory:1\r\n\r\n"
        ).encode()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(2.5)
            for dest in ((self.ip, 1900), ("239.255.255.250", 1900)):
                try:
                    s.sendto(msg, dest)
                except OSError:
                    pass
            deadline = time.monotonic() + 2.5
            while time.monotonic() < deadline:
                try:
                    data, addr = s.recvfrom(4096)
                except (socket.timeout, OSError):
                    break
                if addr[0] != self.ip:
                    continue
                for line in data.decode("utf-8", "replace").splitlines():
                    if line.lower().startswith("location:"):
                        return line.split(":", 1)[1].strip()
        return None

    def browse(self, oid: str, start: int, count: int) -> tuple[ET.Element, int]:
        body = BROWSE.format(oid=oid, start=start, count=count).encode()
        req = urllib.request.Request(self.control_url(), data=body, headers={
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPACTION": '"urn:schemas-upnp-org:service:ContentDirectory:1#Browse"',
        })
        try:
            raw = _opener.open(req, timeout=10).read()
        except OSError as e:
            raise CameraError(f"file listing failed at {self.control_url()}: {e}") from e
        env = ET.fromstring(raw)
        result = next((el.text for el in env.iter() if el.tag.endswith("Result")), "") or ""
        total = next((el.text for el in env.iter() if el.tag.endswith("TotalMatches")), "0") or "0"
        return ET.fromstring(result or "<DIDL-Lite/>"), int(total)

    def list(self, oid: str = "0", depth: int = 0) -> list[CamFile]:
        out: list[CamFile] = []
        start, page = 0, 50
        while True:
            didl, total = self.browse(oid, start, page)
            children = list(didl)
            for el in children:
                if el.tag.endswith("container") and depth < 3:
                    out += self.list(el.get("id", ""), depth + 1)
                elif el.tag.endswith("item"):
                    out.append(self._item(el))
            start += len(children)
            if not children or start >= total:
                return out

    def newest_photo(self, oid: str = "0", depth: int = 0) -> CamFile | None:
        _, total = self.browse(oid, 0, 1)
        end = total
        while end > 0:
            start = max(0, end - 20)
            didl, _ = self.browse(oid, start, end - start)
            items = [self._item(e) for e in didl if e.tag.endswith("item")]
            photos = [f for f in items if f.kind == "photo" and f.original]
            if photos:
                return max(photos, key=lambda f: f.filename)
            if depth < 3:
                for c in reversed([e for e in didl if e.tag.endswith("container")]):
                    found = self.newest_photo(c.get("id", ""), depth + 1)
                    if found:
                        return found
            end = start
        return None

    @staticmethod
    def _item(el: ET.Element) -> CamFile:
        res = [{
            "url": (r.text or "").strip(),
            "protocol": r.get("protocolInfo", ""),
            "size": int(r.get("size") or 0),
        } for r in el.findall("didl:res", DIDL)]
        return CamFile(
            el.get("id", ""),
            el.findtext("dc:title", "", DIDL),
            el.findtext("upnp:class", "", DIDL),
            el.findtext("dc:date", "", DIDL),
            res,
        )


def _local_ipv4() -> list[str]:
    """This machine's IPv4 addresses, so SSDP can be sent out of every interface."""
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    for probe in ("192.168.54.1", "10.255.255.255"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((probe, 9))
                ips.add(s.getsockname()[0])
        except OSError:
            pass
    return sorted(ip for ip in ips if not ip.startswith(("127.", "169.254.")))


def discover(timeout: float = 2.5) -> list[dict]:
    """Find Lumix cameras: SSDP on every interface, plus the camera's own access point address.

    Returns [{"ip", "name", "batt"}], each confirmed by a getstate reply.
    """
    msg = (
        "M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 2\r\n"
        "ST: ssdp:all\r\n\r\n"
    ).encode()
    found: dict[str, str] = {}  # ip -> description URL
    socks = []
    for ip in _local_ipv4():
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.bind((ip, 0))
            s.setblocking(False)
            s.sendto(msg, ("239.255.255.250", 1900))
            socks.append(s)
        except OSError:
            pass
    deadline = time.monotonic() + timeout
    while socks and time.monotonic() < deadline:
        ready, _, _ = select.select(socks, [], [], max(0.0, deadline - time.monotonic()))
        for s in ready:
            try:
                data, addr = s.recvfrom(4096)
            except OSError:
                continue
            head = data.decode("utf-8", "replace")
            if "panasonic" not in head.lower():
                continue
            loc = next((l.split(":", 1)[1].strip() for l in head.splitlines() if l.lower().startswith("location:")), "")
            found.setdefault(addr[0], loc)
    for s in socks:
        s.close()
    found.setdefault(DEFAULT_IP, "")

    def confirm(item):
        ip, loc = item
        cam = Lumix(ip, timeout=1.5)
        try:
            state = cam.cgi("getstate", check=False)
        except CameraError:
            return None
        if not state.result:
            return None
        name = ""
        if loc:
            try:
                desc = ET.fromstring(fetch(loc, timeout=2))
                name = next((el.text or "" for el in desc.iter() if el.tag.endswith("friendlyName")), "")
            except (CameraError, ET.ParseError):
                pass
        return {"ip": ip, "name": name.strip(), "batt": state.fields.get("batt", "")}

    with ThreadPoolExecutor(8) as ex:
        return [c for c in ex.map(confirm, found.items()) if c]


def f_number(av256: int) -> str:
    """Nearest marked f-number for a camera aperture value."""
    i = round(av256 * 3 / 256)
    return F_STOPS[i] if 0 <= i < len(F_STOPS) else f"{2 ** (av256 / 512):.1f}"


def read_exposure(jpeg: bytes) -> dict:
    """Exposure time (s), f-number and ISO from a JPEG's EXIF block; missing values are left out."""
    out: dict = {}
    base = jpeg.find(b"Exif\0\0", 0, 65536) + 6
    if base < 6:
        return out
    try:
        order = "<" if jpeg[base:base + 2] == b"II" else ">"

        def u(fmt, at):
            return struct.unpack_from(order + fmt, jpeg, base + at)

        def tags(ifd):
            for k in range(u("H", ifd)[0]):
                at = ifd + 2 + 12 * k
                yield u("H", at)[0], at + 8

        exif = next((u("I", at)[0] for tag, at in tags(u("I", 4)[0]) if tag == 0x8769), None)
        for tag, at in tags(exif) if exif else ():
            if tag in (0x829A, 0x829D):  # ExposureTime, FNumber: rationals
                num, den = u("II", u("I", at)[0])
                if den:
                    out["exposure" if tag == 0x829A else "f"] = num / den
            elif tag == 0x8827:
                out["iso"] = u("H", at)[0]
    except struct.error:
        pass
    return out


def fetch(url: str, timeout: float = 10.0) -> bytes:
    try:
        with _opener.open(url, timeout=timeout) as r:
            return r.read()
    except OSError as e:
        raise CameraError(f"fetch failed for {url}: {e}") from e


def download(url: str, dest_path, progress=None, chunk: int = 256 * 1024) -> int:
    """Stream url to dest_path via a .part file; progress(bytes_done) is called per chunk."""
    import os
    tmp = f"{dest_path}.part"
    done = 0
    try:
        with _opener.open(url, timeout=20) as r, open(tmp, "wb") as f:
            while True:
                buf = r.read(chunk)
                if not buf:
                    break
                f.write(buf)
                done += len(buf)
                if progress:
                    progress(done)
    except OSError as e:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise CameraError(f"download failed for {url}: {e}") from e
    os.replace(tmp, dest_path)
    return done


class LiveView:
    """Receives the camera's UDP live view and keeps the latest JPEG frame."""

    def __init__(self, cam: Lumix, port: int = STREAM_PORT):
        self.cam, self.port = cam, port
        self.frame: bytes | None = None
        self.seq = 0
        self.last_frame_at = 0.0
        self._cond = threading.Condition()
        self._stop = threading.Event()
        self._sock: socket.socket | None = None

    @property
    def running(self) -> bool:
        return self._sock is not None

    def start(self) -> None:
        if self.running:
            return
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("", self.port))
        sock.settimeout(1.0)
        self._sock = sock
        self._stop.clear()
        try:
            # Playback resets the size to 320x240, and a new size only takes effect before the stream starts.
            self.cam.cgi("setsetting", check=False, type="liveviewsize", value="vga")
            self.cam.cgi("startstream", value=str(self.port))
        except CameraError:
            self.stop()
            raise
        threading.Thread(target=self._recv, daemon=True).start()
        threading.Thread(target=self._keepalive, daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        if self._sock:
            try:
                self.cam.cgi("stopstream", check=False)
            except CameraError:
                pass
            self._sock.close()
            self._sock = None

    def wait_frame(self, last_seq: int, timeout: float = 2.0) -> tuple[int, bytes | None]:
        """Block until a frame newer than last_seq arrives; returns (seq, frame or None)."""
        with self._cond:
            self._cond.wait_for(lambda: self.seq != last_seq, timeout)
            if self.seq == last_seq:
                return last_seq, None
            return self.seq, self.frame

    def _recv(self) -> None:
        while not self._stop.is_set() and self._sock:
            try:
                data, _ = self._sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            start = data.find(b"\xff\xd8")  # JPEG starts after a variable-length header
            if start < 0:
                continue
            with self._cond:
                self.frame = data[start:]
                self.seq += 1
                self.last_frame_at = time.monotonic()
                self._cond.notify_all()

    def _keepalive(self) -> None:
        # The camera drops the stream unless it is polled; restart it if frames stall.
        while not self._stop.wait(2.0):
            try:
                self.cam.cgi("getstate", check=False)
                if time.monotonic() - self.last_frame_at > 4.0:
                    self.cam.cgi("startstream", check=False, value=str(self.port))
            except CameraError:
                pass


# --- CLI -----------------------------------------------------------------------------------
def _step(name: str, fn):
    t = time.perf_counter()
    try:
        out = fn()
        print(f"  PASS  {name:<28} {1000 * (time.perf_counter() - t):6.0f} ms  {out if out else ''}")
        return True
    except Exception as e:  # noqa: BLE001 - report every failure and keep going
        print(f"  FAIL  {name:<28} {e}")
        return False


def smoke_test(cam: Lumix, record: bool) -> int:
    print(f"Lumix smoke test -> {cam.ip}\n")
    prompted = []

    def waiting():
        if not prompted:
            print(f"  ....  approve \"{DEVICE_NAME}\" on the camera screen")
            prompted.append(True)

    if not _step("connect", lambda: cam.connect(on_wait=waiting)["access"]):
        print("\nIf the camera is unreachable, join its Wi-Fi (Wi-Fi > New Connection > Remote Shooting & View).")
        return 1
    _step("getstate", lambda: ", ".join(f"{k}={v}" for k, v in cam.state().items()))

    def zoom(direction):
        cam.zoom(direction)
        time.sleep(1.0)
        cam.zoom_stop()

    if not _step("zoom in 1s", lambda: zoom("in")):
        print("        zoom needs a power zoom lens (e.g. 14-42 PZ, 45-175 PZ)")
    _step("zoom out 1s", lambda: zoom("out"))

    def nudge(direction):
        reply = None
        for _ in range(5):
            reply = cam.focus(direction)
            time.sleep(0.1)
        return ",".join(reply.values) if reply and reply.values else None

    _step("focus near x5", lambda: nudge("near"))
    _step("focus far x5", lambda: nudge("far"))
    _step("touch AF center", lambda: cam.touch_af(0.5, 0.5) and None)

    def grab():
        live = LiveView(cam)
        live.start()
        try:
            _, frame = live.wait_frame(0, timeout=4.0)
            if frame is None:
                raise CameraError("no frames in 4s (Windows firewall may block UDP 49199)")
            with open("liveview.jpg", "wb") as f:
                f.write(frame)
            return f"saved liveview.jpg ({len(frame)} bytes)"
        finally:
            live.stop()

    _step("live view frame", grab)

    if record:
        def clip():
            cam.record(True)
            time.sleep(3.0)
            cam.record(False)

        _step("record 3s clip", clip)
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--ip", default=DEFAULT_IP)
    sub = p.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("test", help="run the smoke test")
    t.add_argument("--record", action="store_true", help="also record a 3 s clip")
    r = sub.add_parser("raw", help="send one cam.cgi request, e.g. mode=camcmd value=zoomstop")
    r.add_argument("params", nargs="+")
    sub.add_parser("files", help="list the card's files (switches the camera to play mode)")
    sub.add_parser("find", help="search the network for cameras")
    args = p.parse_args()

    if args.cmd == "find":
        cams = discover()
        for c in cams:
            print(f"{c['ip']:15}  {c['name'] or 'Lumix'}  batt={c['batt']}")
        if not cams:
            print("No camera found. Is Remote Shooting & View waiting for a connection?")
        return 0 if cams else 1
    cam = Lumix(args.ip)
    if args.cmd == "test":
        return smoke_test(cam, args.record)
    if args.cmd == "files":
        cam.connect()
        cam.play_mode()
        time.sleep(1.0)
        ms = MediaServer(cam.ip)
        print("control:", ms.control_url())
        for f in ms.list():
            print(f"{f.kind:5} {f.filename:16} {f.date:20} {f.original['size'] if f.original else 0:>10}")
            for res in f.res:
                print(f"        {res['size']:>10}  {res['protocol'][:60]:60}  {res['url']}")
        cam.rec_mode()
        return 0
    params = dict(kv.split("=", 1) for kv in args.params)
    print(cam.cgi(params.pop("mode"), check=False, **params).raw)
    return 0


if __name__ == "__main__":
    sys.exit(main())
