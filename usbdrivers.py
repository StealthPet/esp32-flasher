"""Windows: find ESP32 USB-serial chips that are plugged in but have no working driver (so no COM port appears).

Uses SetupAPI / cfgmgr32 directly through ctypes: no admin rights, no extra packages, a few milliseconds.
"""
from __future__ import annotations

import ctypes
import os
import re

if os.name == "nt":
    from ctypes import wintypes

# vid -> (chip name, where to get the driver, what to download)
DRIVERS = {
    0x10C4: ("CP210x", "https://www.silabs.com/developers/usb-to-uart-bridge-vcp-drivers?tab=downloads",
             "Download “CP210x Universal Windows Driver”, unzip it, right-click silabser.inf and choose Install."),
    0x1A86: ("CH340", "https://www.wch-ic.com/downloads/CH341SER_EXE.html",
             "Download CH341SER.EXE, run it and press Install."),
    0x0403: ("FTDI", "https://ftdichip.com/drivers/vcp-drivers/",
             "Download the Windows “setup executable” and run it."),
    0x067B: ("PL2303", "https://www.prolific.com.tw/US/ShowProduct.aspx?p_id=225&pcid=41",
             "Install Prolific's PL2303 driver. If the board still shows an error, the chip may be a clone: "
             "try an ESP32 board with a CP210x or CH340 instead."),
}
# CH9102 / CH343 use WCH's newer driver
CH343_PIDS = {0x55D2, 0x55D3, 0x55D4, 0x55D5, 0x55D8}
CH343 = ("CH9102 / CH343", "https://www.wch-ic.com/downloads/CH343SER_EXE.html",
         "Download CH343SER.EXE, run it and press Install.")

# Problem codes that mean "the driver is missing or broken" (Device Manager error codes)
PROBLEMS = {28: "no driver installed", 1: "driver not set up", 10: "the driver couldn't start the device",
            18: "the driver needs reinstalling", 31: "the driver isn't working", 37: "the driver failed to load",
            39: "the driver is damaged or missing", 52: "the driver isn't signed"}

DIGCF_PRESENT, DIGCF_ALLCLASSES = 0x2, 0x4
SPDRP_DEVICEDESC, SPDRP_FRIENDLYNAME = 0, 12
DN_HAS_PROBLEM = 0x400
INVALID_HANDLE = ctypes.c_void_p(-1).value


class SP_DEVINFO_DATA(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint32), ("ClassGuid", ctypes.c_byte * 16),
                ("DevInst", ctypes.c_uint32), ("Reserved", ctypes.c_void_p)]


def _api():
    sa, cm = ctypes.WinDLL("setupapi"), ctypes.WinDLL("cfgmgr32")
    sa.SetupDiGetClassDevsW.restype = ctypes.c_void_p
    sa.SetupDiGetClassDevsW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD]
    sa.SetupDiEnumDeviceInfo.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(SP_DEVINFO_DATA)]
    sa.SetupDiGetDeviceRegistryPropertyW.argtypes = [ctypes.c_void_p, ctypes.POINTER(SP_DEVINFO_DATA), wintypes.DWORD,
                                                     ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
    sa.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
    cm.CM_Get_Device_IDW.argtypes = [wintypes.DWORD, wintypes.LPWSTR, wintypes.ULONG, wintypes.ULONG]
    cm.CM_Get_DevNode_Status.argtypes = [ctypes.POINTER(wintypes.ULONG), ctypes.POINTER(wintypes.ULONG),
                                         wintypes.DWORD, wintypes.ULONG]
    return sa, cm


def describe(vid: int, pid: int, problem: int, name: str) -> dict:
    chip, url, how = CH343 if vid == 0x1A86 and pid in CH343_PIDS else DRIVERS[vid]
    return {"vid": vid, "pid": pid, "chip": chip, "name": name or f"{chip} USB serial", "problem": problem,
            "reason": PROBLEMS.get(problem, f"Device Manager error {problem}"), "url": url, "how": how}


def problems() -> list[dict]:
    """USB-serial chips from DRIVERS that are present but have a driver problem."""
    if os.name != "nt":
        return []
    try:
        sa, cm = _api()
    except OSError:
        return []
    h = sa.SetupDiGetClassDevsW(None, "USB", None, DIGCF_PRESENT | DIGCF_ALLCLASSES)
    if not h or h == INVALID_HANDLE:
        return []
    out, seen = [], set()
    try:
        i = 0
        while True:
            info = SP_DEVINFO_DATA()
            info.cbSize = ctypes.sizeof(SP_DEVINFO_DATA)
            if not sa.SetupDiEnumDeviceInfo(h, i, ctypes.byref(info)):
                break
            i += 1
            buf = ctypes.create_unicode_buffer(512)
            if cm.CM_Get_Device_IDW(info.DevInst, buf, 512, 0) != 0:
                continue
            m = re.match(r"USB\\VID_([0-9A-F]{4})&PID_([0-9A-F]{4})", buf.value, re.I)
            if not m:
                continue
            vid, pid = int(m.group(1), 16), int(m.group(2), 16)
            if vid not in DRIVERS:
                continue
            status, problem = wintypes.ULONG(), wintypes.ULONG()
            if cm.CM_Get_DevNode_Status(ctypes.byref(status), ctypes.byref(problem), info.DevInst, 0) != 0:
                continue
            if not (status.value & DN_HAS_PROBLEM) or problem.value not in PROBLEMS:
                continue
            name = ""
            for prop in (SPDRP_FRIENDLYNAME, SPDRP_DEVICEDESC):
                nb = ctypes.create_unicode_buffer(256)
                if sa.SetupDiGetDeviceRegistryPropertyW(h, ctypes.byref(info), prop, None, nb, ctypes.sizeof(nb), None):
                    name = nb.value
                    break
            if buf.value.upper() in seen:
                continue
            seen.add(buf.value.upper())
            out.append(describe(vid, pid, problem.value, name))
    finally:
        sa.SetupDiDestroyDeviceInfoList(h)
    return out


if __name__ == "__main__":
    import json
    print(json.dumps(problems(), indent=2, ensure_ascii=False))
