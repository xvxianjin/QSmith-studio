"""Safe legacy Word (.doc) detection and conversion to macro-free .docx bytes.

Keeps ``docx_helper`` strictly pure and subprocess-free. Conversion runs in an
isolated temporary directory with macros disabled and never writes outside it.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from qsmith.ingestion.word.docx_source_evidence import find_docx_renderer
from qsmith.runtime.env_settings import env_value
from qsmith.runtime.processing_limits import LIMITS
from qsmith.runtime.processing_timeouts import SOURCE_RENDER_TIMEOUT_SECONDS


OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
ZIP_MAGIC = b"PK\x03\x04"

_TEXT_DOC_MARKERS = (
    b"{\\rtf",
    b"<html",
    b"<!doctype html",
    b"mime-version:",
    b"<?xml",
    b"<?mso-application",
)

_WORD_CONVERT_SCRIPT = r"""param(
  [Parameter(Mandatory=$true)][string]$Source,
  [Parameter(Mandatory=$true)][string]$Target
)
$ErrorActionPreference = 'Stop'
$word = New-Object -ComObject Word.Application
try {
  $word.Visible = $false
  $word.DisplayAlerts = 0
  try { $word.AutomationSecurity = 3 } catch {}
  try { $word.Options.ConfirmConversions = $false } catch {}
  $doc = $word.Documents.Open($Source, $false, $true, $false)
  try {
    $doc.SaveAs2($Target, 16)
  } finally {
    try { $doc.Close($false) } catch {}
  }
} finally {
  try { $word.Quit() } catch {}
}
"""


class DocConversionError(ValueError):
    """Fixed user-facing error raised when legacy .doc conversion fails."""


def is_docx_bytes(data: bytes) -> bool:
    return isinstance(data, (bytes, bytearray)) and len(data) >= 4 and bytes(data[:4]) == ZIP_MAGIC


def is_supported_legacy_doc_bytes(data: bytes) -> bool:
    """Accept real OLE2 .doc, misnamed .docx ZIP, RTF, or HTML/MHTML-as-.doc."""
    if not isinstance(data, (bytes, bytearray)) or len(data) < 4:
        return False
    raw = bytes(data)
    if raw.startswith(ZIP_MAGIC) or raw.startswith(OLE2_MAGIC):
        return True
    head = raw[:512]
    if head.startswith(b"\xef\xbb\xbf"):
        head = head[3:]
    lowered = head.lstrip().lower()
    return any(lowered.startswith(marker) for marker in _TEXT_DOC_MARKERS)


def find_ms_word(configured_path: str | None = None) -> str | None:
    """Locate Microsoft Word executable on Windows without launching it."""
    if os.name != "nt":
        return None
    configured = str(
        configured_path if configured_path is not None
        else (env_value("QSMITH_WORD_PATH", os.environ, "") or "")
    ).strip()
    candidates = [
        configured,
        r"C:\Program Files\Microsoft Office\root\Office16\WINWORD.EXE",
        r"C:\Program Files (x86)\Microsoft Office\root\Office16\WINWORD.EXE",
        r"C:\Program Files\Microsoft Office\Office16\WINWORD.EXE",
        r"C:\Program Files (x86)\Microsoft Office\Office16\WINWORD.EXE",
        r"C:\Program Files\Microsoft Office\Office15\WINWORD.EXE",
        r"C:\Program Files (x86)\Microsoft Office\Office15\WINWORD.EXE",
        shutil.which("WINWORD.EXE") or "",
    ]
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return candidate
    return None


def find_doc_converter() -> tuple[str, str] | None:
    """Return ('word', path) or ('libreoffice', path), preferring Word on Windows."""
    if os.name == "nt":
        word = find_ms_word()
        if word:
            return ("word", word)
    soffice = find_docx_renderer()
    if soffice:
        return ("libreoffice", soffice)
    return None


def _default_max_output_bytes(input_len: int) -> int:
    floor = max(LIMITS.document_upload_bytes, input_len * 2)
    return min(max(floor, 64 * 1024 * 1024), 256 * 1024 * 1024)


def _convert_with_word(source: Path, target: Path, work: Path, timeout_seconds: int) -> None:
    powershell = shutil.which("powershell.exe") or shutil.which("pwsh") or ""
    if not powershell:
        raise DocConversionError("未找到 PowerShell，无法调用 Microsoft Word 转换旧版 .doc 文件。")
    script = work / "convert_doc.ps1"
    script.write_text(_WORD_CONVERT_SCRIPT, encoding="utf-8-sig")
    kwargs: dict = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run(
            [
                powershell,
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(script),
                str(source),
                str(target),
            ],
            cwd=str(work),
            capture_output=True,
            timeout=timeout_seconds,
            **kwargs,
        )
    except subprocess.TimeoutExpired as exc:
        raise DocConversionError("Microsoft Word 转换旧版 .doc 超时，请先另存为 .docx 后重试。") from exc
    if result.returncode != 0 or not target.is_file():
        raise DocConversionError("Microsoft Word 转换旧版 .doc 失败，请确认文件未损坏或未加密，也可先另存为 .docx 后再导入。")


def _convert_with_libreoffice(
    soffice: str, source: Path, out_dir: Path, work: Path, timeout_seconds: int
) -> Path:
    profile = work / "lo_profile"
    profile.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    kwargs: dict = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run(
            [
                soffice,
                f"-env:UserInstallation={profile.resolve().as_uri()}",
                "--headless",
                "--norestore",
                "--nolockcheck",
                "--nodefault",
                "--nofirststartwizard",
                "--convert-to",
                "docx",
                "--outdir",
                str(out_dir),
                str(source),
            ],
            cwd=str(work),
            capture_output=True,
            timeout=timeout_seconds,
            **kwargs,
        )
    except subprocess.TimeoutExpired as exc:
        raise DocConversionError("LibreOffice 转换旧版 .doc 超时，请先另存为 .docx 后重试。") from exc
    target = out_dir / f"{source.stem}.docx"
    if result.returncode != 0 or not target.is_file():
        raise DocConversionError("LibreOffice 转换旧版 .doc 失败，请确认文件未损坏或未加密，也可先另存为 .docx 后再导入。")
    return target


def convert_doc_bytes_to_docx(
    data: bytes,
    *,
    filename: str = "source.doc",
    max_output_bytes: int | None = None,
    timeout_seconds: int = SOURCE_RENDER_TIMEOUT_SECONDS,
) -> bytes:
    """Convert legacy .doc bytes to macro-free .docx bytes in an isolated temp dir."""
    del filename  # Never feed untrusted client filenames into filesystem paths.
    if is_docx_bytes(data):
        return bytes(data)
    if not is_supported_legacy_doc_bytes(data):
        raise DocConversionError("文件内容不是有效的 Word (.doc) 文档！")
    converter = find_doc_converter()
    if converter is None:
        raise DocConversionError(
            "当前环境未找到 Microsoft Word 或 LibreOffice，无法转换旧版 .doc 文件，请先在 Word/WPS 中另存为 .docx 后再导入。"
        )
    kind, tool_path = converter
    output_limit = _default_max_output_bytes(len(data)) if max_output_bytes is None else max_output_bytes
    with tempfile.TemporaryDirectory(prefix="qsmith_doc_convert_") as temp_dir:
        work = Path(temp_dir)
        source = work / "source.doc"
        source.write_bytes(bytes(data))
        if kind == "word":
            target = work / "source.docx"
            _convert_with_word(source, target, work, timeout_seconds)
        else:
            target = _convert_with_libreoffice(tool_path, source, work / "out", work, timeout_seconds)
        if not target.is_file():
            raise DocConversionError("旧版 .doc 转换未生成有效的 .docx 文件。")
        size = target.stat().st_size
        if size <= 0:
            raise DocConversionError("旧版 .doc 转换生成的 .docx 文件为空。")
        if size > output_limit:
            raise DocConversionError("旧版 .doc 转换后的 .docx 文件过大，超过安全上限！")
        converted = target.read_bytes()
    if not is_docx_bytes(converted):
        raise DocConversionError("旧版 .doc 转换结果不是有效的 .docx 压缩包。")
    return converted
