"""Flashing over Wi-Fi.

discover()      finds boards on the local network with mDNS (no extra packages: a tiny DNS-SD browser)
espota_upload() the ArduinoOTA protocol (Arduino sketches with ArduinoOTA, PlatformIO 'espota')
http_upload()   a firmware file POSTed to the board's web updater (WLED, Tasmota, ESPHome web_server, HTTPUpdateServer)
app_image()     picks / cuts the app image out of a full flash layout (OTA only replaces the app)
"""
from __future__ import annotations

import hashlib
import random
import re
import socket
import struct
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

MDNS_ADDR, MDNS_PORT = "224.0.0.251", 5353
SERVICES = {
    "_arduino._tcp.local": "arduino",      # ArduinoOTA (Arduino core, PlatformIO, many projects)
    "_esphomelib._tcp.local": "esphome",
    "_wled._tcp.local": "wled",
    "_http._tcp.local": "http",
}


class OtaError(Exception):
    pass


# --------------------------------------------------------------------------- mDNS
def _qname(name: str) -> bytes:
    return b"".join(bytes([len(p)]) + p.encode() for p in name.split(".") if p) + b"\0"


def _query(names: list[str]) -> bytes:
    head = struct.pack(">HHHHHH", 0, 0, len(names), 0, 0, 0)
    return head + b"".join(_qname(n) + struct.pack(">HH", 12, 1) for n in names)  # PTR, IN


def _read_name(msg: bytes, i: int, depth=0) -> tuple[str, int]:
    labels = []
    while True:
        if i >= len(msg) or depth > 20:
            raise ValueError("bad name")
        n = msg[i]
        if n == 0:
            return ".".join(labels), i + 1
        if n & 0xC0 == 0xC0:
            ptr = ((n & 0x3F) << 8) | msg[i + 1]
            rest, _ = _read_name(msg, ptr, depth + 1)
            labels.append(rest)
            return ".".join(l for l in labels if l), i + 2
        labels.append(msg[i + 1:i + 1 + n].decode("utf-8", "replace"))
        i += 1 + n


def parse_mdns(msg: bytes) -> list[tuple[str, int, object]]:
    """-> [(name, type, value)] for PTR / SRV / TXT / A records in one mDNS message."""
    try:
        _, flags, qd, an, ns, ar = struct.unpack(">HHHHHH", msg[:12])
    except struct.error:
        return []
    i = 12
    try:
        for _ in range(qd):
            _, i = _read_name(msg, i)
            i += 4
        out = []
        for _ in range(an + ns + ar):
            name, i = _read_name(msg, i)
            rtype, _, _, rdlen = struct.unpack(">HHIH", msg[i:i + 10])
            i += 10
            rd = msg[i:i + rdlen]
            if rtype == 12:
                out.append((name, 12, _read_name(msg, i)[0]))
            elif rtype == 33:
                prio, weight, port = struct.unpack(">HHH", rd[:6])
                out.append((name, 33, (port, _read_name(msg, i + 6)[0])))
            elif rtype == 16:
                txt, j = {}, 0
                while j < len(rd):
                    n = rd[j]
                    k, _, v = rd[j + 1:j + 1 + n].decode("utf-8", "replace").partition("=")
                    if k:
                        txt[k.lower()] = v
                    j += 1 + n
                out.append((name, 16, txt))
            elif rtype == 1 and rdlen == 4:
                out.append((name, 1, socket.inet_ntoa(rd)))
            i += rdlen
        return out
    except (ValueError, struct.error, IndexError):
        return []


def discover(timeout: float = 3.0, cancel=None) -> list[dict]:
    """Boards that announce an OTA-capable service: [{name, host, ip, port, kind, txt}]."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
    sock.bind(("", 0))
    sock.settimeout(0.25)
    records: list[tuple[str, int, object]] = []
    try:
        q = _query(list(SERVICES))
        end = time.time() + timeout
        next_send = 0.0
        while time.time() < end:
            if cancel and cancel.is_set():
                break
            if time.time() >= next_send:
                sock.sendto(q, (MDNS_ADDR, MDNS_PORT))
                next_send = time.time() + 1.0
            try:
                data, addr = sock.recvfrom(9000)
            except socket.timeout:
                continue
            except OSError:
                break
            for rec in parse_mdns(data):
                records.append(rec + (addr[0],))
    finally:
        sock.close()
    return devices_from(records)


def devices_from(records: list[tuple[str, int, object, str]]) -> list[dict]:
    """Turn (name, type, value, source address) mDNS records into a list of boards."""
    ptr = [(n, v) for n, t, v, _ in records if t == 12 and n.lower() in SERVICES]
    srv = {n.lower(): v for n, t, v, _ in records if t == 33}
    txt = {n.lower(): v for n, t, v, _ in records if t == 16}
    a = {n.lower(): v for n, t, v, _ in records if t == 1}
    src = {v.lower(): s for n, t, v, s in records if t == 12}  # instance -> address its answer came from
    found: dict[str, dict] = {}
    for svc, inst in ptr:
        port, host = srv.get(inst.lower(), (0, ""))
        ip = a.get(host.lower()) or src.get(inst.lower())
        if not ip:
            continue
        kind = SERVICES[svc.lower()]
        t = txt.get(inst.lower(), {})
        label = inst.split("._", 1)[0]
        if kind == "http" and not re.search(r"tasmota|wled|esphome|esp", (label + host).lower()):
            continue  # printers, NAS boxes...
        dev = {"name": label, "host": host.rstrip("."), "ip": ip, "port": port, "kind": kind, "txt": t}
        old = found.get(ip)
        rank = ["arduino", "esphome", "wled", "http"]
        if not old or rank.index(kind) < rank.index(old["kind"]):
            found[ip] = dev
    for d in found.values():
        d["method"] = method_for(d)
        d["chip"] = chip_hint(d)
    return sorted(found.values(), key=lambda d: d["name"].lower())


def method_for(dev: dict) -> str:
    if dev["kind"] == "arduino":
        return "espota"
    if dev["kind"] == "esphome":
        return "esphome"
    if "tasmota" in (dev["name"] + dev["host"]).lower():
        return "tasmota"
    return "http"


def chip_hint(dev: dict) -> str | None:
    import importer
    t = dev.get("txt", {})
    return importer.chip_from_board(t.get("variant", ""), t.get("board", ""), t.get("platform", ""),
                                    t.get("chip", ""), dev.get("name", ""))


# --------------------------------------------------------------------------- what to send
def app_image(files: list[tuple[int, Path]], chip: str, work: Path) -> Path:
    """OTA replaces only the app. Pick the app part of a flash layout, or cut it out of a merged image."""
    if chip == "esp8266":
        return max(files, key=lambda t: t[1].stat().st_size)[1]
    for off, p in files:
        if off >= 0x10000 and p.read_bytes()[:1] == b"\xe9":
            return p
    for off, p in files:
        if off == 0:
            data = p.read_bytes()
            for app_off in (0x10000, 0x20000):
                if len(data) > app_off and data[app_off] == 0xE9:
                    out = work / f"{p.stem}.app.bin"
                    out.write_bytes(data[app_off:].rstrip(b"\xff"))
                    return out
    raise OtaError("Couldn't find the app image to send over Wi-Fi.")


# --------------------------------------------------------------------------- ArduinoOTA (espota)
def _local_ip_for(remote: str) -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((remote, 9))
        return s.getsockname()[0]
    finally:
        s.close()


def espota_upload(ip: str, port: int, image: Path, password: str = "", progress=None, cancel=None,
                  spiffs: bool = False) -> None:
    data = image.read_bytes()
    size, md5 = len(data), hashlib.md5(data).hexdigest()
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind((_local_ip_for(ip), 0))
    server.listen(1)
    local_port = server.getsockname()[1]
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp.settimeout(10)
    try:
        invite = f"{100 if spiffs else 0} {local_port} {size} {md5}\n".encode()
        reply = b""
        for _ in range(3):
            udp.sendto(invite, (ip, port))
            try:
                reply = udp.recv(128)
                break
            except socket.timeout:
                continue
        if not reply:
            raise OtaError("The board didn't answer the OTA invitation (is ArduinoOTA running, and is the port right?).")
        text = reply.decode("utf-8", "replace").strip()
        if text.startswith("AUTH"):
            if not password:
                raise OtaError("This board wants an OTA password.")
            nonce = text.split()[1]
            h = hashlib.sha256 if len(nonce) == 64 else hashlib.md5   # newer Arduino cores use SHA-256
            cnonce = h(f"{image.name}{size}{md5}{ip}".encode()).hexdigest()
            result = h(f"{h(password.encode()).hexdigest()}:{nonce}:{cnonce}".encode()).hexdigest()
            udp.sendto(f"200 {cnonce} {result}\n".encode(), (ip, port))
            text = udp.recv(128).decode("utf-8", "replace").strip()
            if text != "OK":
                raise OtaError("Wrong OTA password.")
        elif text != "OK":
            raise OtaError(f"The board refused the update: {text}")
        server.settimeout(15)
        try:
            conn, _ = server.accept()
        except socket.timeout:
            raise OtaError("The board didn't connect back to this computer. A firewall may be blocking it.")
        with conn:
            conn.settimeout(15)
            sent = 0
            while sent < size:
                if cancel and cancel.is_set():
                    raise OtaError("Cancelled.")
                chunk = data[sent:sent + 1460]
                conn.sendall(chunk)
                sent += len(chunk)
                try:
                    conn.recv(32)  # the board acks each chunk with the byte count
                except socket.timeout:
                    raise OtaError("The board stopped answering during the upload.")
                if progress:
                    progress(sent, size)
            conn.settimeout(60)
            tail = b""
            end = time.time() + 60
            while time.time() < end and b"OK" not in tail:
                part = conn.recv(64)
                if not part:
                    break
                tail += part
            if b"OK" not in tail and b"E" in tail:
                raise OtaError(f"The board reported an error: {tail.decode('utf-8', 'replace').strip()}")
    finally:
        udp.close()
        server.close()


# --------------------------------------------------------------------------- web updaters
class _Body:
    """A multipart body that reports progress as urllib reads it."""

    def __init__(self, parts: list[bytes], progress):
        self.parts, self.progress = parts, progress
        self.total = sum(len(p) for p in parts)
        self.sent = 0
        self.buf = b"".join(parts)

    def read(self, n=-1):
        if n is None or n < 0:
            n = len(self.buf) - self.sent
        n = min(n, 16384)
        chunk = self.buf[self.sent:self.sent + n]
        self.sent += len(chunk)
        if self.progress and chunk:
            self.progress(self.sent, self.total)
        return chunk

    def __len__(self):
        return self.total


def http_upload(ip: str, image: Path, method: str = "http", password: str = "", progress=None, port: int = 80) -> str:
    path, field = ("/u2", "u2") if method == "tasmota" else ("/update", "update")
    boundary = "----esp32flasher" + uuid.uuid4().hex
    head = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; filename=\"{image.name}\"\r\n"
            f"Content-Type: application/octet-stream\r\n\r\n").encode()
    body = _Body([head, image.read_bytes(), f"\r\n--{boundary}--\r\n".encode()], progress)
    url = f"http://{ip}{'' if port in (0, 80) else ':' + str(port)}{path}"
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": f"multipart/form-data; boundary={boundary}", "Content-Length": str(len(body))})
    if password:
        import base64
        req.add_header("Authorization", "Basic " + base64.b64encode(f"admin:{password}".encode()).decode())
    if method == "tasmota":  # Tasmota wants the upload page opened first
        try:
            urllib.request.urlopen(f"http://{ip}/up?", timeout=10).read()
        except Exception:
            pass
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            text = r.read(4000).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise OtaError("The board's web updater wants a password (or it's locked in its settings).")
        if e.code == 404:
            raise OtaError(f"The board has no web updater at {path}.")
        raise OtaError(f"The board's web updater answered HTTP {e.code}.")
    except OSError as e:
        raise OtaError(f"Couldn't reach http://{ip}: {e}")
    low = re.sub(r"<[^>]+>", " ", text).lower()
    if re.search(r"\bfail|error|aborted", low) and "success" not in low:
        raise OtaError("The board rejected the update: " + " ".join(low.split())[:160])
    return " ".join(low.split())[:120]
