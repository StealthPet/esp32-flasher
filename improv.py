"""Improv Wi-Fi over serial: hand Wi-Fi details to a freshly flashed board through USB.

Spoken by WLED, ESPHome, OpenMQTTGateway and others. Spec: https://www.improv-wifi.com/serial/
Packet: b"IMPROV" | version 1 | type | length | data | checksum (sum of everything before, & 0xFF)
"""
from __future__ import annotations

import time

import serial

HEADER = b"IMPROV"
VERSION = 1
TYPE_STATE, TYPE_ERROR, TYPE_RPC, TYPE_RESULT = 0x01, 0x02, 0x03, 0x04
CMD_WIFI, CMD_STATE, CMD_INFO, CMD_SCAN = 0x01, 0x02, 0x03, 0x04
STATES = {0x01: "awaiting authorization", 0x02: "ready", 0x03: "connecting", 0x04: "connected"}
ERRORS = {0x01: "the board didn't understand the request", 0x02: "the board doesn't know that command",
          0x03: "the board couldn't join that network (wrong password, or out of range?)",
          0x04: "not authorized", 0xFF: "unknown error"}


class ImprovError(Exception):
    pass


def packet(ptype: int, data: bytes) -> bytes:
    body = HEADER + bytes([VERSION, ptype, len(data)]) + data
    return body + bytes([sum(body) & 0xFF])


def rpc(cmd: int, payload: bytes = b"") -> bytes:
    return packet(TYPE_RPC, bytes([cmd, len(payload)]) + payload)


def wifi_payload(ssid: str, password: str) -> bytes:
    s, p = ssid.encode("utf-8"), password.encode("utf-8")
    if len(s) > 32:
        raise ImprovError("Wi-Fi names can be at most 32 characters.")
    if len(p) > 64:
        raise ImprovError("Wi-Fi passwords can be at most 64 characters.")
    return bytes([len(s)]) + s + bytes([len(p)]) + p


def parse_strings(data: bytes) -> list[str]:
    out, i = [], 0
    while i < len(data):
        n = data[i]
        out.append(data[i + 1:i + 1 + n].decode("utf-8", "replace"))
        i += 1 + n
    return out


class Parser:
    """Pulls Improv packets out of a serial stream that also carries normal log output."""

    def __init__(self):
        self.buf = bytearray()
        self.text = bytearray()  # everything that wasn't a packet (boot log etc.)

    def feed(self, data: bytes) -> list[tuple[int, bytes]]:
        self.buf += data
        out = []
        while True:
            i = self.buf.find(HEADER)
            if i < 0:
                keep = len(HEADER) - 1  # a header may be split across reads
                self.text += self.buf[:-keep] if len(self.buf) > keep else b""
                del self.buf[:max(0, len(self.buf) - keep)]
                return out
            self.text += self.buf[:i]
            del self.buf[:i]
            del self.text[:-4096]
            if len(self.buf) < 9:
                return out
            length = self.buf[8]
            if len(self.buf) < 10 + length:
                return out
            pkt = bytes(self.buf[:10 + length])
            if pkt[6] == VERSION and sum(pkt[:-1]) & 0xFF == pkt[-1]:
                out.append((pkt[7], pkt[9:9 + length]))
                del self.buf[:10 + length]
            else:  # not really a packet; skip the header and keep looking
                del self.buf[:len(HEADER)]


class Improv:
    def __init__(self, port: str, baud: int = 115200, cancel=None):
        self.cancel = cancel
        self.ser = serial.Serial()
        self.ser.port, self.ser.baudrate, self.ser.timeout = port, baud, 0.1
        self.ser.dtr = False  # don't reset the board just by opening the port
        self.ser.rts = False
        self.ser.open()
        self.parser = Parser()
        self.state: int | None = None

    def close(self):
        try:
            self.ser.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def _wait(self, want_cmd: int | None, timeout: float, until_state: set[int] | None = None):
        """Read until an RPC result for want_cmd (-> list of results) or a wanted state (-> state)."""
        results: list[list[str]] = []
        end = time.time() + timeout
        while time.time() < end:
            if self.cancel and self.cancel.is_set():
                raise ImprovError("Cancelled.")
            for ptype, data in self.parser.feed(self.ser.read(256)):
                if ptype == TYPE_STATE and data:
                    self.state = data[0]
                    if until_state and self.state in until_state:
                        return self.state
                elif ptype == TYPE_ERROR and data and data[0] != 0:
                    raise ImprovError(ERRORS.get(data[0], f"error {data[0]}"))
                elif ptype == TYPE_RESULT and len(data) >= 2 and data[0] == want_cmd:
                    strings = parse_strings(data[2:2 + data[1]])
                    if want_cmd != CMD_SCAN:
                        return strings
                    if not strings:  # the empty result ends a scan
                        return results
                    results.append(strings)
        if want_cmd == CMD_SCAN and results:
            return results
        return None

    def hello(self, timeout: float = 20.0) -> dict | None:
        """Ask for state + device info, retrying while the board boots. None = no Improv here."""
        end = time.time() + timeout
        while time.time() < end:
            self.ser.write(rpc(CMD_STATE))
            self.ser.write(rpc(CMD_INFO))
            info = self._wait(CMD_INFO, 1.5)
            if info:
                return {"firmware": info[0] if info else "", "version": info[1] if len(info) > 1 else "",
                        "chip": info[2] if len(info) > 2 else "", "name": info[3] if len(info) > 3 else "",
                        "state": STATES.get(self.state, "unknown"), "state_code": self.state}
            if self.state is not None:  # answers state but not info (older firmware)
                return {"firmware": "", "version": "", "chip": "", "name": "", "state": STATES.get(self.state, "unknown"),
                        "state_code": self.state}
        return None

    def scan(self, timeout: float = 15.0) -> list[dict]:
        self.ser.write(rpc(CMD_SCAN))
        found = self._wait(CMD_SCAN, timeout) or []
        nets = {}
        for r in found:
            if r and r[0]:
                rssi = int(r[1]) if len(r) > 1 and r[1].lstrip("-").isdigit() else -100
                if r[0] not in nets or rssi > nets[r[0]]["rssi"]:
                    nets[r[0]] = {"ssid": r[0], "rssi": rssi, "secure": len(r) < 3 or r[2].upper() not in ("NO", "OPEN", "FALSE")}
        return sorted(nets.values(), key=lambda n: -n["rssi"])

    def provision(self, ssid: str, password: str, timeout: float = 40.0) -> list[str]:
        """Send Wi-Fi details; returns the URLs the board reports (often its web page)."""
        self.ser.write(rpc(CMD_WIFI, wifi_payload(ssid, password)))
        result = self._wait(CMD_WIFI, timeout)
        if result is None:
            if self.state == 0x04:
                return []
            raise ImprovError("The board didn't confirm it joined the network in time.")
        return [u for u in result if u]
