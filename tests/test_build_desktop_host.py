"""Tests for scripts/build_desktop_host.py using synthetic projects/caches.

No network access is performed; downloads and the C# compiler are mocked.
"""
from __future__ import annotations

import copy
import hashlib
import io
import json
import shutil
import struct
import sys
import zipfile
import zlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import build_desktop_host as bh  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


def pattern_rgba(size):
    out = bytearray()
    for y in range(size):
        for x in range(size):
            out.extend((x % 256, y % 256, (x + y) % 256, 255 if (x + y) % 11 else 128))
    return bytes(out)


@pytest.fixture(scope="module")
def png256_bytes():
    return bh._encode_png(pattern_rgba(256), 256)


def fake_pe(machine=0x8664, subsystem=2, size=2048, marker=b""):
    data = bytearray(size)
    data[0:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, 0x40)
    data[0x40:0x44] = b"PE\0\0"
    struct.pack_into("<HHIIIH", data, 0x44, machine, 1, 0, 0, 0, 0xF0)
    optional = 0x40 + 24
    struct.pack_into("<H", data, optional, 0x20B)
    struct.pack_into("<H", data, optional + 68, subsystem)
    if marker:
        data[-len(marker):] = marker
    return bytes(data)


def png_chunk(kind, data):
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    )


def make_png(width, height, *, color_type=6, bit_depth=8, interlace=0, raw=None):
    if raw is None:
        channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color_type]
        rows = bytearray()
        for _y in range(height):
            rows.append(0)
            rows.extend(bytes([(i * 37) % 256 for i in range(width * channels)]))
        raw = bytes(rows)
    ihdr = struct.pack(">IIBBBBB", width, height, bit_depth, color_type, 0, 0, interlace)
    return (
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", ihdr)
        + png_chunk(b"IDAT", zlib.compress(raw))
        + png_chunk(b"IEND", b"")
    )


def make_project(tmp_path, png_bytes, overrides=None):
    project = tmp_path / "project"
    (project / "desktop").mkdir(parents=True)
    (project / "static").mkdir()
    config = copy.deepcopy(bh.load_config())
    config["sources"] = ["QSmithStudio.cs"]
    config["manifest"] = "app.manifest"
    config["icon_source"] = "static/favicon.png"
    config["icon_name"] = "app.ico"
    config["icon_sizes"] = [16, 256]
    config["cache_dir"] = ".cache/desktop"
    config["default_output_dir"] = "dist/host"
    config["dev_output_dir"] = "dist/host-dev"
    for key, value in (overrides or {}).items():
        if "." in key:
            section, field = key.split(".", 1)
            config[section][field] = value
        else:
            config[key] = value
    config_path = project / "desktop" / "build-config.json"
    config_path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    (project / "desktop" / "QSmithStudio.cs").write_text("// synthetic C# source\n", encoding="utf-8")
    (project / "desktop" / "app.manifest").write_text("<assembly/>\n", encoding="utf-8")
    (project / "static" / "favicon.png").write_bytes(png_bytes)
    validated = bh.validate_config(copy.deepcopy(config))
    return project, config_path, validated


def install_build_mocks(monkeypatch, tmp_path, config):
    sdk_root = tmp_path / "fake-sdk"
    for name, spec in config["webview2"]["files"].items():
        member = sdk_root / spec["member"]
        member.parent.mkdir(parents=True, exist_ok=True)
        member.write_bytes(b"SDK-" + name.encode("utf-8"))

    csc_calls = []

    def fake_run_csc(command, cwd):
        csc_calls.append(list(command))
        out_arg = next(arg for arg in command if arg.startswith("/out:"))
        exe_path = Path(out_arg[5:])
        exe_path.parent.mkdir(parents=True, exist_ok=True)
        build_no = len(csc_calls)
        dev = "/define:QSMITH_DEV_BUILD" in command
        exe_path.write_bytes(
            fake_pe(0x8664, 2, 4096, marker=json.dumps({"n": build_no, "dev": dev}).encode())
        )

    def fake_verify_artifact_tree(directory, config, manifest=None, *, allow_extra_top=False,
                                  allow_build_manifest=False):
        directory = Path(directory)
        exe = directory / config["executable_name"]
        runtime = directory / config["runtime_dir"]
        if not exe.is_file():
            raise bh.DesktopBuildError("compiled host executable is missing")
        expected = set(config["webview2"]["files"])
        actual = {}
        if runtime.is_dir():
            for path in sorted(runtime.rglob("*")):
                if path.is_dir():
                    continue
                rel = path.relative_to(runtime).as_posix()
                if rel not in expected:
                    raise bh.DesktopBuildError(f"unexpected file in desktop-runtime: {rel}")
                actual[rel] = {"sha256": bh.sha256_file(path), "size": path.stat().st_size}
        missing = expected - set(actual)
        if missing:
            raise bh.DesktopBuildError(f"desktop-runtime is missing required files: {sorted(missing)}")
        if not runtime.is_dir():
            raise bh.DesktopBuildError(f"runtime directory is missing: {runtime}")
        allowed_top = {config["executable_name"], config["runtime_dir"]}
        if allow_build_manifest:
            allowed_top.add("build-manifest.json")
        if not allow_extra_top:
            extras = [
                p.name for p in directory.iterdir()
                if p.name not in allowed_top
            ]
            if extras:
                raise bh.DesktopBuildError(f"unexpected files in host output directory: {extras}")
        result = {
            "executable": config["executable_name"],
            "runtime_dir": config["runtime_dir"],
            "exe_sha256": bh.sha256_file(exe),
            "exe_size": exe.stat().st_size,
            "exe_check": {"machine": "x64", "subsystem": "windows-gui", "version": {}},
            "runtime_files": actual,
        }
        if manifest is not None:
            for key in ("host_version", "ipc_protocol_version"):
                if manifest.get(key) is not None and manifest[key] != config[key]:
                    raise bh.DesktopBuildError(f"cached host manifest {key} mismatch")
            if manifest.get("exe_sha256") and manifest["exe_sha256"] != result["exe_sha256"]:
                raise bh.DesktopBuildError("cached host executable hash mismatch")
            if manifest.get("runtime_files"):
                for name, entry in result["runtime_files"].items():
                    cached = manifest["runtime_files"].get(name)
                    if not isinstance(cached, dict) or cached.get("sha256") != entry["sha256"]:
                        raise bh.DesktopBuildError(f"cached runtime file hash mismatch: {name}")
        return result

    monkeypatch.setattr(
        bh, "_resolve_compiler",
        lambda cfg: (Path("C:/fake/dotnet/csc.exe"), {"System.dll": "C:/fake/System.dll"}),
    )
    monkeypatch.setattr(bh, "_run_csc", fake_run_csc)
    monkeypatch.setattr(bh, "ensure_sdk", lambda cfg, paths, pin_mode=False: sdk_root)
    monkeypatch.setattr(bh, "_verify_artifact_tree", fake_verify_artifact_tree)
    return sdk_root, csc_calls


def expected_runtime_names(config):
    return sorted(config["webview2"]["files"])


# ---------------------------------------------------------------------------
# Config validation
# ---------------------------------------------------------------------------


def test_repository_config_is_pinned_and_valid():
    config = bh.validate_config(bh.load_config())
    assert config["host_version"] == "1.0.0"
    assert config["ipc_protocol_version"] == 1
    assert config["webview2"]["version"] == "1.0.4402.50"
    assert len(config["webview2"]["sha256"]) == 64
    assert config["webview2"]["sha256"] != "0" * 64
    assert config["sources"] == ["QSmithStudio.cs"]
    assert isinstance(config["sources"], list)
    assert config["compiler"]["executable"] == "csc.exe"
    assert set(config["webview2"]["files"]) == {
        "Microsoft.Web.WebView2.Core.dll",
        "Microsoft.Web.WebView2.WinForms.dll",
        "WebView2Loader.dll",
        "WEBVIEW2-LICENSE.txt",
        "WEBVIEW2-NOTICE.txt",
    }
    assert config["webview2"]["files"]["WebView2Loader.dll"]["kind"] == "native"
    assert config["webview2"]["files"]["WebView2Loader.dll"]["machine"] == "x64"
    assert "256" in [str(size) for size in config["icon_sizes"]] or 256 in config["icon_sizes"]


@pytest.mark.parametrize(
    "mutate, match",
    [
        (lambda c: c.__setitem__("schema_version", 2), "schema_version"),
        (lambda c: c.__setitem__("host_version", "1.0"), "host_version"),
        (lambda c: c.__setitem__("ipc_protocol_version", 2), "ipc_protocol_version"),
        (lambda c: c.__setitem__("ipc_protocol_version", True), "ipc_protocol_version"),
        (lambda c: c.__setitem__("target_framework", "net6.0"), "target_framework"),
        (lambda c: c.__setitem__("language_version", "7"), "language_version"),
        (lambda c: c.__setitem__("platform", "x86"), "platform"),
        (lambda c: c.__setitem__("target", "exe"), "target"),
        (lambda c: c.__setitem__("executable_name", "../evil.exe"), "executable_name"),
        (lambda c: c.__setitem__("executable_name", "host.txt"), "executable_name"),
        (lambda c: c.__setitem__("runtime_dir", "a/b"), "runtime_dir"),
        (lambda c: c.__setitem__("runtime_dir", "runtime.dll"), "runtime_dir"),
        (lambda c: c.__setitem__("icon_name", "icon.png"), "icon_name"),
        (lambda c: c.__setitem__("icon_name", "../icon.ico"), "icon_name"),
        (lambda c: c.__setitem__("icon_source", "../favicon.png"), "icon_source"),
        (lambda c: c.__setitem__("icon_source", "static/../../x.png"), "icon_source"),
        (lambda c: c.__setitem__("manifest", "../app.manifest"), "manifest"),
        (lambda c: c.__setitem__("manifest", "desktop/../app.manifest"), "manifest"),
        (lambda c: c.__setitem__("sources", []), "sources"),
        (lambda c: c.__setitem__("sources", "desktop/QSmithStudio.cs"), "sources"),
        (lambda c: c.__setitem__("sources", ["../QSmithStudio.cs"]), "C# source"),
        (lambda c: c.__setitem__("sources", ["scripts/start.py"]), "C# source"),
        (lambda c: c.__setitem__("sources", [123]), "C# source"),
        (lambda c: c.__setitem__("icon_sizes", [16, 32, 64, 128]), "icon_sizes"),
        (lambda c: c.__setitem__("icon_sizes", [16, 16, 256]), "icon_sizes"),
        (lambda c: c.__setitem__("icon_sizes", [8, 256]), "icon_sizes"),
        (lambda c: c.__setitem__("icon_sizes", [16, 256, True]), "icon_sizes"),
        (lambda c: c.__setitem__("cache_dir", "../cache"), "cache_dir"),
        (lambda c: c.__setitem__("default_output_dir", "C:/abs/out"), "default_output_dir"),
        (lambda c: c.__setitem__("dev_output_dir", "dist/../out"), "dev_output_dir"),
        (lambda c: c["compiler"].__setitem__("framework_dir", ""), "framework_dir"),
        (lambda c: c["compiler"].__setitem__("executable", "..\\csc.exe"), "executable"),
        (lambda c: c["compiler"].__setitem__("references", []), "references"),
        (lambda c: c["compiler"].__setitem__("references", ["../System.dll"]), "reference"),
        (lambda c: c["webview2"].__setitem__("package_id", "Other.Package"), "package_id"),
        (lambda c: c["webview2"].__setitem__("version", "1.0"), "version"),
        (lambda c: c["webview2"].__setitem__("url", "http://example.com/sdk.nupkg"), "url"),
        (lambda c: c["webview2"].__setitem__(
            "url", "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.4402.50/pkg.nupkg?x=1"
        ), "url"),
        (lambda c: c["webview2"].__setitem__("sha256", "0" * 64), "not pinned"),
        (lambda c: c["webview2"].__setitem__("sha256", "A" * 64), "sha256"),
        (lambda c: c["webview2"].__setitem__("sha256", "abc"), "sha256"),
        (lambda c: c["webview2"].__setitem__("max_package_bytes", 10), "max_package_bytes"),
        (lambda c: c["webview2"]["files"].pop("WebView2Loader.dll"), "missing required runtime file"),
        (lambda c: c["webview2"]["files"].__setitem__(
            "../evil.dll", {"member": "lib/net462/Bad.dll", "kind": "assembly", "machine": "anycpu"}
        ), "runtime file name"),
        (lambda c: c["webview2"]["files"].__setitem__(
            "WebView2Loader.dll", {"member": "../native.dll", "kind": "native", "machine": "x64"}
        ), "package member"),
        (lambda c: c["webview2"]["files"].__setitem__(
            "WebView2Loader.dll", {"member": "runtimes/win-x64/native/WebView2Loader.dll",
                                   "kind": "native", "machine": "anycpu"}
        ), "x64"),
        (lambda c: c["webview2"]["files"].__setitem__(
            "WEBVIEW2-LICENSE.txt", {"member": "LICENSE.txt", "kind": "license", "machine": "x64"}
        ), "machine null"),
    ],
)
def test_validate_config_rejects_unsafe_or_inconsistent_values(mutate, match):
    raw = copy.deepcopy(bh.load_config())
    mutate(raw)
    with pytest.raises(bh.DesktopBuildError, match=match):
        bh.validate_config(raw)


def test_validate_config_requires_license_files_and_allows_unpinned_for_pin():
    raw = copy.deepcopy(bh.load_config())
    for key in list(raw["webview2"]["files"]):
        if raw["webview2"]["files"][key]["kind"] == "license":
            del raw["webview2"]["files"][key]
    with pytest.raises(bh.DesktopBuildError, match="license/notice"):
        bh.validate_config(raw)

    raw = copy.deepcopy(bh.load_config())
    raw["webview2"]["sha256"] = "0" * 64
    with pytest.raises(bh.DesktopBuildError, match="not pinned"):
        bh.validate_config(raw)
    pinned = bh.validate_config(raw, allow_unpinned=True)
    assert pinned["webview2"]["sha256"] == "0" * 64


def test_validate_config_normalizes_and_does_not_mutate():
    raw = copy.deepcopy(bh.load_config())
    before = json.dumps(raw, sort_keys=True)
    normalized = bh.validate_config(raw)
    assert json.dumps(raw, sort_keys=True) == before
    normalized["compiler"]["references"].append("Extra.dll")
    normalized["icon_sizes"].append(192)
    normalized["sources"].append("desktop/Other.cs")
    assert "Extra.dll" not in raw["compiler"]["references"]
    assert 192 not in raw["icon_sizes"]
    assert "desktop/Other.cs" not in raw["sources"]
    assert normalized["webview2"]["files"]["WebView2Loader.dll"] == {
        "member": "runtimes/win-x64/native/WebView2Loader.dll",
        "kind": "native",
        "machine": "x64",
    }


def test_load_config_reports_invalid_json_and_missing(tmp_path):
    missing = tmp_path / "missing.json"
    with pytest.raises(bh.DesktopBuildError, match="cannot read build config"):
        bh.load_config(missing)
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(bh.DesktopBuildError, match="not valid JSON"):
        bh.load_config(bad)


# ---------------------------------------------------------------------------
# Icon generation / PNG decoding
# ---------------------------------------------------------------------------


def test_decode_png_roundtrip_and_resize():
    rgba = pattern_rgba(256)
    png = bh._encode_png(rgba, 256)
    width, height, decoded = bh.decode_png_rgba(png)
    assert (width, height) == (256, 256)
    assert decoded == rgba
    small = bh._resize_rgba(rgba, 256, 256, 1)
    assert len(small) == 4


def test_decode_png_variants_and_rejections():
    # RGB (color type 2) adds opaque alpha.
    raw = b"\x00" + bytes([1, 2, 3, 4, 5, 6])
    png = make_png(2, 1, color_type=2, raw=raw)
    assert bh.decode_png_rgba(png) == (2, 1, bytes([1, 2, 3, 255, 4, 5, 6, 255]))

    # Grayscale with alpha (color type 4).
    raw = b"\x00" + bytes([10, 20, 30, 40])
    png = make_png(2, 1, color_type=4, raw=raw)
    assert bh.decode_png_rgba(png) == (2, 1, bytes([10, 10, 10, 20, 30, 30, 30, 40]))

    with pytest.raises(bh.DesktopBuildError, match="not a PNG"):
        bh.decode_png_rgba(b"not a png")
    with pytest.raises(bh.DesktopBuildError, match="interlaced 8-bit"):
        bh.decode_png_rgba(make_png(2, 2, interlace=1))
    truncated = (
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 6, 0, 0, 0))
        + struct.pack(">I", 50)
        + b"IDAT"
        + b"abcde"
    )
    with pytest.raises(bh.DesktopBuildError, match="truncated"):
        bh.decode_png_rgba(truncated)
    with pytest.raises(bh.DesktopBuildError, match="unsupported icon PNG color type"):
        bh.decode_png_rgba(make_png(2, 2, color_type=5, raw=b""))
    with pytest.raises(bh.DesktopBuildError, match="unexpected size"):
        bh.decode_png_rgba(make_png(2, 2, raw=b"\x00"))
    with pytest.raises(bh.DesktopBuildError, match="invalid filter type"):
        bh.decode_png_rgba(make_png(1, 1, raw=b"\x07\x00\x00\x00\x00"))


def test_generate_ico_structure(tmp_path, png256_bytes):
    source = tmp_path / "favicon.png"
    source.write_bytes(png256_bytes)
    target = tmp_path / "app.ico"
    sizes = [16, 24, 32, 48, 64, 128, 256]
    bh.generate_ico(source, target, sizes)
    data = target.read_bytes()
    reserved, kind, count = struct.unpack_from("<HHH", data, 0)
    assert (reserved, kind, count) == (0, 1, 7)
    seen = []
    for index in range(count):
        width_byte, height_byte, colors, _res, planes, bits, length, offset = struct.unpack_from(
            "<BBBBHHII", data, 6 + 16 * index
        )
        assert width_byte == height_byte
        assert colors == 0 and planes == 1 and bits == 32
        assert offset + length <= len(data)
        assert length > 0
        size = 256 if width_byte == 0 else width_byte
        assert size in sizes
        seen.append(size)
        payload = data[offset:offset + length]
        if size >= 256:
            assert payload.startswith(b"\x89PNG\r\n\x1a\n")
            assert bh.decode_png_rgba(payload)[:2] == (256, 256)
        else:
            header_size, w, h, planes2, bitcount = struct.unpack_from("<IiiHH", payload, 0)
            assert header_size == 40
            assert (w, h) == (size, size * 2)
            assert planes2 == 1 and bitcount == 32
            assert len(payload) == 40 + size * size * 4 + ((size + 31) // 32) * 4 * size
    assert seen == sizes


def test_generate_ico_rejects_unsupported_source(tmp_path):
    small = tmp_path / "small.png"
    small.write_bytes(bh._encode_png(pattern_rgba(16), 16))
    with pytest.raises(bh.DesktopBuildError, match="at least 256x256"):
        bh.generate_ico(small, tmp_path / "out.ico", [16, 256])
    with pytest.raises(bh.DesktopBuildError, match="not a PNG"):
        bad = tmp_path / "bad.png"
        bad.write_bytes(b"not a png")
        bh.generate_ico(bad, tmp_path / "out.ico", [16, 256])


# ---------------------------------------------------------------------------
# Version resource C# generation
# ---------------------------------------------------------------------------


def test_generate_version_info_release_and_dev():
    config = bh.validate_config(bh.load_config())
    release = bh.generate_version_info(config, False)
    assert 'AssemblyTitle("QSmith Studio Desktop Host")' in release
    assert 'AssemblyProduct("QSmith Studio")' in release
    assert 'AssemblyFileVersion("1.0.0.0")' in release
    assert 'AssemblyInformationalVersion("1.0.0")' in release
    assert '[assembly: ComVisible(false)]' in release
    assert 'using System.Runtime.InteropServices;' in release
    assert 'public const string HostVersion = "1.0.0";' in release
    assert 'public const string HostVersion4 = "1.0.0.0";' in release
    assert 'public const int IpcProtocolVersion = 1;' in release
    assert 'public static readonly bool DevBuild = false;' in release
    assert 'public const string ExecutableName = "QSmith Studio.exe";' in release
    assert 'public const string RuntimeDirName = "desktop-runtime";' in release
    dev = bh.generate_version_info(config, True)
    assert 'public static readonly bool DevBuild = true;' in dev
    assert 'AssemblyConfiguration("dev")' in dev
    assert 'AssemblyConfiguration("release")' in release
    # No C# 6+ interpolation style generated.
    assert "$" not in release


def test_cs_string_and_version_tuple_helpers():
    assert bh._cs_string('a"b\\c') == '"a\\"b\\\\c"'
    assert bh._cs_string("line\nnext") == '"line\\nnext"'
    assert bh._version_tuple("1.2.3") == (1, 2, 3)
    assert bh._version_tuple("1.0.0.0") == (1, 0, 0, 0)


# ---------------------------------------------------------------------------
# PE helpers + artifact verification
# ---------------------------------------------------------------------------


def test_pe_info_and_requirement_checks(tmp_path):
    x64 = tmp_path / "x64.dll"
    x64.write_bytes(fake_pe(0x8664, 2))
    assert bh._pe_info(x64)["machine"] == 0x8664
    assert bh._verify_pe_requirement(x64, "x64", "x64")["subsystem"] == 2
    assert bh._verify_pe_requirement(x64, "anycpu", "any")["machine"] == 0x8664
    anycpu = tmp_path / "any.dll"
    anycpu.write_bytes(fake_pe(0x14C, 3))
    assert bh._verify_pe_requirement(anycpu, "anycpu", "any")["machine"] == 0x14C
    with pytest.raises(bh.DesktopBuildError, match="x64"):
        bh._verify_pe_requirement(anycpu, "x64", "native")
    with pytest.raises(bh.DesktopBuildError, match="unknown PE requirement"):
        bh._verify_pe_requirement(x64, "arm64", "x")

    not_pe = tmp_path / "nope.dll"
    not_pe.write_bytes(b"not a PE file at all")
    with pytest.raises(bh.DesktopBuildError, match="not a valid PE"):
        bh._pe_info(not_pe)
    bad = tmp_path / "bad.dll"
    data = bytearray(fake_pe())
    data[0x40:0x44] = b"XX\0\0"
    bad.write_bytes(data)
    with pytest.raises(bh.DesktopBuildError, match="invalid PE header"):
        bh._pe_info(bad)
    short = tmp_path / "short.dll"
    data = bytearray(64)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, 0x1000)
    short.write_bytes(bytes(data))
    with pytest.raises(bh.DesktopBuildError, match="invalid PE header"):
        bh._pe_info(short)


def test_verify_exe_version_fields(tmp_path, monkeypatch):
    config = bh.validate_config(bh.load_config())
    exe = tmp_path / config["executable_name"]
    exe.write_bytes(fake_pe(0x8664, 2, 2048))
    version = {
        "FileVersion": "1.0.0.0",
        "ProductVersion": "1.0.0",
        "ProductName": config["product_name"],
        "FileDescription": config["file_description"],
        "CompanyName": config["company_name"],
    }
    monkeypatch.setattr(bh, "_read_version_info", lambda path: dict(version))
    result = bh._verify_exe(exe, config)
    assert result["machine"] == "x64" and result["subsystem"] == "windows-gui"

    wrong = dict(version, ProductName="Other")
    monkeypatch.setattr(bh, "_read_version_info", lambda path: wrong)
    with pytest.raises(bh.DesktopBuildError, match="ProductName"):
        bh._verify_exe(exe, config)
    wrong = dict(version, ProductVersion="2.0.0")
    monkeypatch.setattr(bh, "_read_version_info", lambda path: wrong)
    with pytest.raises(bh.DesktopBuildError, match="ProductVersion"):
        bh._verify_exe(exe, config)
    wrong = dict(version, FileDescription="Other")
    monkeypatch.setattr(bh, "_read_version_info", lambda path: wrong)
    with pytest.raises(bh.DesktopBuildError, match="FileDescription"):
        bh._verify_exe(exe, config)

    exe.write_bytes(fake_pe(0x14C, 2, 2048))
    with pytest.raises(bh.DesktopBuildError, match="not x64"):
        bh._verify_exe(exe, config)
    exe.write_bytes(fake_pe(0x8664, 3, 2048))
    with pytest.raises(bh.DesktopBuildError, match="GUI"):
        bh._verify_exe(exe, config)
    exe.write_bytes(b"MZ")
    with pytest.raises(bh.DesktopBuildError, match="missing or empty"):
        bh._verify_exe(exe, config)


def test_verify_artifact_tree_accepts_and_rejects_layouts(tmp_path, monkeypatch):
    config = bh.validate_config(bh.load_config())
    monkeypatch.setattr(
        bh, "_read_version_info",
        lambda path: {
            "FileVersion": "1.0.0.0",
            "ProductVersion": "1.0.0",
            "ProductName": config["product_name"],
            "FileDescription": config["file_description"],
            "CompanyName": config["company_name"],
        },
    )
    host = tmp_path / "host"
    runtime = host / config["runtime_dir"]
    runtime.mkdir(parents=True)
    (host / config["executable_name"]).write_bytes(fake_pe(0x8664, 2))
    for name, spec in config["webview2"]["files"].items():
        if spec["kind"] == "license":
            payload = b"license " + name.encode()
        elif spec["kind"] == "native":
            payload = fake_pe(0x8664, 3)
        else:
            payload = fake_pe(0x14C, 3)
        (runtime / name).write_bytes(payload)

    verified = bh._verify_artifact_tree(host, config)
    assert verified["executable"] == config["executable_name"]
    assert set(verified["runtime_files"]) == set(expected_runtime_names(config))

    # allow_extra_top is for release staging directories that also hold app files.
    (host / "main.py").write_text("# app\n", encoding="utf-8")
    with pytest.raises(bh.DesktopBuildError, match="unexpected files in host output"):
        bh._verify_artifact_tree(host, config)
    staged = bh._verify_artifact_tree(host, config, allow_extra_top=True)
    assert staged["exe_sha256"] == verified["exe_sha256"]
    (host / "main.py").unlink()

    # The cache artifact directory also holds build-manifest.json, which is
    # accepted only with the explicit flag and never copied to outputs.
    (host / "build-manifest.json").write_text("{}", encoding="utf-8")
    with pytest.raises(bh.DesktopBuildError, match="unexpected files in host output"):
        bh._verify_artifact_tree(host, config)
    cached = bh._verify_artifact_tree(host, config, allow_build_manifest=True)
    assert cached["exe_sha256"] == verified["exe_sha256"]
    (host / "build-manifest.json").unlink()

    # Extra runtime file.
    extra = runtime / "extra.dll"
    extra.write_bytes(b"x")
    with pytest.raises(bh.DesktopBuildError, match="unexpected file in desktop-runtime"):
        bh._verify_artifact_tree(host, config)
    extra.unlink()

    # PDB or C# source must never appear.
    pdb = runtime / "host.pdb"
    pdb.write_bytes(b"x")
    with pytest.raises(bh.DesktopBuildError, match="must not contain source/PDB"):
        bh._verify_artifact_tree(host, config)
    pdb.unlink()

    # Missing required runtime file.
    loader = runtime / "WebView2Loader.dll"
    payload = loader.read_bytes()
    loader.unlink()
    with pytest.raises(bh.DesktopBuildError, match="missing required files"):
        bh._verify_artifact_tree(host, config)
    loader.write_bytes(payload)

    # Wrong architecture in native loader.
    loader.write_bytes(fake_pe(0x14C, 3))
    with pytest.raises(bh.DesktopBuildError, match="must be an x64 PE"):
        bh._verify_artifact_tree(host, config)
    loader.write_bytes(payload)

    # Cached manifest mismatch on version / exe / runtime hash.
    with pytest.raises(bh.DesktopBuildError, match="host_version mismatch"):
        bh._verify_artifact_tree(host, config, manifest={"host_version": "9.9.9"})
    with pytest.raises(bh.DesktopBuildError, match="ipc_protocol_version mismatch"):
        bh._verify_artifact_tree(host, config, manifest={"ipc_protocol_version": 2})
    with pytest.raises(bh.DesktopBuildError, match="executable hash mismatch"):
        bh._verify_artifact_tree(host, config, manifest={"exe_sha256": "0" * 64})
    bad_runtime = {name: {"sha256": "0" * 64} for name in config["webview2"]["files"]}
    with pytest.raises(bh.DesktopBuildError, match="runtime file hash mismatch"):
        bh._verify_artifact_tree(host, config, manifest={"runtime_files": bad_runtime})
    ok_manifest = {
        "host_version": config["host_version"],
        "ipc_protocol_version": config["ipc_protocol_version"],
        "exe_sha256": verified["exe_sha256"],
        "runtime_files": verified["runtime_files"],
    }
    assert bh._verify_artifact_tree(host, config, manifest=ok_manifest)["exe_sha256"] == verified["exe_sha256"]


# ---------------------------------------------------------------------------
# SDK download / package validation
# ---------------------------------------------------------------------------


def minimal_sdk_zip_bytes(config):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
        for name, spec in config["webview2"]["files"].items():
            bundle.writestr(spec["member"], b"payload-" + name.encode())
    return buffer.getvalue()


def test_download_package_validates_zip_and_sha(tmp_path, monkeypatch):
    config = copy.deepcopy(bh.load_config())
    config = bh.validate_config(config)
    config_path = tmp_path / "desktop" / "build-config.json"
    paths = bh.prepare_paths(config, tmp_path, config_path, cache_dir=tmp_path / "cache")
    paths["package"].parent.mkdir(parents=True, exist_ok=True)

    # Cached package with matching hash and required members is returned without download.
    good_zip = minimal_sdk_zip_bytes(config)
    config["webview2"]["sha256"] = hashlib.sha256(good_zip).hexdigest()
    paths["package"].write_bytes(good_zip)

    def forbidden_download(*args, **kwargs):
        raise AssertionError("download should not be called for a valid cached package")

    monkeypatch.setattr(bh, "_download_https", forbidden_download)
    result = bh.download_package(config, paths)
    assert result == paths["package"]
    assert paths["package"].read_bytes() == good_zip
    with zipfile.ZipFile(result) as bundle:
        names = set(bundle.namelist())
    assert {spec["member"] for spec in config["webview2"]["files"].values()} <= names

    # Zip traversal inside an otherwise valid cached package is rejected.
    bad_zip_buffer = io.BytesIO()
    with zipfile.ZipFile(bad_zip_buffer, "w") as bundle:
        bundle.writestr("lib/net462/Microsoft.Web.WebView2.Core.dll", b"x")
        bundle.writestr("lib/net462/Microsoft.Web.WebView2.WinForms.dll", b"x")
        bundle.writestr("runtimes/win-x64/native/WebView2Loader.dll", b"x")
        bundle.writestr("LICENSE.txt", b"x")
        bundle.writestr("NOTICE.txt", b"x")
        bundle.writestr("../evil.py", b"x")
    bad_zip = bad_zip_buffer.getvalue()
    config["webview2"]["sha256"] = hashlib.sha256(bad_zip).hexdigest()
    paths["package"].write_bytes(bad_zip)
    with pytest.raises(bh.DesktopBuildError, match="unsafe path"):
        bh.download_package(config, paths)

    # Missing required member is rejected.
    missing_buffer = io.BytesIO()
    with zipfile.ZipFile(missing_buffer, "w") as bundle:
        bundle.writestr("LICENSE.txt", b"x")
    missing_zip = missing_buffer.getvalue()
    config["webview2"]["sha256"] = hashlib.sha256(missing_zip).hexdigest()
    paths["package"].write_bytes(missing_zip)
    with pytest.raises(bh.DesktopBuildError, match="missing required member"):
        bh.download_package(config, paths)

    # Download with mismatching hash is deleted and rejected.
    paths["package"].unlink()
    config["webview2"]["sha256"] = "1" * 64
    fresh_zip = minimal_sdk_zip_bytes(config)

    def fake_download(url, target, max_bytes, label):
        assert url == config["webview2"]["url"]
        Path(target).write_bytes(fresh_zip)

    monkeypatch.setattr(bh, "_download_https", fake_download)
    with pytest.raises(bh.DesktopBuildError, match="SHA-256 mismatch"):
        bh.download_package(config, paths)
    assert not paths["package"].exists()

    # Download with matching hash succeeds.
    config["webview2"]["sha256"] = hashlib.sha256(fresh_zip).hexdigest()
    result = bh.download_package(config, paths)
    assert result.read_bytes() == fresh_zip


def test_download_https_rejects_unapproved_urls(tmp_path):
    for url in (
        "http://api.nuget.org/v3-flatcontainer/x.nupkg",
        "https://evil.example.com/x.nupkg",
        "https://api.nuget.org.evil.com/x.nupkg",
    ):
        with pytest.raises(bh.DesktopBuildError, match="not an allowed HTTPS host"):
            bh._download_https(url, tmp_path / "x.nupkg", 1024, "test")


def test_ensure_sdk_extracts_validates_and_reuses(tmp_path, png256_bytes):
    project, _config_path, config = make_project(tmp_path, png256_bytes)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
        for name, spec in config["webview2"]["files"].items():
            if spec["kind"] == "license":
                payload = b"license text"
            elif spec["kind"] == "native":
                payload = fake_pe(0x8664, 3)
            else:
                payload = fake_pe(0x14C, 0)
            member = spec["member"]
            bundle.writestr(member, payload)
    package_bytes = buffer.getvalue()
    config["webview2"]["sha256"] = hashlib.sha256(package_bytes).hexdigest()
    paths = bh.prepare_paths(config, project, project / "desktop" / "build-config.json",
                             cache_dir=tmp_path / "sdk-cache")
    paths["package"].parent.mkdir(parents=True, exist_ok=True)
    paths["package"].write_bytes(package_bytes)

    sdk_root = bh.ensure_sdk(config, paths)
    assert sdk_root == paths["sdk"]
    assert paths["sdk_marker"].read_text(encoding="ascii").strip() == config["webview2"]["sha256"]
    for name, spec in config["webview2"]["files"].items():
        member = sdk_root / spec["member"]
        assert member.is_file() and member.stat().st_size > 0
    # Second call reuses the extracted SDK without changing files.
    marker_mtime = paths["sdk_marker"].stat().st_mtime_ns
    assert bh.ensure_sdk(config, paths) == sdk_root
    assert paths["sdk_marker"].stat().st_mtime_ns == marker_mtime

    # Removing a required SDK member forces re-extraction.
    (sdk_root / "lib/net462/Microsoft.Web.WebView2.Core.dll").unlink()
    assert bh.ensure_sdk(config, paths) == sdk_root
    assert (sdk_root / "lib/net462/Microsoft.Web.WebView2.Core.dll").is_file()

    # Wrong architecture in the package is rejected.
    bad_buffer = io.BytesIO()
    with zipfile.ZipFile(bad_buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
        for name, spec in config["webview2"]["files"].items():
            if spec["kind"] == "license":
                payload = b"license text"
            elif spec["kind"] == "native":
                payload = fake_pe(0x14C, 3)  # wrong: x86 loader
            else:
                payload = fake_pe(0x14C, 0)
            bundle.writestr(spec["member"], payload)
    bad_package = bad_buffer.getvalue()
    config["webview2"]["sha256"] = hashlib.sha256(bad_package).hexdigest()
    paths["package"].write_bytes(bad_package)
    with pytest.raises(bh.DesktopBuildError, match="must be an x64 PE"):
        bh.ensure_sdk(config, paths)


# ---------------------------------------------------------------------------
# Build cache + compile flow (compiler / SDK / PE verification mocked)
# ---------------------------------------------------------------------------


def test_build_host_builds_reuses_and_invalidates_cache(tmp_path, monkeypatch, png256_bytes):
    project, config_path, config = make_project(tmp_path, png256_bytes)
    _sdk_root, csc_calls = install_build_mocks(monkeypatch, tmp_path, config)
    cache = tmp_path / "desktop-cache"
    output = tmp_path / "out-release"
    dev_output = tmp_path / "out-dev"

    first = bh.build_host(
        root=project, config_path=config_path, cache_dir=cache, output_dir=output
    )
    assert first["reused"] is False
    assert first["host_version"] == "1.0.0"
    assert first["ipc_protocol_version"] == 1
    assert first["sdk_version"] == config["webview2"]["version"]
    assert first["sdk_sha256"] == config["webview2"]["sha256"]
    assert first["dev"] is False
    assert len(csc_calls) == 1
    command = csc_calls[0]
    assert "/target:winexe" in command and "/platform:x64" in command
    assert "/define:QSMITH_DEV_BUILD" not in command
    assert any(arg.endswith("QSmithStudio.cs") for arg in command)
    assert any(arg.endswith("VersionInfo.g.cs") for arg in command)
    assert any(arg.startswith("/win32icon:") for arg in command)
    assert any(arg.startswith("/win32manifest:") for arg in command)

    assert (output / config["executable_name"]).is_file()
    assert sorted(p.name for p in (output / config["runtime_dir"]).iterdir()) == expected_runtime_names(config)
    assert not (output / "build-manifest.json").exists()
    cache_record = json.loads((cache / "cache-record.json").read_text(encoding="utf-8"))
    assert first["build_key"] in cache_record["builds"]
    stored = cache_record["builds"][first["build_key"]]
    assert stored["host_version"] == config["host_version"]
    assert stored["exe_sha256"] == first["exe_sha256"]
    assert stored["runtime_files"] == first["runtime_files"]
    manifest = json.loads(
        (cache / "artifacts" / first["build_key"] / "build-manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["dev"] is False
    assert manifest["build_key"] == first["build_key"]
    assert manifest["exe_sha256"] == first["exe_sha256"]

    # Second identical build reuses cache and does not invoke the compiler.
    second = bh.build_host(
        root=project, config_path=config_path, cache_dir=cache, output_dir=output
    )
    assert second["reused"] is True
    assert len(csc_calls) == 1
    assert second["exe_sha256"] == first["exe_sha256"]

    # Source edit invalidates the build key and rebuilds.
    (project / "desktop" / "QSmithStudio.cs").write_text("// changed source\n", encoding="utf-8")
    third = bh.build_host(
        root=project, config_path=config_path, cache_dir=cache, output_dir=output
    )
    assert third["reused"] is False
    assert third["build_key"] != first["build_key"]
    assert len(csc_calls) == 2
    assert third["exe_sha256"] != first["exe_sha256"]

    # Dev build uses a distinct key/output and compiles with QSMITH_DEV_BUILD.
    dev_result = bh.build_host(
        root=project, config_path=config_path, cache_dir=cache, output_dir=dev_output, dev=True
    )
    assert dev_result["reused"] is False
    assert dev_result["dev"] is True
    assert dev_result["build_key"] != third["build_key"]
    assert len(csc_calls) == 3
    assert "/define:QSMITH_DEV_BUILD" in csc_calls[-1]
    assert (dev_output / config["executable_name"]).is_file()

    # Forced rebuild recompiles the same key and replaces the output.
    forced = bh.build_host(
        root=project, config_path=config_path, cache_dir=cache, output_dir=output, force=True
    )
    assert forced["reused"] is False
    assert forced["build_key"] == third["build_key"]
    assert len(csc_calls) == 4
    assert forced["exe_sha256"] != third["exe_sha256"]

    # Manifest/icon/config changes each change the build key.
    fingerprints = bh._source_fingerprints(config, project, config_path)
    key = bh.compute_build_key(fingerprints, False)
    assert bh.compute_build_key(fingerprints, True) != key
    modified = dict(fingerprints, manifest_sha256="0" * 64)
    assert bh.compute_build_key(modified, False) != key
    modified = dict(fingerprints, icon_source_sha256="0" * 64)
    assert bh.compute_build_key(modified, False) != key
    modified = dict(fingerprints, config_sha256="0" * 64)
    assert bh.compute_build_key(modified, False) != key
    modified = dict(fingerprints, sdk_version="9.9.9.9")
    assert bh.compute_build_key(modified, False) != key


def test_build_host_cache_repairs_corrupted_artifact(tmp_path, monkeypatch, png256_bytes):
    project, config_path, config = make_project(tmp_path, png256_bytes)
    _sdk_root, csc_calls = install_build_mocks(monkeypatch, tmp_path, config)
    cache = tmp_path / "cache"
    output = tmp_path / "out"
    first = bh.build_host(root=project, config_path=config_path, cache_dir=cache, output_dir=output)
    artifact_exe = cache / "artifacts" / first["build_key"] / config["executable_name"]
    original = artifact_exe.read_bytes()
    artifact_exe.write_bytes(original + b"tampered")
    second = bh.build_host(root=project, config_path=config_path, cache_dir=cache, output_dir=output)
    assert second["reused"] is False
    assert len(csc_calls) == 2
    assert artifact_exe.read_bytes() != original + b"tampered"
    assert (output / config["executable_name"]).read_bytes() == artifact_exe.read_bytes()

    # Corrupting a cached runtime file also triggers a rebuild.
    cached_loader = cache / "artifacts" / second["build_key"] / config["runtime_dir"] / "WebView2Loader.dll"
    cached_loader.write_bytes(b"broken")
    third = bh.build_host(root=project, config_path=config_path, cache_dir=cache, output_dir=output)
    assert third["reused"] is False
    assert len(csc_calls) == 3
    assert cached_loader.read_bytes() != b"broken"

    # Malformed cache-record structures and empty hash fields rebuild instead
    # of raising AttributeError or trusting unverified cache entries.
    record_path = cache / "cache-record.json"
    record_path.write_text('{"schema_version":1,"builds":null}', encoding="utf-8")
    fourth = bh.build_host(root=project, config_path=config_path, cache_dir=cache, output_dir=output)
    assert fourth["reused"] is False
    assert len(csc_calls) == 4
    record = json.loads(record_path.read_text(encoding="utf-8"))
    record["builds"][fourth["build_key"]]["exe_sha256"] = ""
    record_path.write_text(json.dumps(record), encoding="utf-8")
    fifth = bh.build_host(root=project, config_path=config_path, cache_dir=cache, output_dir=output)
    assert fifth["reused"] is False
    assert len(csc_calls) == 5
    record = json.loads(record_path.read_text(encoding="utf-8"))
    record["builds"][fifth["build_key"]]["runtime_files"] = {}
    record_path.write_text(json.dumps(record), encoding="utf-8")
    sixth = bh.build_host(root=project, config_path=config_path, cache_dir=cache, output_dir=output)
    assert sixth["reused"] is False
    assert len(csc_calls) == 6


def test_ensure_host_for_release_copies_only_host_files_and_reuses_cache(
    tmp_path, monkeypatch, png256_bytes
):
    project, config_path, config = make_project(tmp_path, png256_bytes)
    _sdk_root, csc_calls = install_build_mocks(monkeypatch, tmp_path, config)
    cache = tmp_path / "cache"
    staging = tmp_path / "release-staging"
    staging.mkdir()
    # A release staging tree contains other application files and must keep them.
    (staging / "main.py").write_text("# app\n", encoding="utf-8")
    (staging / "qsmith").mkdir()
    (staging / "qsmith" / "app.py").write_text("# pkg\n", encoding="utf-8")
    (staging / "启动QSmith Studio.bat").write_bytes(b"@echo off\r\n")

    result = bh.ensure_host_for_release(
        staging, root=project, config_path=config_path, cache_dir=cache
    )
    assert result["reused"] is False
    assert result["staging_root"] == str(staging.resolve())
    assert len(csc_calls) == 1
    assert "/define:QSMITH_DEV_BUILD" not in csc_calls[0]
    assert (staging / config["executable_name"]).is_file()
    runtime = staging / config["runtime_dir"]
    assert runtime.is_dir()
    assert sorted(p.name for p in runtime.iterdir()) == expected_runtime_names(config)
    assert (runtime / "WEBVIEW2-LICENSE.txt").is_file()
    assert not any(p.suffix.lower() in (".pdb", ".cs") for p in staging.rglob("*") if p.is_file())
    assert not (staging / "build-manifest.json").exists()
    assert (staging / "main.py").read_text(encoding="utf-8") == "# app\n"
    assert (staging / "qsmith" / "app.py").read_text(encoding="utf-8") == "# pkg\n"
    assert (staging / "启动QSmith Studio.bat").read_bytes() == b"@echo off\r\n"

    # Reuses the cached build on a second release call.
    again = bh.ensure_host_for_release(
        staging, root=project, config_path=config_path, cache_dir=cache
    )
    assert again["reused"] is True
    assert len(csc_calls) == 1

    # A corrupted cached artifact is rebuilt rather than copied blindly.
    artifact_dir = cache / "artifacts" / again["build_key"]
    (artifact_dir / config["executable_name"]).write_bytes(b"corrupted")
    repaired = bh.ensure_host_for_release(
        staging, root=project, config_path=config_path, cache_dir=cache
    )
    assert repaired["reused"] is False
    assert len(csc_calls) == 2
    assert (staging / config["executable_name"]).read_bytes() != b"corrupted"
    # App files still intact.
    assert (staging / "main.py").read_text(encoding="utf-8") == "# app\n"

    # Force rebuild always compiles.
    forced = bh.ensure_host_for_release(
        staging, root=project, config_path=config_path, cache_dir=cache, force=True
    )
    assert forced["reused"] is False
    assert len(csc_calls) == 3


def test_ensure_host_for_release_requires_existing_staging_dir(tmp_path, png256_bytes):
    project, config_path, _config = make_project(tmp_path, png256_bytes)
    missing = tmp_path / "not-a-dir"
    with pytest.raises(bh.DesktopBuildError, match="not a directory"):
        bh.ensure_host_for_release(missing, root=project, config_path=config_path)
    file_path = tmp_path / "file"
    file_path.write_text("x", encoding="utf-8")
    with pytest.raises(bh.DesktopBuildError, match="not a directory"):
        bh.ensure_host_for_release(file_path, root=project, config_path=config_path)


def test_clean_host_cache_is_bounded_to_project(tmp_path, png256_bytes):
    project, config_path, config = make_project(tmp_path, png256_bytes)
    cache = project / ".cache" / "desktop"
    cache.mkdir(parents=True)
    (cache / "file.txt").write_text("x", encoding="utf-8")
    output = project / "dist" / "host"
    output.mkdir(parents=True)
    (output / config["executable_name"]).write_bytes(b"exe")
    runtime = output / config["runtime_dir"]
    runtime.mkdir()
    (runtime / "WebView2Loader.dll").write_bytes(b"dll")

    removed = bh.clean_host_cache(
        root=project, config_path=config_path, cache_dir=cache, output_dir=output
    )
    assert str(cache.resolve()) in removed
    assert not cache.exists()
    assert not output.exists()

    # Refuses to delete an output dir containing unexpected files.
    output.mkdir()
    (output / config["executable_name"]).write_bytes(b"exe")
    (output / "keep-me.txt").write_text("x", encoding="utf-8")
    with pytest.raises(bh.DesktopBuildError, match="unexpected files"):
        bh.clean_host_cache(
            root=project, config_path=config_path, cache_dir=cache, output_dir=output
        )
    assert (output / "keep-me.txt").exists()

    # Refuses output outside the project root.
    outside = tmp_path / "outside"
    outside.mkdir()
    with pytest.raises(bh.DesktopBuildError, match="outside project root"):
        bh.clean_host_cache(
            root=project, config_path=config_path, cache_dir=cache, output_dir=outside
        )
    assert outside.exists()


def test_build_host_check_only_reports_missing_cache(tmp_path, monkeypatch, png256_bytes):
    project, config_path, config = make_project(tmp_path, png256_bytes)
    install_build_mocks(monkeypatch, tmp_path, config)
    monkeypatch.setattr(bh, "_compiler_version", lambda csc: "4.8.0-test")
    cache = tmp_path / "check-cache"
    report = bh.build_host(
        root=project, config_path=config_path, cache_dir=cache, output_dir=tmp_path / "nothing",
        check_only=True,
    )
    assert report["host_version"] == config["host_version"]
    assert report["sdk_version"] == config["webview2"]["version"]
    assert report["package_cached"] is False
    assert report["package_hash_ok"] is False
    assert report["cache_artifact_ok"] is False
    assert report["output_ok"] is False
    assert report["ok"] is False
    assert report["compiler_version"] == "4.8.0-test"


def test_validate_config_rejects_bad_webview_files_structure():
    raw = copy.deepcopy(bh.load_config())
    raw["webview2"]["files"] = []
    with pytest.raises(bh.DesktopBuildError, match="files must map"):
        bh.validate_config(raw)

    raw = copy.deepcopy(bh.load_config())
    raw["webview2"]["files"]["WebView2Loader.dll"]["kind"] = "mystery"
    with pytest.raises(bh.DesktopBuildError, match="invalid runtime file kind"):
        bh.validate_config(raw)

    raw = copy.deepcopy(bh.load_config())
    raw["webview2"]["files"]["Microsoft.Web.WebView2.Core.dll"]["machine"] = "arm64"
    with pytest.raises(bh.DesktopBuildError, match="anycpu or x64"):
        bh.validate_config(raw)
