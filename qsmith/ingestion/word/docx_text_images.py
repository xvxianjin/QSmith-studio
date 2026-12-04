"""Turn Word block pictures that only hold text or formulas back into text.

A heading such as 「易错辨析」 is often typeset as a picture. Left as a Markdown
image it carries no text, so the splitter attaches it to a neighbouring
question purely by position. Only pictures that sit alone in their own
paragraph are examined, and only a vision verdict that the picture has no
diagram, axes, arrows, curves, table rules or photo content may replace it.
Anything uncertain keeps the original picture untouched.
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
from collections.abc import Iterable, Mapping

from PIL import Image

from qsmith.ai.ai_http import post_chat_completion
from qsmith.ai.ai_providers import apply_model_thinking_policy, resolve_ocr_provider
from qsmith.ingestion.document_requests import DOCUMENT_AI_TIMEOUT_SECONDS

MAX_TEXT_CHARS = 200
MIN_CONFIDENCE = 0.6
MIN_IMAGE_WIDTH = 40
MAX_IMAGE_WIDTH = 900
MIN_IMAGE_HEIGHT = 16
MAX_IMAGE_HEIGHT = 260
_CONVERTIBLE = {"text", "formula", "text_formula"}
_ALLOWED_TEXT_COMMANDS = {"textbf", "textit", "text", "mathrm", "mathbf", "emph"}

RECOGNITION_PROMPT = (
    "这是一张从 Word 试卷中截出的图片。请判断它是否只是文字或公式排版，而不是示意图。\n"
    "只输出一个 JSON 对象，字段为 kind、markdown、confidence。\n"
    "kind 只能取：text（纯文字）、formula（纯公式）、text_formula（文字与公式混排）、"
    "diagram（坐标轴、箭头、曲线、几何图形、电路或受力图）、table（表格）、photo（照片或截图）。\n"
    "图中出现坐标轴、箭头、曲线、几何图形、填充色块、表格线或照片纹理时，绝不可判为文字类，"
    "此时 markdown 输出空字符串。\n"
    "text 的 markdown 原样转录图中文字，保留引号、括号和标点；"
    "formula 只输出 LaTeX 正文，不带 $ 定界符；"
    "text_formula 输出 Markdown，行内公式用 $...$ 包裹，独立公式用 $$...$$ 包裹。\n"
    "只转录图中真实存在的内容，不得补写、解释、纠正或改写；看不清的字符写成 □。\n"
    "confidence 是判定 kind 的把握，取值 0 到 1。\n"
    '示例：{"kind":"text","markdown":"「易错辨析」","confidence":0.97}'
)


def candidates(diagnostics_or_items: Iterable[Mapping] | Mapping) -> list[dict]:
    """Keep block pictures whose size could belong to a text line or short formula."""
    items = diagnostics_or_items
    if isinstance(items, Mapping):
        items = items.get("_block_image_candidates") or []
    kept = []
    for item in items:
        width, height = item.get("width"), item.get("height")
        if type(width) is not int or type(height) is not int:
            continue
        if not MIN_IMAGE_WIDTH <= width <= MAX_IMAGE_WIDTH:
            continue
        if not MIN_IMAGE_HEIGHT <= height <= MAX_IMAGE_HEIGHT:
            continue
        kept.append(dict(item))
    return kept


def convert_text_images(
    markdown: str,
    block_candidates: Iterable[Mapping],
    diagnostics: dict,
    *,
    provider=None,
    known: Mapping[str, Mapping] | None = None,
    check_cancelled=lambda: None,
) -> tuple[str, dict]:
    """Replace text-only block pictures with their text; keep every other picture."""
    report = {"replacements": {}, "converted": [], "skipped": []}
    items = candidates(block_candidates)
    if not items:
        return markdown, report
    known = dict(known or {})
    provider_error = None
    disabled = False
    for item in items:
        check_cancelled()
        url = item["url"]
        token = f"![]({url})"
        if token not in markdown:
            continue
        verdict = known.get(url)
        if verdict is None:
            if disabled:
                report["skipped"].append({"url": url, "reason": "ocr_unavailable"})
                continue
            if provider is None and provider_error is None:
                try:
                    provider = resolve_ocr_provider(os.getenv("OCR_PREFER_ENGINE", "siliconflow"))
                except Exception as exc:
                    provider_error = type(exc).__name__
            if provider is None:
                report["skipped"].append({"url": url, "reason": "ocr_unavailable"})
                continue
            if (not getattr(provider, "supports_image_input", False)
                    or getattr(provider, "requires_api_key", True)
                    and not getattr(provider, "api_key", "")
                    or not getattr(provider, "chat_completions_url", "")):
                report["skipped"].append({"url": url, "reason": "ocr_unavailable"})
                disabled = True
                continue
            try:
                verdict = recognize(item["path"], provider, check_cancelled=check_cancelled)
            except Exception as exc:
                report["skipped"].append({"url": url, "reason": type(exc).__name__})
                continue
        if not verdict:
            report["skipped"].append({"url": url, "reason": "not_text_only"})
            continue
        replacement = _render(verdict)
        markdown = markdown.replace(token, replacement)
        report["replacements"][url] = {"kind": verdict["kind"],
                                       "markdown": verdict["markdown"]}
        report["converted"].append({"url": url, "kind": verdict["kind"],
                                    "markdown": verdict["markdown"],
                                    "text": replacement})
    if report["converted"]:
        labels = "、".join(entry["markdown"][:40] for entry in report["converted"])
        diagnostics.setdefault("warnings", []).append(
            f"有 {len(report['converted'])} 张只含文字或公式的图片已转换为文本：{labels}")
    elif provider_error:
        diagnostics["text_image_conversion"] = {"status": "skipped", "error": provider_error}
    return markdown, report


def recognize(path: str, provider, *, check_cancelled=lambda: None) -> dict | None:
    """Ask the vision model whether one block picture is text-only, and transcribe it."""
    with Image.open(path) as image:
        if image.width * image.height > 12_000_000:
            return None
        buffer = io.BytesIO()
        image.convert("RGB").save(buffer, format="PNG")
    content = [
        {"type": "text", "text": RECOGNITION_PROMPT},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,"
                                            + base64.b64encode(buffer.getvalue()).decode()}},
    ]
    payload = apply_model_thinking_policy(
        {"model": provider.model_name,
         "messages": [{"role": "user", "content": content}],
         "max_tokens": 512, "stream": False,
         "response_format": {"type": "json_object"}},
        provider=provider, task="ocr",
    )
    check_cancelled()
    response = post_chat_completion(
        provider, payload, timeout=DOCUMENT_AI_TIMEOUT_SECONDS,
        check_status=False, retry_connection=False,
    )
    check_cancelled()
    if response.status_code != 200:
        return None
    try:
        body = response.json()
        choice = body["choices"][0]
        if choice.get("finish_reason") != "stop":
            return None
        raw = choice["message"]["content"]
    except (ValueError, TypeError, KeyError, IndexError):
        return None
    return accept(raw)


def accept(raw: str) -> dict | None:
    """Validate one model answer; anything doubtful keeps the original picture."""
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 4000:
        return None
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        parsed = json.loads(text)
    except ValueError:
        return None
    if not isinstance(parsed, dict):
        return None
    kind, value = parsed.get("kind"), parsed.get("markdown")
    try:
        confidence = float(parsed.get("confidence"))
    except (TypeError, ValueError):
        return None
    if kind not in _CONVERTIBLE or confidence < MIN_CONFIDENCE:
        return None
    if not isinstance(value, str) or not value.strip():
        return None
    value = " ".join(value.split())
    if len(value) > MAX_TEXT_CHARS:
        return None
    if "![](" in value or "\\begin{choices}" in value or "\\end{choices}" in value:
        return None
    if re.search(r"\\(?:item|section|paragraph|documentclass|usepackage)\b", value):
        return None
    if kind == "formula":
        if re.search(r"[\u3400-\u9fff]", value):
            return None
    else:
        if kind == "text" and "$" in value:
            return None
        for command in re.findall(r"\\([A-Za-z]+)", value):
            if command not in _ALLOWED_TEXT_COMMANDS:
                return None
    return {"kind": kind, "markdown": value}


def _render(verdict: Mapping) -> str:
    value = verdict["markdown"].strip()
    if verdict["kind"] == "formula":
        return f"$$\n{value}\n$$"
    return value
