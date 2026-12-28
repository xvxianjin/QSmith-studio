"""Build the native QSmith Studio Windows desktop host (internal tool).

This script is intentionally standard-library only.  It compiles the single
C# WinForms + WebView2 host with the .NET Framework 4.8 ``csc.exe`` compiler
(C# 5), pins the Microsoft.Web.WebView2 SDK NuGet package by exact version and
SHA-256, generates the multi-size application icon and version resources and
writes release runtime files:

    <output>/QSmith Studio.exe
    <output>/desktop-runtime/Microsoft.Web.WebView2.Core.dll
    <output>/desktop-runtime/Microsoft.Web.WebView2.WinForms.dll
    <output>/desktop-runtime/WebView2Loader.dll
    <output>/desktop-runtime/WEBVIEW2-LICENSE.txt
    <output>/desktop-runtime/WEBVIEW2-NOTICE.txt

Source files, PDBs and build scripts never enter the output or release staging
tree.  The only network access is downloading the pinned WebView2 SDK package
from the exact HTTPS URL recorded in ``desktop/build-config.json`` after which
its SHA-256 is verified; downloads are cached under ``.build_cache/desktop``.

Usage::

    python scripts/build_desktop_host.py --check
    python scripts/build_desktop_host.py --dev
    python scripts/build_desktop_host.py [--output DIR] [--force]
    python scripts/build_desktop_host.py --clean

``ensure_host_for_release(staging_root, ...)`` is the integration hook used by
``scripts/build_release.py``: it reuses a verified cached host when the C#
sources, build config, SDK binaries, icon/manifest and IPC protocol are
unchanged, otherwise it builds and caches a fresh host.

``--pin-sdk`` is an explicit maintenance helper for pinning a new SDK version:
it downloads the configured URL, verifies only that it is a valid ZIP with the
expected package layout and prints the SHA-256 to put into build-config.json.
Normal builds always verify the pinned SHA-256 and never run in pin mode.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
import zlib
from pathlib import Path

SCHEMA_VERSION = 1
# Increment when build logic/compiler flags change in a way that should
# invalidate cached host artifacts even though sources did not change.
BUILDER_SCHEMA_VERSION = 1
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[1] / "desktop" / "build-config.json"
ALLOWED_DOWNLOAD_HOSTS = {"api.nuget.org"}
DEFAULT_ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)
MAX_ZIP_MEMBERS = 2000
MAX_EXTRACTED_BYTES = 256 * 1024 * 1024
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:\.\d+)?$")
SAFE_COMPONENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ -]{0,80}$")
SYSTEM_TEXT_ENCODING = "mbcs" if os.name == "nt" else "utf-8"


class DesktopBuildError(RuntimeError):
    """Raised for any configuration, toolchain, download or build failure."""


# ---------------------------------------------------------------------------
# Small file helpers
# ---------------------------------------------------------------------------


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_write_bytes(path: Path, payload: bytes) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            try:
                os.unlink(temporary)
            except OSError:
                pass


def _atomic_write_text(path: Path, text: str) -> None:
    _atomic_write_bytes(path, text.encode("utf-8"))


def _is_safe_relative(relative: str) -> bool:
    if not isinstance(relative, str) or not relative:
        return False
    normalized = relative.replace("\\", "/")
    if normalized.startswith("/") or ":" in normalized:
        return False
    parts = normalized.split("/")
    return all(part not in ("", ".", "..") for part in parts)


def _safe_join(base: Path, relative: str, label: str) -> Path:
    if not _is_safe_relative(relative):
        raise DesktopBuildError(f"{label} must be a safe relative path: {relative!r}")
    base_resolved = Path(base).resolve()
    candidate = (base_resolved / relative).resolve()
    try:
        candidate.relative_to(base_resolved)
    except ValueError as exc:
        raise DesktopBuildError(f"{label} escapes its base directory: {relative!r}") from exc
    return candidate


def _project_root_from(config_path: Path) -> Path:
    # desktop/build-config.json -> project root is two levels above config file
    return Path(config_path).resolve().parent.parent


def _safe_rmtree(target: Path, allowed_base: Path) -> None:
    """Remove *target* only when it resolves inside *allowed_base*."""
    target = Path(target)
    allowed_base = Path(allowed_base).resolve()
    if not target.exists() and not target.is_symlink():
        return
    resolved = target.resolve()
    try:
        resolved.relative_to(allowed_base)
    except ValueError as exc:
        raise DesktopBuildError(f"refusing to remove path outside {allowed_base}: {target}") from exc
    if resolved == allowed_base:
        raise DesktopBuildError(f"refusing to remove base directory: {allowed_base}")
    if target.is_symlink():
        raise DesktopBuildError(f"refusing to remove symlink: {target}")
    shutil.rmtree(resolved)


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def load_config(config_path: Path | None = None) -> dict:
    path = Path(config_path or DEFAULT_CONFIG_PATH)
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise DesktopBuildError(f"cannot read build config {path}: {exc}") from exc
    try:
        config = json.loads(raw)
    except ValueError as exc:
        raise DesktopBuildError(f"build config is not valid JSON: {exc}") from exc
    return config


def validate_config(config: dict, *, allow_unpinned: bool = False) -> dict:
    """Validate build-config.json strictly; return a normalised copy."""
    if not isinstance(config, dict):
        raise DesktopBuildError("build config must be a JSON object")
    if config.get("schema_version") != SCHEMA_VERSION:
        raise DesktopBuildError(f"unsupported build config schema_version: {config.get('schema_version')!r}")
    required_text = ("host_version", "executable_name", "runtime_dir", "icon_source", "icon_name",
                     "manifest", "product_name", "file_description", "company_name", "copyright",
                     "target_framework", "language_version", "platform", "target")
    for key in required_text:
        value = config.get(key)
        if not isinstance(value, str) or not value.strip():
            raise DesktopBuildError(f"build config field {key!r} must be a non-empty string")
    host_version = config["host_version"]
    if not VERSION_RE.fullmatch(host_version):
        raise DesktopBuildError(f"host_version must be like 1.0.0: {host_version!r}")
    if config.get("ipc_protocol_version") != 1 or type(config.get("ipc_protocol_version")) is not int:
        raise DesktopBuildError("ipc_protocol_version must be integer 1")
    if config["target_framework"] != "net48":
        raise DesktopBuildError("target_framework must be net48")
    if config["language_version"] != "5":
        raise DesktopBuildError("language_version must be 5 (C# 5 compiler compatibility)")
    if config["platform"] != "x64":
        raise DesktopBuildError("platform must be x64")
    if config["target"] != "winexe":
        raise DesktopBuildError("target must be winexe")
    executable_name = config["executable_name"]
    if (not executable_name.lower().endswith(".exe") or "/" in executable_name or "\\" in executable_name
            or not SAFE_COMPONENT_RE.fullmatch(executable_name)):
        raise DesktopBuildError(f"invalid executable_name: {executable_name!r}")
    if not SAFE_COMPONENT_RE.fullmatch(config["runtime_dir"]):
        raise DesktopBuildError(f"invalid runtime_dir: {config['runtime_dir']!r}")
    if config["runtime_dir"].lower().endswith((".dll", ".exe")):
        raise DesktopBuildError("runtime_dir must be a directory name")
    if not SAFE_COMPONENT_RE.fullmatch(config["icon_name"]) or not config["icon_name"].endswith(".ico"):
        raise DesktopBuildError(f"invalid icon_name: {config['icon_name']!r}")
    if not _is_safe_relative(config["icon_source"]):
        raise DesktopBuildError(f"invalid icon_source: {config['icon_source']!r}")
    if not _is_safe_relative(config["manifest"]):
        raise DesktopBuildError(f"invalid manifest path: {config['manifest']!r}")
    if not isinstance(config.get("sources"), list) or not config["sources"]:
        raise DesktopBuildError("sources must be a non-empty list")
    for source in config["sources"]:
        if not isinstance(source, str) or not _is_safe_relative(source) or not source.endswith(".cs"):
            raise DesktopBuildError(f"invalid C# source path: {source!r}")

    icon_sizes = config.get("icon_sizes", list(DEFAULT_ICON_SIZES))
    if (not isinstance(icon_sizes, list) or not icon_sizes
            or any(type(size) is not int or not 16 <= size <= 256 for size in icon_sizes)
            or len(set(icon_sizes)) != len(icon_sizes) or 256 not in icon_sizes):
        raise DesktopBuildError("icon_sizes must be unique integers between 16 and 256 including 256")

    cache_dir = config.get("cache_dir", ".build_cache/desktop")
    if not _is_safe_relative(cache_dir):
        raise DesktopBuildError(f"invalid cache_dir: {cache_dir!r}")
    for key in ("default_output_dir", "dev_output_dir"):
        if not _is_safe_relative(config.get(key, f"dist/{key}")):
            raise DesktopBuildError(f"invalid {key}")

    compiler = config.get("compiler")
    if not isinstance(compiler, dict):
        raise DesktopBuildError("compiler section is required")
    framework_dir = compiler.get("framework_dir")
    compiler_exe = compiler.get("executable")
    if not isinstance(framework_dir, str) or not framework_dir.strip():
        raise DesktopBuildError("compiler.framework_dir is required")
    if not isinstance(compiler_exe, str) or not SAFE_COMPONENT_RE.fullmatch(compiler_exe):
        raise DesktopBuildError("compiler.executable is required")
    references = compiler.get("references")
    if not isinstance(references, list) or not references:
        raise DesktopBuildError("compiler.references must be a non-empty list")
    for reference in references:
        if (not isinstance(reference, str) or not reference.endswith(".dll")
                or "/" in reference or "\\" in reference or not SAFE_COMPONENT_RE.fullmatch(reference)):
            raise DesktopBuildError(f"invalid compiler reference: {reference!r}")

    webview = config.get("webview2")
    if not isinstance(webview, dict):
        raise DesktopBuildError("webview2 section is required")
    package_id = webview.get("package_id")
    version = webview.get("version")
    url = webview.get("url")
    if package_id != "Microsoft.Web.WebView2":
        raise DesktopBuildError("webview2.package_id must be Microsoft.Web.WebView2")
    if not isinstance(version, str) or not re.fullmatch(r"\d+\.\d+\.\d+\.\d+", version):
        raise DesktopBuildError(f"webview2.version must be an exact 4-part version: {version!r}")
    expected_url = (f"https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/{version}/"
                    f"microsoft.web.webview2.{version}.nupkg")
    if url != expected_url:
        raise DesktopBuildError("webview2.url must be the exact official NuGet flatcontainer URL for the pinned version")
    parsed = urllib.parse.urlparse(str(url))
    if parsed.scheme != "https" or parsed.hostname not in ALLOWED_DOWNLOAD_HOSTS or parsed.query or parsed.fragment:
        raise DesktopBuildError("webview2.url must be HTTPS on api.nuget.org without query/fragment")
    digest = webview.get("sha256")
    if not isinstance(digest, str) or not SHA256_RE.fullmatch(digest):
        raise DesktopBuildError("webview2.sha256 must be 64 lowercase hex characters")
    if not allow_unpinned and digest == "0" * 64:
        raise DesktopBuildError("webview2.sha256 is not pinned yet; run --pin-sdk and update build-config.json")
    max_bytes = webview.get("max_package_bytes", 134217728)
    if type(max_bytes) is not int or not 1024 * 1024 <= max_bytes <= 512 * 1024 * 1024:
        raise DesktopBuildError("webview2.max_package_bytes must be between 1 MiB and 512 MiB")
    files = webview.get("files")
    if not isinstance(files, dict) or not files:
        raise DesktopBuildError("webview2.files must map runtime file names to package members")
    kinds = {"assembly", "native", "license"}
    normalized_files = {}
    for name, spec in files.items():
        if (not isinstance(name, str) or not SAFE_COMPONENT_RE.fullmatch(name)
                or not _is_safe_relative(name) or "/" in name):
            raise DesktopBuildError(f"invalid runtime file name: {name!r}")
        if not isinstance(spec, dict):
            raise DesktopBuildError(f"invalid runtime file spec for {name!r}")
        member = spec.get("member")
        kind = spec.get("kind")
        machine = spec.get("machine")
        if not isinstance(member, str) or not _is_safe_relative(member):
            raise DesktopBuildError(f"invalid package member for {name!r}: {member!r}")
        if kind not in kinds:
            raise DesktopBuildError(f"invalid runtime file kind for {name!r}: {kind!r}")
        if kind == "assembly":
            if machine not in ("anycpu", "x64"):
                raise DesktopBuildError(f"assembly {name!r} machine must be anycpu or x64")
            if not name.lower().endswith(".dll"):
                raise DesktopBuildError(f"assembly runtime file must end with .dll: {name!r}")
        elif kind == "native":
            if machine != "x64" or not name.lower().endswith(".dll"):
                raise DesktopBuildError(f"native runtime file {name!r} must be an x64 DLL")
        else:
            if machine is not None:
                raise DesktopBuildError(f"license runtime file {name!r} must have machine null")
        normalized_files[name] = {"member": member, "kind": kind, "machine": machine}
    for required_name in ("Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll",
                          "WebView2Loader.dll"):
        if required_name not in normalized_files:
            raise DesktopBuildError(f"webview2.files is missing required runtime file {required_name}")
    if any(spec["kind"] == "license" for spec in normalized_files.values()) is False:
        raise DesktopBuildError("webview2.files must include license/notice text files")

    normalized = json.loads(json.dumps(config))
    normalized["sources"] = list(config["sources"])
    normalized["icon_sizes"] = list(icon_sizes)
    normalized["webview2"] = dict(webview)
    normalized["webview2"]["files"] = normalized_files
    normalized["compiler"] = dict(compiler)
    normalized["compiler"]["references"] = list(references)
    normalized["cache_dir"] = cache_dir
    normalized["default_output_dir"] = config.get("default_output_dir", "dist/desktop-host")
    normalized["dev_output_dir"] = config.get("dev_output_dir", "dist/desktop-host-dev")
    return normalized


def canonical_config(config: dict) -> str:
    return json.dumps(config, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


# ---------------------------------------------------------------------------
# WebView2 SDK download / verification / extraction
# ---------------------------------------------------------------------------


def _sdk_paths(config: dict, root: Path, cache_dir: Path | None = None) -> dict:
    root = Path(root).resolve()
    cache = Path(cache_dir).resolve() if cache_dir else _safe_join(root, config["cache_dir"], "cache_dir")
    version = config["webview2"]["version"]
    package_name = f"microsoft.web.webview2.{version}.nupkg"
    return {
        "root": root,
        "cache": cache,
        "downloads": cache / "downloads",
        "package": cache / "downloads" / package_name,
        "sdk": cache / "sdk" / version,
        "sdk_marker": cache / "sdk" / version / ".verified-sha256",
        "obj": cache / "obj",
        "artifacts": cache / "artifacts",
        "cache_record": cache / "cache-record.json",
    }


def _download_https(url: str, target: Path, max_bytes: int, label: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in ALLOWED_DOWNLOAD_HOSTS:
        raise DesktopBuildError(f"{label} download URL is not an allowed HTTPS host: {url}")
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".download", dir=str(target.parent))
    os.close(descriptor)
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "QSmith-Studio-desktop-host-builder/1"})
        with urllib.request.urlopen(request, timeout=60) as response:
            final = urllib.parse.urlparse(response.geturl())
            if final.scheme != "https" or final.hostname not in ALLOWED_DOWNLOAD_HOSTS:
                raise DesktopBuildError(f"{label} download redirected to an unapproved host: {final.hostname!r}")
            total = 0
            with open(temporary, "wb") as output:
                while True:
                    chunk = response.read(1024 * 256)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise DesktopBuildError(f"{label} download exceeds the {max_bytes} byte limit")
                    output.write(chunk)
        if total == 0:
            raise DesktopBuildError(f"{label} download is empty")
        os.replace(temporary, target)
    except urllib.error.URLError as exc:
        raise DesktopBuildError(f"{label} download failed: {exc}") from exc
    finally:
        if os.path.exists(temporary):
            try:
                os.unlink(temporary)
            except OSError:
                pass


def _validate_nupkg_zip(path: Path, config: dict, *, require_members: bool = True) -> None:
    try:
        with zipfile.ZipFile(path) as bundle:
            members = bundle.infolist()
            if len(members) > MAX_ZIP_MEMBERS:
                raise DesktopBuildError("WebView2 package contains too many members")
            total = 0
            names = set()
            for info in members:
                name = info.filename
                if not _is_safe_relative(name.rstrip("/")) and name.rstrip("/"):
                    raise DesktopBuildError(f"WebView2 package contains an unsafe path: {name!r}")
                if name in names:
                    raise DesktopBuildError(f"WebView2 package contains a duplicate member: {name!r}")
                names.add(name)
                total += info.file_size
                if total > MAX_EXTRACTED_BYTES:
                    raise DesktopBuildError("WebView2 package expands beyond the safety limit")
            if require_members:
                for spec in config["webview2"]["files"].values():
                    if spec["member"] not in names:
                        raise DesktopBuildError(
                            f"WebView2 package is missing required member {spec['member']!r}"
                        )
    except zipfile.BadZipFile as exc:
        raise DesktopBuildError(f"WebView2 package is not a valid ZIP archive: {exc}") from exc


def download_package(config: dict, paths: dict, *, pin_mode: bool = False) -> Path:
    """Return a verified cached NuGet package, downloading when needed."""
    expected = config["webview2"]["sha256"].lower()
    url = config["webview2"]["url"]
    limit = config["webview2"]["max_package_bytes"]
    package = paths["package"]

    if package.is_file():
        actual = sha256_file(package)
        if pin_mode:
            _validate_nupkg_zip(package, config, require_members=False)
            return package
        if hmac.compare_digest(actual, expected):
            _validate_nupkg_zip(package, config)
            return package
        # Cached package is corrupt or has the wrong pinned hash: remove and refetch.
        try:
            package.unlink()
        except OSError as exc:
            raise DesktopBuildError(f"cannot remove invalid cached WebView2 package: {exc}") from exc

    _download_https(url, package, limit, "WebView2 SDK")
    actual = sha256_file(package)
    try:
        _validate_nupkg_zip(package, config, require_members=not pin_mode)
    except DesktopBuildError:
        package.unlink(missing_ok=True)
        raise
    if pin_mode:
        return package
    if not hmac.compare_digest(actual, expected):
        package.unlink(missing_ok=True)
        raise DesktopBuildError(
            f"WebView2 SDK SHA-256 mismatch: expected {expected}, got {actual}; refusing to use the download"
        )
    return package


def _pe_info(path: Path) -> dict:
    payload = Path(path).read_bytes()
    if len(payload) < 64 or payload[:2] != b"MZ":
        raise DesktopBuildError(f"{path.name} is not a valid PE file")
    pe_offset = struct.unpack_from("<I", payload, 0x3C)[0]
    if pe_offset < 64 or pe_offset + 24 > len(payload) or payload[pe_offset:pe_offset + 4] != b"PE\0\0":
        raise DesktopBuildError(f"{path.name} has an invalid PE header")
    machine, _sections, _timestamp, _sym_ptr, _num_syms, optional_size = struct.unpack_from(
        "<HHIIIH", payload, pe_offset + 4
    )
    optional_offset = pe_offset + 24
    if optional_size < 72 or optional_offset + optional_size > len(payload):
        raise DesktopBuildError(f"{path.name} has an invalid optional header")
    magic = struct.unpack_from("<H", payload, optional_offset)[0]
    if magic not in (0x10B, 0x20B):
        raise DesktopBuildError(f"{path.name} has an unknown PE optional header magic")
    subsystem = struct.unpack_from("<H", payload, optional_offset + 68)[0]
    return {"machine": machine, "magic": magic, "subsystem": subsystem}


def _verify_pe_requirement(path: Path, requirement: str, label: str) -> None:
    info = _pe_info(path)
    if requirement == "x64":
        if info["machine"] != 0x8664:
            raise DesktopBuildError(f"{label} must be an x64 PE (machine 0x8664), got 0x{info['machine']:x}")
    elif requirement == "anycpu":
        if info["machine"] not in (0x14C, 0x8664):
            raise DesktopBuildError(f"{label} is not a valid managed assembly PE (machine 0x{info['machine']:x})")
    elif requirement is not None:
        raise DesktopBuildError(f"unknown PE requirement {requirement!r}")
    return info


def ensure_sdk(config: dict, paths: dict, *, pin_mode: bool = False) -> Path:
    """Download/verify/extract the WebView2 SDK; return extracted SDK root."""
    package = download_package(config, paths, pin_mode=pin_mode)
    sdk_root = paths["sdk"]
    expected = sha256_file(package)
    marker = paths["sdk_marker"]
    if sdk_root.is_dir() and marker.is_file():
        try:
            marker_text = marker.read_text(encoding="ascii").strip()
        except OSError:
            marker_text = ""
        if marker_text == expected:
            missing = [spec["member"] for spec in config["webview2"]["files"].values()
                       if not (sdk_root / spec["member"]).is_file()]
            if not missing:
                _validate_sdk_files(config, sdk_root)
                return sdk_root
    # Re-extract atomically from the verified package.
    temporary = paths["sdk"].parent / f".{paths['sdk'].name}.{uuid.uuid4().hex}.tmp"
    if temporary.exists():
        _safe_rmtree(temporary, paths["sdk"].parent)
    try:
        with zipfile.ZipFile(package) as bundle:
            for info in bundle.infolist():
                name = info.filename
                if not name or name.endswith("/"):
                    continue
                destination = _safe_join(temporary, name, "package member")
                destination.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open(info) as source, destination.open("wb") as output:
                    shutil.copyfileobj(source, output, length=1024 * 256)
        (temporary / ".verified-sha256").write_text(expected + "\n", encoding="ascii")
        _validate_sdk_files(config, temporary)
        if sdk_root.exists():
            _safe_rmtree(sdk_root, paths["sdk"].parent)
        os.replace(temporary, sdk_root)
    finally:
        if temporary.exists():
            _safe_rmtree(temporary, paths["sdk"].parent)
    return sdk_root


def _validate_sdk_files(config: dict, sdk_root: Path) -> None:
    for name, spec in config["webview2"]["files"].items():
        member_path = _safe_join(sdk_root, spec["member"], f"WebView2 member {name}")
        if not member_path.is_file() or member_path.stat().st_size == 0:
            raise DesktopBuildError(f"WebView2 SDK member is missing or empty: {spec['member']}")
        if spec["kind"] in ("assembly", "native"):
            _verify_pe_requirement(member_path, spec["machine"], f"WebView2 runtime file {name}")


# ---------------------------------------------------------------------------
# Icon + generated C# resources
# ---------------------------------------------------------------------------


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def decode_png_rgba(payload: bytes) -> tuple[int, int, bytes]:
    """Decode a non-interlaced 8-bit PNG into top-down RGBA bytes."""
    if payload[:8] != b"\x89PNG\r\n\x1a\n":
        raise DesktopBuildError("icon source is not a PNG file")
    offset = 8
    width = height = 0
    bit_depth = color_type = interlace = 0
    palette = b""
    transparency = b""
    idat = bytearray()
    seen_end = False
    while offset + 8 <= len(payload):
        length = struct.unpack_from(">I", payload, offset)[0]
        chunk_type = payload[offset + 4:offset + 8]
        data = payload[offset + 8:offset + 8 + length]
        if len(data) != length:
            raise DesktopBuildError("icon PNG is truncated")
        offset += 12 + length
        if chunk_type == b"IHDR":
            if length != 13:
                raise DesktopBuildError("icon PNG has an invalid IHDR")
            width, height, bit_depth, color_type, _compression, _filter, interlace = struct.unpack(">IIBBBBB", data)
        elif chunk_type == b"PLTE":
            palette = data
        elif chunk_type == b"tRNS":
            transparency = data
        elif chunk_type == b"IDAT":
            idat.extend(data)
        elif chunk_type == b"IEND":
            seen_end = True
            break
    if not seen_end or width <= 0 or height <= 0:
        raise DesktopBuildError("icon PNG is incomplete or has invalid dimensions")
    if interlace != 0 or bit_depth != 8:
        raise DesktopBuildError("icon PNG must be non-interlaced 8-bit")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color_type)
    if channels is None:
        raise DesktopBuildError(f"unsupported icon PNG color type: {color_type}")
    try:
        raw = zlib.decompress(bytes(idat))
    except zlib.error as exc:
        raise DesktopBuildError(f"icon PNG image data is corrupt: {exc}") from exc
    stride = width * channels
    expected = height * (stride + 1)
    if len(raw) != expected:
        raise DesktopBuildError("icon PNG image data has an unexpected size")
    previous = bytearray(stride)
    rgba = bytearray(width * height * 4)
    position = 0
    for y in range(height):
        filter_type = raw[position]
        position += 1
        scanline = bytearray(raw[position:position + stride])
        position += stride
        if filter_type == 0:
            pass
        elif filter_type == 1:
            for i in range(channels, stride):
                scanline[i] = (scanline[i] + scanline[i - channels]) & 0xFF
        elif filter_type == 2:
            for i in range(stride):
                scanline[i] = (scanline[i] + previous[i]) & 0xFF
        elif filter_type == 3:
            for i in range(stride):
                left = scanline[i - channels] if i >= channels else 0
                scanline[i] = (scanline[i] + ((left + previous[i]) >> 1)) & 0xFF
        elif filter_type == 4:
            for i in range(stride):
                left = scanline[i - channels] if i >= channels else 0
                upper = previous[i]
                upper_left = previous[i - channels] if i >= channels else 0
                scanline[i] = (scanline[i] + _paeth(left, upper, upper_left)) & 0xFF
        else:
            raise DesktopBuildError(f"icon PNG uses an invalid filter type: {filter_type}")
        row_start = y * width * 4
        if color_type == 2:
            for x in range(width):
                source = x * 3
                target = row_start + x * 4
                rgba[target] = scanline[source]
                rgba[target + 1] = scanline[source + 1]
                rgba[target + 2] = scanline[source + 2]
                rgba[target + 3] = 255
        elif color_type == 6:
            rgba[row_start:row_start + width * 4] = scanline
        elif color_type == 0:
            for x in range(width):
                value = scanline[x]
                target = row_start + x * 4
                rgba[target] = rgba[target + 1] = rgba[target + 2] = value
                rgba[target + 3] = 255
        elif color_type == 4:
            for x in range(width):
                value = scanline[x * 2]
                target = row_start + x * 4
                rgba[target] = rgba[target + 1] = rgba[target + 2] = value
                rgba[target + 3] = scanline[x * 2 + 1]
        else:  # palette
            for x in range(width):
                index = scanline[x]
                target = row_start + x * 4
                if index * 3 + 3 > len(palette):
                    raise DesktopBuildError("icon PNG palette index is out of range")
                rgba[target] = palette[index * 3]
                rgba[target + 1] = palette[index * 3 + 1]
                rgba[target + 2] = palette[index * 3 + 2]
                rgba[target + 3] = transparency[index] if index < len(transparency) else 255
        previous = scanline
    return width, height, bytes(rgba)


def _resize_rgba(rgba: bytes, width: int, height: int, size: int) -> bytes:
    if width == size and height == size:
        return rgba
    output = bytearray(size * size * 4)
    for target_y in range(size):
        source_y0 = target_y * height / size
        source_y1 = (target_y + 1) * height / size
        y_from = int(source_y0)
        y_to = min(height, int(source_y1 + 0.999999999))
        for target_x in range(size):
            source_x0 = target_x * width / size
            source_x1 = (target_x + 1) * width / size
            x_from = int(source_x0)
            x_to = min(width, int(source_x1 + 0.999999999))
            total_weight = 0.0
            red = green = blue = alpha = 0.0
            for sy in range(y_from, y_to):
                weight_y = min(float(sy + 1), source_y1) - max(float(sy), source_y0)
                if weight_y <= 0:
                    continue
                for sx in range(x_from, x_to):
                    weight_x = min(float(sx + 1), source_x1) - max(float(sx), source_x0)
                    if weight_x <= 0:
                        continue
                    weight = weight_x * weight_y
                    source_index = (sy * width + sx) * 4
                    red += rgba[source_index] * weight
                    green += rgba[source_index + 1] * weight
                    blue += rgba[source_index + 2] * weight
                    alpha += rgba[source_index + 3] * weight
                    total_weight += weight
            target_index = (target_y * size + target_x) * 4
            if total_weight > 0:
                output[target_index] = max(0, min(255, int(red / total_weight + 0.5)))
                output[target_index + 1] = max(0, min(255, int(green / total_weight + 0.5)))
                output[target_index + 2] = max(0, min(255, int(blue / total_weight + 0.5)))
                output[target_index + 3] = max(0, min(255, int(alpha / total_weight + 0.5)))
    return bytes(output)


def _encode_png(rgba: bytes, size: int) -> bytes:
    raw = bytearray()
    for y in range(size):
        raw.append(0)
        raw.extend(rgba[y * size * 4:(y + 1) * size * 4])

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def _encode_ico_bmp(rgba: bytes, size: int) -> bytes:
    pixels = bytearray()
    for y in range(size - 1, -1, -1):
        row_start = y * size * 4
        for x in range(size):
            index = row_start + x * 4
            pixels.extend((rgba[index + 2], rgba[index + 1], rgba[index], rgba[index + 3]))
    mask_stride = ((size + 31) // 32) * 4
    mask = bytearray()
    for y in range(size - 1, -1, -1):
        row = bytearray(mask_stride)
        for x in range(size):
            if rgba[(y * size + x) * 4 + 3] == 0:
                row[x // 8] |= 0x80 >> (x % 8)
        mask.extend(row)
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, len(pixels), 0, 0, 0, 0)
    return header + bytes(pixels) + bytes(mask)


def generate_ico(png_path: Path, ico_path: Path, sizes: list[int]) -> None:
    width, height, rgba = decode_png_rgba(Path(png_path).read_bytes())
    if width != height or width < 256:
        raise DesktopBuildError(f"icon source must be a square PNG of at least 256x256, got {width}x{height}")
    images = []
    for size in sorted(set(int(value) for value in sizes)):
        scaled = _resize_rgba(rgba, width, height, size)
        if size >= 256:
            payload = _encode_png(scaled, size)
        else:
            payload = _encode_ico_bmp(scaled, size)
        images.append((size, payload))
    directory = bytearray(struct.pack("<HHH", 0, 1, len(images)))
    offset = 6 + 16 * len(images)
    entries = bytearray()
    payload_blob = bytearray()
    for size, payload in images:
        dimension = size if size < 256 else 0
        entries.extend(struct.pack("<BBBBHHII", dimension, dimension, 0, 0, 1, 32, len(payload), offset))
        payload_blob.extend(payload)
        offset += len(payload)
    _atomic_write_bytes(Path(ico_path), bytes(directory) + bytes(entries) + bytes(payload_blob))


def _cs_string(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\r", "\\r").replace("\n", "\\n") + '"'


def _version_tuple(value: str) -> tuple[int, ...]:
    parts = [int(part) for part in re.findall(r"\d+", value or "")]
    return tuple(parts)


def generate_version_info(config: dict, dev: bool) -> str:
    version = config["host_version"]
    numeric = _version_tuple(version)
    while len(numeric) < 4:
        numeric = numeric + (0,)
    assembly_version = ".".join(str(part) for part in numeric[:4])
    lines = [
        "// <auto-generated> Generated by scripts/build_desktop_host.py. Do not edit by hand.",
        "using System.Reflection;",
        "using System.Runtime.InteropServices;",
        "",
        "[assembly: AssemblyTitle(" + _cs_string(config["file_description"]) + ")]",
        "[assembly: AssemblyDescription(" + _cs_string(config["file_description"]) + ")]",
        "[assembly: AssemblyCompany(" + _cs_string(config["company_name"]) + ")]",
        "[assembly: AssemblyProduct(" + _cs_string(config["product_name"]) + ")]",
        "[assembly: AssemblyCopyright(" + _cs_string(config["copyright"]) + ")]",
        "[assembly: AssemblyConfiguration(" + _cs_string("dev" if dev else "release") + ")]",
        "[assembly: AssemblyVersion(" + _cs_string(assembly_version) + ")]",
        "[assembly: AssemblyFileVersion(" + _cs_string(assembly_version) + ")]",
        "[assembly: AssemblyInformationalVersion(" + _cs_string(version) + ")]",
        "[assembly: ComVisible(false)]",
        "",
        "namespace QSmithStudio.DesktopHost",
        "{",
        "    internal static class HostBuildInfo",
        "    {",
        "        public const string HostVersion = " + _cs_string(version) + ";",
        "        public const string HostVersion4 = " + _cs_string(assembly_version) + ";",
        "        public const int IpcProtocolVersion = " + str(int(config["ipc_protocol_version"])) + ";",
        "        public static readonly bool DevBuild = " + ("true" if dev else "false") + ";",
        "        public const string ProductName = " + _cs_string(config["product_name"]) + ";",
        "        public const string ExecutableName = " + _cs_string(config["executable_name"]) + ";",
        "        public const string RuntimeDirName = " + _cs_string(config["runtime_dir"]) + ";",
        "    }",
        "}",
        "",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Toolchain + compilation
# ---------------------------------------------------------------------------


def _resolve_compiler(config: dict) -> tuple[Path, Path]:
    framework_dir = Path(config["compiler"]["framework_dir"])
    csc = framework_dir / config["compiler"]["executable"]
    if not csc.is_file():
        raise DesktopBuildError(
            f".NET Framework 4.8 C# compiler was not found at {csc}; "
            "install .NET Framework 4.8 (Windows component) or fix compiler.framework_dir"
        )
    references = {}
    for reference in config["compiler"]["references"]:
        candidate = framework_dir / reference
        if not candidate.is_file():
            raise DesktopBuildError(f"compiler reference assembly is missing: {candidate}")
        references[reference] = candidate
    return csc, references


def _compiler_version(csc: Path) -> str:
    try:
        result = subprocess.run([str(csc), "/?"], capture_output=True, text=True, timeout=30,
                                encoding=SYSTEM_TEXT_ENCODING, errors="replace")
    except (OSError, subprocess.SubprocessError) as exc:
        raise DesktopBuildError(f"cannot execute C# compiler {csc}: {exc}") from exc
    text = (result.stdout or "") + (result.stderr or "")
    match = re.search(r"version\s+([0-9.]+)", text, re.I)
    if match:
        return match.group(1)
    # Localised output may still contain the compiler version line.
    match = re.search(r"4\.8\.\d+", text)
    return match.group(0) if match else "unknown"


def _source_fingerprints(config: dict, root: Path, config_path: Path) -> dict:
    desktop_dir = Path(root) / "desktop"
    source_hashes = {}
    for source in config["sources"]:
        path = _safe_join(desktop_dir, source, "C# source")
        if not path.is_file():
            raise DesktopBuildError(f"C# source file is missing: {path}")
        source_hashes[source] = sha256_file(path)
    manifest_path = _safe_join(desktop_dir, config["manifest"], "manifest")
    if not manifest_path.is_file():
        raise DesktopBuildError(f"application manifest is missing: {manifest_path}")
    icon_path = _safe_join(Path(root), config["icon_source"], "icon source")
    if not icon_path.is_file():
        raise DesktopBuildError(f"icon source is missing: {icon_path}")
    return {
        "config_sha256": sha256_file(Path(config_path)),
        "config_canonical_sha256": sha256_bytes(canonical_config(config).encode("utf-8")),
        "sources": source_hashes,
        "manifest_sha256": sha256_file(manifest_path),
        "icon_source_sha256": sha256_file(icon_path),
        "icon_sizes": list(config["icon_sizes"]),
        "sdk_version": config["webview2"]["version"],
        "sdk_sha256": config["webview2"]["sha256"],
        "webview2_files": config["webview2"]["files"],
        "builder_schema_version": BUILDER_SCHEMA_VERSION,
    }


def compute_build_key(fingerprints: dict, dev: bool) -> str:
    payload = dict(fingerprints)
    payload["dev"] = bool(dev)
    payload["target"] = "winexe-x64-csharp5-net48"
    return sha256_bytes(canonical_config(payload).encode("utf-8"))


def _run_csc(command: list[str], cwd: Path) -> None:
    try:
        result = subprocess.run(command, cwd=str(cwd), capture_output=True, text=True, timeout=180,
                                encoding=SYSTEM_TEXT_ENCODING, errors="replace")
    except (OSError, subprocess.SubprocessError) as exc:
        raise DesktopBuildError(f"failed to run C# compiler: {exc}") from exc
    if result.returncode != 0:
        detail = ((result.stdout or "") + (result.stderr or "")).strip()
        raise DesktopBuildError(f"C# compilation failed (exit {result.returncode}):\n{detail[:4000]}")


def _read_version_info(exe_path: Path) -> dict:
    script = (
        "$vi=[System.Diagnostics.FileVersionInfo]::GetVersionInfo($env:QSMITH_VERIFY_EXE);"
        "[pscustomobject]@{FileVersion=$vi.FileVersion;ProductVersion=$vi.ProductVersion;"
        "ProductName=$vi.ProductName;FileDescription=$vi.FileDescription;CompanyName=$vi.CompanyName}|"
        "ConvertTo-Json -Compress"
    )
    environment = dict(os.environ)
    environment["QSMITH_VERIFY_EXE"] = str(exe_path)
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=30, env=environment,
            encoding="utf-8", errors="replace",
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise DesktopBuildError(f"cannot verify PE version resource: {exc}") from exc
    if result.returncode != 0:
        raise DesktopBuildError(f"PE version verification failed: {result.stderr.strip()[:500]}")
    text = (result.stdout or "").strip()
    try:
        return json.loads(text)
    except ValueError as exc:
        raise DesktopBuildError(f"PE version verification returned invalid output: {text[:200]!r}") from exc


def _verify_exe(exe_path: Path, config: dict) -> dict:
    if not exe_path.is_file() or exe_path.stat().st_size < 1024:
        raise DesktopBuildError(f"compiled host executable is missing or empty: {exe_path}")
    info = _pe_info(exe_path)
    if info["machine"] != 0x8664:
        raise DesktopBuildError(f"host executable is not x64 (machine 0x{info['machine']:x})")
    if info["subsystem"] != 2:
        raise DesktopBuildError(f"host executable is not a Windows GUI (winexe) binary (subsystem {info['subsystem']})")
    version = _read_version_info(exe_path)
    expected = _version_tuple(config["host_version"])
    for field in ("FileVersion", "ProductVersion"):
        actual = str(version.get(field) or "")
        if not actual:
            raise DesktopBuildError(f"host executable has no {field} resource")
        # FileVersion may be normalised to four parts; compare parsed tuples.
        actual_tuple = _version_tuple(actual)
        if actual_tuple[:len(expected)] != expected and not actual.startswith(config["host_version"]):
            raise DesktopBuildError(
                f"host executable {field} {actual!r} does not match configured host_version {config['host_version']!r}"
            )
    if str(version.get("ProductName") or "") != config["product_name"]:
        raise DesktopBuildError(
            f"host executable ProductName {version.get('ProductName')!r} does not match {config['product_name']!r}"
        )
    if str(version.get("FileDescription") or "") != config["file_description"]:
        raise DesktopBuildError(
            f"host executable FileDescription {version.get('FileDescription')!r} does not match"
        )
    return {"machine": "x64", "subsystem": "windows-gui", "version": version}


def _runtime_file_names(config: dict) -> list[str]:
    return sorted(config["webview2"]["files"])


def _verify_artifact_tree(directory: Path, config: dict, manifest: dict | None = None,
                          *, allow_extra_top: bool = False,
                          allow_build_manifest: bool = False) -> dict:
    """Verify an artifact/output directory holds only the expected runtime files."""
    directory = Path(directory)
    exe_path = directory / config["executable_name"]
    runtime_dir = directory / config["runtime_dir"]
    exe_info = _verify_exe(exe_path, config)
    if not runtime_dir.is_dir():
        raise DesktopBuildError(f"runtime directory is missing: {runtime_dir}")
    expected_names = set(_runtime_file_names(config))
    actual_files = {}
    for path in sorted(runtime_dir.rglob("*")):
        if path.is_dir():
            continue
        if path.suffix.lower() == ".pdb" or path.suffix.lower() == ".cs":
            raise DesktopBuildError(f"build artifacts must not contain source/PDB files: {path.name}")
        relative = path.relative_to(runtime_dir).as_posix()
        if relative not in expected_names:
            raise DesktopBuildError(f"unexpected file in desktop-runtime: {relative}")
        if path.stat().st_size == 0:
            raise DesktopBuildError(f"desktop-runtime file is empty: {relative}")
        if relative in expected_names:
            spec = config["webview2"]["files"][relative]
            if spec["kind"] in ("assembly", "native"):
                _verify_pe_requirement(path, spec["machine"], f"runtime file {relative}")
        actual_files[relative] = {
            "sha256": sha256_file(path),
            "size": path.stat().st_size,
        }
    missing = expected_names - set(actual_files)
    if missing:
        raise DesktopBuildError(f"desktop-runtime is missing required files: {sorted(missing)}")
    # Only the exe and the runtime directory may be present in a host output dir.
    allowed_top = {config["executable_name"], config["runtime_dir"]}
    if allow_build_manifest:
        allowed_top.add("build-manifest.json")
    if not allow_extra_top:
        extra = []
        for path in directory.iterdir():
            if path.name not in allowed_top:
                if path.is_dir():
                    for nested in path.rglob("*"):
                        if nested.is_file():
                            extra.append(nested.relative_to(directory).as_posix())
                else:
                    extra.append(path.name)
        if extra:
            raise DesktopBuildError(f"unexpected files in host output directory: {sorted(extra)[:10]}")
    result = {
        "executable": config["executable_name"],
        "runtime_dir": config["runtime_dir"],
        "exe_sha256": sha256_file(exe_path),
        "exe_size": exe_path.stat().st_size,
        "exe_check": exe_info,
        "runtime_files": actual_files,
    }
    if manifest is not None:
        for key in ("host_version", "ipc_protocol_version"):
            if manifest.get(key) is not None and manifest[key] != (
                config["host_version"] if key == "host_version" else config["ipc_protocol_version"]
            ):
                raise DesktopBuildError(f"cached host manifest {key} mismatch")
        if manifest.get("exe_sha256") and manifest["exe_sha256"] != result["exe_sha256"]:
            raise DesktopBuildError("cached host executable hash mismatch")
        if manifest.get("runtime_files"):
            for name, entry in result["runtime_files"].items():
                cached = manifest["runtime_files"].get(name)
                if not isinstance(cached, dict) or cached.get("sha256") != entry["sha256"]:
                    raise DesktopBuildError(f"cached runtime file hash mismatch: {name}")
    return result
def compile_host(config: dict, root: Path, config_path: Path, paths: dict, *,
                 dev: bool = False, sdk_root: Path, obj_dir: Path,
                 output_dir: Path, fingerprints: dict) -> dict:
    csc, framework_refs = _resolve_compiler(config)
    desktop_dir = Path(root) / "desktop"
    source_paths = [_safe_join(desktop_dir, source, "C# source") for source in config["sources"]]
    manifest_path = _safe_join(desktop_dir, config["manifest"], "manifest").resolve()

    obj_dir.mkdir(parents=True, exist_ok=True)
    generated_cs = obj_dir / "VersionInfo.g.cs"
    generated_ico = obj_dir / config["icon_name"]
    _atomic_write_text(generated_cs, generate_version_info(config, dev))
    icon_source = _safe_join(Path(root), config["icon_source"], "icon source")
    generate_ico(icon_source, generated_ico, config["icon_sizes"])

    staging = obj_dir / "out"
    if staging.exists():
        _safe_rmtree(staging, obj_dir)
    staging.mkdir(parents=True, exist_ok=True)
    exe_path = staging / config["executable_name"]
    command = [
        str(csc), "/nologo", "/target:winexe", "/platform:x64", "/optimize+", "/debug-",
        "/codepage:65001", "/utf8output",
        "/win32icon:" + str(generated_ico),
        "/win32manifest:" + str(manifest_path),
        "/out:" + str(exe_path),
    ]
    if dev:
        command.append("/define:QSMITH_DEV_BUILD")
    for name, path in framework_refs.items():
        command.append("/r:" + str(path))
    for spec in config["webview2"]["files"].values():
        if spec["kind"] in ("assembly", "native") and spec["member"].lower().endswith(".dll"):
            if spec["kind"] == "assembly":
                command.append("/r:" + str(_safe_join(sdk_root, spec["member"], "SDK assembly")))
    for source_path in source_paths:
        command.append(str(source_path))
    command.append(str(generated_cs))
    _run_csc(command, Path(root))

    # Build artifact directory in the cache, atomically committed.
    artifact_dir = paths["artifacts"] / compute_build_key(fingerprints, dev)
    artifact_tmp = paths["artifacts"] / f".{artifact_dir.name}.{uuid.uuid4().hex}.tmp"
    if artifact_tmp.exists():
        _safe_rmtree(artifact_tmp, paths["artifacts"])
    artifact_tmp.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copy2(exe_path, artifact_tmp / config["executable_name"])
        runtime_dir = artifact_tmp / config["runtime_dir"]
        runtime_dir.mkdir(parents=True, exist_ok=True)
        for name, spec in config["webview2"]["files"].items():
            source = _safe_join(sdk_root, spec["member"], f"WebView2 member {name}")
            shutil.copy2(source, runtime_dir / name)
        verification = _verify_artifact_tree(artifact_tmp, config)
        manifest = {
            "schema_version": 1,
            "builder_schema_version": BUILDER_SCHEMA_VERSION,
            "host_version": config["host_version"],
            "ipc_protocol_version": config["ipc_protocol_version"],
            "product_name": config["product_name"],
            "executable_name": config["executable_name"],
            "runtime_dir": config["runtime_dir"],
            "sdk_version": config["webview2"]["version"],
            "sdk_sha256": config["webview2"]["sha256"],
            "dev": bool(dev),
            "build_key": artifact_dir.name,
            "fingerprints": fingerprints,
            "exe_sha256": verification["exe_sha256"],
            "exe_size": verification["exe_size"],
            "runtime_files": verification["runtime_files"],
            "version_info": verification["exe_check"]["version"],
        }
        _atomic_write_text(artifact_tmp / "build-manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True))
        if artifact_dir.exists():
            _safe_rmtree(artifact_dir, paths["artifacts"])
        os.replace(artifact_tmp, artifact_dir)
    finally:
        if artifact_tmp.exists():
            _safe_rmtree(artifact_tmp, paths["artifacts"])

    # Copy to requested output directory (not including build-manifest.json).
    _copy_artifact_to(artifact_dir, Path(output_dir), config)
    return manifest


def _copy_artifact_to(artifact_dir: Path, destination: Path, config: dict, *,
                      allow_extra_top: bool = False) -> None:
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    exe_source = artifact_dir / config["executable_name"]
    target_exe = destination / config["executable_name"]
    temporary_exe = destination / f".{config['executable_name']}.{uuid.uuid4().hex}.tmp"
    shutil.copy2(exe_source, temporary_exe)
    os.replace(temporary_exe, target_exe)
    runtime_source = artifact_dir / config["runtime_dir"]
    runtime_target = destination / config["runtime_dir"]
    if runtime_target.exists():
        _safe_rmtree(runtime_target, destination)
    runtime_target.mkdir(parents=True, exist_ok=True)
    for name in _runtime_file_names(config):
        shutil.copy2(runtime_source / name, runtime_target / name)
    _verify_artifact_tree(destination, config, allow_extra_top=allow_extra_top)


def _load_cache_record(paths: dict) -> dict | None:
    record_path = paths["cache_record"]
    if not record_path.is_file():
        return None
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (
        not isinstance(record, dict)
        or record.get("schema_version") != 1
        or not isinstance(record.get("builds"), dict)
    ):
        return None
    return record


def _write_cache_record(paths: dict, record: dict) -> None:
    _atomic_write_text(paths["cache_record"], json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def _cached_record_valid(record: dict | None, build_key: str, paths: dict, config: dict) -> dict | None:
    if not record:
        return None
    entry = record.get("builds", {}).get(build_key)
    if not isinstance(entry, dict):
        return None
    cached_exe_hash = entry.get("exe_sha256")
    if (
        not isinstance(cached_exe_hash, str)
        or len(cached_exe_hash) != 64
        or any(ch not in "0123456789abcdef" for ch in cached_exe_hash.lower())
    ):
        return None
    cached_runtime = entry.get("runtime_files")
    if not isinstance(cached_runtime, dict):
        return None
    expected_runtime_names = set(_runtime_file_names(config))
    if not expected_runtime_names.issubset(cached_runtime):
        return None
    for name in expected_runtime_names:
        item = cached_runtime.get(name)
        if not isinstance(item, dict) or not isinstance(item.get("sha256"), str):
            return None
    artifact_dir = paths["artifacts"] / build_key
    if not artifact_dir.is_dir():
        return None
    try:
        _verify_artifact_tree(
            artifact_dir,
            config,
            manifest={
                "host_version": entry.get("host_version"),
                "ipc_protocol_version": entry.get("ipc_protocol_version"),
                "exe_sha256": entry.get("exe_sha256"),
                "runtime_files": entry.get("runtime_files"),
            },
            allow_build_manifest=True,
        )
    except DesktopBuildError:
        return None
    manifest = entry.get("manifest")
    if not isinstance(manifest, dict):
        manifest = {
            "schema_version": 1,
            "builder_schema_version": BUILDER_SCHEMA_VERSION,
            "host_version": config["host_version"],
            "ipc_protocol_version": config["ipc_protocol_version"],
            "executable_name": config["executable_name"],
            "runtime_dir": config["runtime_dir"],
            "sdk_version": config["webview2"]["version"],
            "sdk_sha256": config["webview2"]["sha256"],
            "dev": bool(entry.get("dev")),
            "build_key": build_key,
            "exe_sha256": entry.get("exe_sha256"),
            "exe_size": entry.get("exe_size"),
            "runtime_files": entry.get("runtime_files"),
        }
    manifest["reused"] = True
    return manifest


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def prepare_paths(config: dict, root: Path, config_path: Path, cache_dir: Path | None) -> dict:
    paths = _sdk_paths(config, root, cache_dir)
    paths["config_path"] = Path(config_path).resolve()
    return paths


def build_host(root: Path | None = None, config_path: Path | None = None, *,
               cache_dir: Path | None = None, output_dir: Path | None = None,
               dev: bool = False, force: bool = False, check_only: bool = False) -> dict:
    """Build the host executable (or verify cache/toolchain with check_only)."""
    if config_path is None:
        if root is not None:
            candidate = Path(root).resolve() / "desktop" / "build-config.json"
            config_path = candidate if candidate.is_file() else DEFAULT_CONFIG_PATH
        else:
            config_path = DEFAULT_CONFIG_PATH
    config_path = Path(config_path).resolve()
    root = Path(root).resolve() if root is not None else _project_root_from(config_path)
    raw_config = load_config(config_path)
    config = validate_config(raw_config)
    paths = prepare_paths(config, root, config_path, cache_dir)
    fingerprints = _source_fingerprints(config, root, config_path)

    if check_only:
        csc, references = _resolve_compiler(config)
        report = {
            "config": str(config_path),
            "root": str(root),
            "host_version": config["host_version"],
            "ipc_protocol_version": config["ipc_protocol_version"],
            "sdk_version": config["webview2"]["version"],
            "sdk_sha256": config["webview2"]["sha256"],
            "compiler": str(csc),
            "compiler_version": _compiler_version(csc),
            "references": sorted(references),
            "package_cached": paths["package"].is_file(),
            "package_hash_ok": False,
            "sdk_extracted": False,
            "cache_artifact_ok": False,
            "output_ok": False,
        }
        if paths["package"].is_file():
            report["package_hash_ok"] = hmac.compare_digest(
                sha256_file(paths["package"]), config["webview2"]["sha256"]
            )
        if report["package_hash_ok"] and paths["sdk"].is_dir():
            try:
                _validate_sdk_files(config, paths["sdk"])
                marker_ok = (paths["sdk_marker"].is_file()
                             and paths["sdk_marker"].read_text(encoding="ascii").strip() == config["webview2"]["sha256"])
                report["sdk_extracted"] = marker_ok
            except DesktopBuildError:
                report["sdk_extracted"] = False
        build_key = compute_build_key(fingerprints, dev)
        record = _load_cache_record(paths)
        cached = _cached_record_valid(record, build_key, paths, config)
        report["cache_artifact_ok"] = cached is not None
        intended_output = Path(output_dir) if output_dir else _safe_join(root, config["dev_output_dir"] if dev else config["default_output_dir"], "output_dir")
        if intended_output.is_dir():
            try:
                _verify_artifact_tree(intended_output, config)
                report["output_ok"] = True
            except DesktopBuildError:
                report["output_ok"] = False
        report["ok"] = bool(report["package_hash_ok"] and report["sdk_extracted"])
        report["output"] = str(intended_output)
        return report

    # Normal/dev build: ensure SDK, then reuse or rebuild artifact.
    sdk_root = ensure_sdk(config, paths)
    build_key = compute_build_key(fingerprints, dev)
    record = _load_cache_record(paths) or {"schema_version": 1, "builds": {}}
    if not isinstance(record.get("builds"), dict):
        record["builds"] = {}
    manifest = None if force else _cached_record_valid(record, build_key, paths, config)
    reused = manifest is not None
    if manifest is None:
        obj_dir = paths["obj"] / build_key
        output_target = Path(output_dir) if output_dir else _safe_join(
            root, config["dev_output_dir"] if dev else config["default_output_dir"], "output_dir"
        )
        manifest = compile_host(
            config, root, config_path, paths, dev=dev, sdk_root=sdk_root,
            obj_dir=obj_dir, output_dir=output_target, fingerprints=fingerprints,
        )
        record["builds"][build_key] = {
            "dev": bool(dev),
            "host_version": config["host_version"],
            "ipc_protocol_version": config["ipc_protocol_version"],
            "sdk_version": config["webview2"]["version"],
            "sdk_sha256": config["webview2"]["sha256"],
            "exe_sha256": manifest["exe_sha256"],
            "exe_size": manifest["exe_size"],
            "runtime_files": manifest["runtime_files"],
            "manifest": manifest,
        }
        _write_cache_record(paths, record)
        manifest["reused"] = False
    else:
        output_target = Path(output_dir) if output_dir else _safe_join(
            root, config["dev_output_dir"] if dev else config["default_output_dir"], "output_dir"
        )
        _copy_artifact_to(paths["artifacts"] / build_key, output_target, config)
    manifest = dict(manifest)
    manifest["reused"] = reused
    manifest["output_dir"] = str(Path(output_dir) if output_dir else _safe_join(
        root, config["dev_output_dir"] if dev else config["default_output_dir"], "output_dir"
    ))
    manifest["cache_dir"] = str(paths["cache"])
    return manifest


def ensure_host_for_release(staging_root, *, force: bool = False, root=None,
                            config_path=None, cache_dir=None) -> dict:
    """Copy a verified host into a release staging tree, rebuilding if needed.

    The cached host is reused only when the C# sources, build-config, SDK
    binaries, icon/manifest and IPC protocol version are unchanged.  A missing
    or corrupted cache is rebuilt when the toolchain/SDK are available;
    otherwise a clear DesktopBuildError is raised.
    """
    staging_root = Path(staging_root).resolve()
    if not staging_root.is_dir():
        raise DesktopBuildError(f"release staging root is not a directory: {staging_root}")
    if staging_root == Path(staging_root.anchor) or staging_root == Path.home().resolve():
        raise DesktopBuildError("refusing to write host output into an unsafe staging root")
    config_path = Path(config_path).resolve() if config_path else (
        Path(root).resolve() / "desktop" / "build-config.json" if root is not None else DEFAULT_CONFIG_PATH
    )
    if not config_path.is_file():
        raise DesktopBuildError(f"build config not found: {config_path}")
    root = Path(root).resolve() if root is not None else _project_root_from(config_path)
    raw_config = load_config(config_path)
    config = validate_config(raw_config)
    paths = prepare_paths(config, root, config_path, cache_dir)
    fingerprints = _source_fingerprints(config, root, config_path)
    build_key = compute_build_key(fingerprints, False)
    record = _load_cache_record(paths)
    manifest = None if force else _cached_record_valid(record, build_key, paths, config)
    reused = manifest is not None
    if manifest is None:
        # Check whether a rebuild is possible before touching the staging tree.
        sdk_root = ensure_sdk(config, paths)
        obj_dir = paths["obj"] / build_key
        # Build the artifact in cache (output dir is the artifact dir target);
        # build_host copies to the default output, so compile into cache directly.
        manifest = _compile_and_cache_only(config, root, config_path, paths, sdk_root, obj_dir,
                                           build_key, fingerprints, dev=False)
        record = _load_cache_record(paths) or {"schema_version": 1, "builds": {}}
        if not isinstance(record.get("builds"), dict):
            record["builds"] = {}
        record["builds"][build_key] = {
            "dev": False,
            "host_version": config["host_version"],
            "ipc_protocol_version": config["ipc_protocol_version"],
            "sdk_version": config["webview2"]["version"],
            "sdk_sha256": config["webview2"]["sha256"],
            "exe_sha256": manifest["exe_sha256"],
            "exe_size": manifest["exe_size"],
            "runtime_files": manifest["runtime_files"],
            "manifest": manifest,
        }
        _write_cache_record(paths, record)
    artifact_dir = paths["artifacts"] / build_key
    _copy_artifact_to(artifact_dir, staging_root, config, allow_extra_top=True)
    result = dict(manifest)
    result["reused"] = reused
    result["staging_root"] = str(staging_root)
    result["artifact_dir"] = str(artifact_dir)
    return result


def _compile_and_cache_only(config: dict, root: Path, config_path: Path, paths: dict,
                            sdk_root: Path, obj_dir: Path, build_key: str,
                            fingerprints: dict, *, dev: bool) -> dict:
    # Build into a temporary output, then move/copy the verified artifact into
    # the cache artifact directory without touching dist/.
    scratch_output = paths["obj"] / build_key / "artifact-output"
    if scratch_output.exists():
        _safe_rmtree(scratch_output, paths["obj"])
    manifest = compile_host(config, root, config_path, paths, dev=dev, sdk_root=sdk_root,
                            obj_dir=obj_dir, output_dir=scratch_output, fingerprints=fingerprints)
    if scratch_output.exists():
        _safe_rmtree(scratch_output, paths["obj"])
    return manifest


def pin_sdk(root: Path | None = None, config_path: Path | None = None, cache_dir: Path | None = None) -> dict:
    """Maintenance helper: download configured package and print its SHA-256."""
    if config_path is None:
        config_path = DEFAULT_CONFIG_PATH if root is None else Path(root).resolve() / "desktop" / "build-config.json"
    config_path = Path(config_path).resolve()
    root = Path(root).resolve() if root is not None else _project_root_from(config_path)
    raw = load_config(config_path)
    config = validate_config(raw, allow_unpinned=True)
    paths = prepare_paths(config, root, config_path, cache_dir)
    package = download_package(config, paths, pin_mode=True)
    actual = sha256_file(package)
    with zipfile.ZipFile(package) as bundle:
        members = sorted(name for name in bundle.namelist() if not name.endswith("/"))
    return {
        "package": str(package),
        "actual_sha256": actual,
        "configured_sha256": config["webview2"]["sha256"],
        "members": members,
    }


def clean_host_cache(root: Path | None = None, config_path: Path | None = None,
                     cache_dir: Path | None = None, *, output_dir: Path | None = None) -> list[str]:
    config_path = Path(config_path).resolve() if config_path else DEFAULT_CONFIG_PATH
    root = Path(root).resolve() if root is not None else _project_root_from(config_path)
    config = validate_config(load_config(config_path))
    paths = prepare_paths(config, root, config_path, cache_dir)
    removed = []
    for target in (paths["cache"],):
        if target.exists():
            _safe_rmtree(target, root)
            removed.append(str(target))
    if output_dir is not None:
        removed.extend(_clean_output_dir(Path(output_dir), root, config))
    else:
        for key in ("default_output_dir", "dev_output_dir"):
            target = _safe_join(root, config[key], key)
            if target.exists():
                _safe_rmtree(target, root)
                removed.append(str(target))
    return removed


def _clean_output_dir(output_dir: Path, root: Path, config: dict) -> list[str]:
    resolved = Path(output_dir).resolve()
    # Allow cleaning directories under project root only, never arbitrary paths.
    try:
        resolved.relative_to(Path(root).resolve())
    except ValueError as exc:
        raise DesktopBuildError(f"refusing to clean output outside project root: {resolved}") from exc
    if resolved.exists():
        names = {config["executable_name"], config["runtime_dir"]}
        unexpected = [path.name for path in resolved.iterdir() if path.name not in names]
        if unexpected:
            raise DesktopBuildError(f"refusing to clean output directory with unexpected files: {unexpected[:5]}")
        _safe_rmtree(resolved, root)
        return [str(resolved)]
    return []


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Build or verify the QSmith Studio native Windows desktop host.",
    )
    parser.add_argument("--root", type=Path, default=None, help="project root (default: repository root)")
    parser.add_argument("--config", type=Path, default=None, help="path to desktop/build-config.json")
    parser.add_argument("--cache-dir", type=Path, default=None, help="build cache directory")
    parser.add_argument("--output", type=Path, default=None, help="output directory for exe + desktop-runtime")
    parser.add_argument("--dev", action="store_true", help="build the development host (--dev-url/--devtools enabled)")
    parser.add_argument("--force", action="store_true", help="ignore cached artifact and rebuild")
    parser.add_argument("--check", action="store_true", help="validate config, toolchain, SDK cache and cached/output artifacts")
    parser.add_argument("--clean", action="store_true", help="remove desktop build cache and output directories")
    parser.add_argument("--pin-sdk", action="store_true", help="maintenance: download configured SDK and print SHA-256")
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON summary")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.pin_sdk:
            result = pin_sdk(args.root, args.config, args.cache_dir)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.clean:
            removed = clean_host_cache(args.root, args.config, args.cache_dir, output_dir=args.output)
            if args.json:
                print(json.dumps({"removed": removed}, ensure_ascii=False))
            else:
                print("Removed: " + ", ".join(removed) if removed else "Nothing to clean.")
            return 0
        result = build_host(
            args.root, args.config, cache_dir=args.cache_dir, output_dir=args.output,
            dev=args.dev, force=args.force, check_only=args.check,
        )
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
        elif args.check:
            print("Desktop host check:")
            for key in ("ok", "host_version", "ipc_protocol_version", "sdk_version", "sdk_sha256",
                        "compiler", "compiler_version", "package_cached", "package_hash_ok",
                        "sdk_extracted", "cache_artifact_ok", "output_ok", "output"):
                print(f"  {key}: {result.get(key)}")
            if not result.get("ok"):
                print("  NOTE: WebView2 SDK cache is missing or invalid; run a build to download/verify it.")
        else:
            state = "reused cached" if result.get("reused") else "built"
            print(f"Desktop host {state}: {result['output_dir']} (host {result['host_version']}, "
                  f"IPC v{result['ipc_protocol_version']}, SDK {result['sdk_version']})")
        if args.check:
            return 0 if result.get("ok") else 1
        return 0
    except DesktopBuildError as exc:
        print(f"Desktop host build error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
