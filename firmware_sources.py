"""Where firmware comes from: turns a catalog build entry into the files to download.

A build entry (catalog.json -> firmware[].builds[chip]) is one of:

  {"url": ".../x.bin", "offset": "0x0"}                       a fixed "latest" file
  {"page": "...", "pattern": "regex", "base": "...", "pick": "highest"}
                                                               newest link found on a web page
  {"manifest": ".../manifest.json"}                            an ESP Web Tools manifest
  {"manifest_page": "...", "manifest_pattern": "regex"}        ...whose name has a version in it
  {"github": "owner/repo", "asset": "regex", "offset": "0x10000"}
                                                               an asset of the latest GitHub release

Any of them can add "zip_member": "regex" (the download is a zip; flash the file inside it)
and "parts": [{"url": ..., "offset": ...}] (extra files such as a bootloader).
"""
from __future__ import annotations

import json
import re
import urllib.parse
import zipfile
from pathlib import Path

# ESP Web Tools "chipFamily" names
CHIP_FAMILY = {
    "esp32": "ESP32", "esp32s2": "ESP32-S2", "esp32s3": "ESP32-S3", "esp32c2": "ESP32-C2",
    "esp32c3": "ESP32-C3", "esp32c5": "ESP32-C5", "esp32c6": "ESP32-C6", "esp32c61": "ESP32-C61",
    "esp32h2": "ESP32-H2", "esp32p4": "ESP32-P4", "esp8266": "ESP8266",
}
FAMILY_CHIP = {v: k for k, v in CHIP_FAMILY.items()}


class SourceError(Exception):
    pass


def version_key(text: str) -> tuple:
    """Sort key for the version in a file name: the last dotted number (v1.24.1, V4.1.1.0, 11.0.0),
    otherwise every number in it (espruino_2v29)."""
    dotted = re.findall(r"\d+(?:\.\d+)+", text)
    return tuple(int(n) for n in re.findall(r"\d+", dotted[-1] if dotted else text))


def _offset(v) -> int:
    if isinstance(v, int):
        return v
    return int(str(v), 0)


def file_name(url: str) -> str:
    name = urllib.parse.unquote(urllib.parse.urlparse(url).path.rsplit("/", 1)[-1]) or "firmware.bin"
    return re.sub(r"[^\w.\-]", "_", name)


def _newest(matches: list[str]) -> str:
    return max(matches, key=version_key)


def parse_manifest(manifest: dict, manifest_url: str, chip: str) -> list[dict]:
    """The parts of an ESP Web Tools manifest for one chip, with absolute URLs."""
    family = CHIP_FAMILY.get(chip, chip.upper())
    for b in manifest.get("builds", []):
        if b.get("chipFamily") == family and b.get("parts"):
            return [{"url": urllib.parse.urljoin(manifest_url, p["path"]), "offset": _offset(p["offset"])}
                    for p in b["parts"]]
    raise SourceError(f"The install manifest has no build for {family}.")


def manifest_chips(manifest: dict) -> list[str]:
    return [FAMILY_CHIP[b["chipFamily"]] for b in manifest.get("builds", [])
            if b.get("chipFamily") in FAMILY_CHIP and b.get("parts")]


def resolve(b: dict, chip: str, get_text) -> tuple[str | None, list[dict]]:
    """-> (version or None, [{"url", "offset", "zip_member"?}]). get_text(url) fetches a page."""
    version = None
    member = b.get("zip_member")
    if "manifest" in b or "manifest_page" in b:
        url = b.get("manifest")
        if not url:
            html = get_text(b["manifest_page"])
            found = re.findall(b["manifest_pattern"], html)
            if not found:
                raise SourceError(f"Couldn't find an install manifest on {b['manifest_page']}.")
            url = urllib.parse.urljoin(b["manifest_page"], _newest(found))
        manifest = json.loads(get_text(url))
        parts = parse_manifest(manifest, url, chip)
        version = str(manifest["version"]) if manifest.get("version") else None
        return version, parts
    if "github" in b:
        rel = json.loads(get_text(f"https://api.github.com/repos/{b['github']}/releases/latest"))
        version = rel.get("tag_name")
        assets = [a for a in rel.get("assets", []) if re.fullmatch(b["asset"], a["name"])]
        if not assets:
            raise SourceError(f"The latest {b['github']} release ({version}) has no file matching {b['asset']}.")
        main = {"url": assets[0]["browser_download_url"], "offset": _offset(b.get("offset", "0x0"))}
    elif "page" in b:
        html = get_text(b["page"])
        found = re.findall(b["pattern"], html)
        if not found:
            raise SourceError(f"Couldn't find a build on {b['page']}.")
        link = _newest(found) if b.get("pick") == "highest" else found[0]
        url = b.get("base", "") + link if b.get("base") else urllib.parse.urljoin(b["page"], link)
        version = file_name(url)
        main = {"url": url, "offset": _offset(b.get("offset", "0x0"))}
    elif "url" in b:
        main = {"url": b["url"], "offset": _offset(b.get("offset", "0x0"))}
    else:
        raise SourceError("This catalog entry doesn't say where to download from.")
    if member:
        main["zip_member"] = member
    extra = [{"url": p["url"], "offset": _offset(p["offset"])} for p in b.get("parts", [])]
    return version, sorted(extra + [main], key=lambda p: p["offset"])


def extract_member(zip_path: Path, pattern: str, dest_dir: Path) -> Path:
    """Pull the file matching pattern out of a downloaded zip, then delete the zip."""
    with zipfile.ZipFile(zip_path) as z:
        names = [n for n in z.namelist() if re.search(pattern, n) and not n.endswith("/")]
        if not names:
            raise SourceError(f"{zip_path.name} doesn't contain a file matching {pattern}.")
        name = sorted(names, key=len)[0]
        out = dest_dir / file_name(name)
        with z.open(name) as src, open(out, "wb") as dst:
            while chunk := src.read(1 << 20):
                dst.write(chunk)
    zip_path.unlink(missing_ok=True)
    return out
