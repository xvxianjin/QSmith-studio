"""Image anchors and per-image presentation, shared by persistence and exports."""

import json
import math
import re

IMAGE_RE = re.compile(r"!\[.*?\]\(([^)]+)\)")
ENV_RE = re.compile(r"\\(begin|end)\{(tabular\*?|tabularx|longtable|tblr|longtblr|talltblr|choices)\}")
PLACEMENT_VALUES = ("above", "below")
# Explicit sizes describe two intentionally different image roles. Keep auto
# sizing contextual: editor previews, detached groups and right-side figures
# have different readability/space constraints. These physical limits must match
# ImageLayoutTools.sizeProfilesCm in api.js (checked by executable regression).
BODY_IMAGE_SIZE_CM = {"small": (5.0, 4.2), "medium": (8.0, 6.0), "large": (10.5, 7.5)}
DETACHED_FIGURE_SIZE_CM = {"small": (5.0, 4.0), "medium": (8.0, 6.0), "large": (11.0, 8.0)}
TABLE_IMAGE_MAX_HEIGHT_CM = 4.0
COMPACT_CHOICE_IMAGE_SIZE_CM = (3.0, 3.0)
CSS_PX_PER_CM = 96.0 / 2.54
# Existing callers and persistence validation continue to use this public name.
SIZE_CM = BODY_IMAGE_SIZE_CM


def image_key(path: str) -> str:
    return re.sub(r"^/?(?:static/)?uploads/", "", str(path or "").strip())


def split_image_anchors(content: str) -> tuple[str, str]:
    """Detach only the final image cluster outside a table/choices environment."""
    source = str(content or "")
    end = len(source)
    for match in reversed(list(IMAGE_RE.finditer(source))):
        if source[match.end():end].strip():
            break
        stack = []
        for env in ENV_RE.finditer(source[:match.start()]):
            if env[1] == "begin":
                stack.append(env[2])
            elif stack and stack[-1] == env[2]:
                stack.pop()
        if stack:
            break
        end = match.start()
    return source[:end].rstrip(), source[end:].strip()


def _image_environment_depth(source: str, position: int) -> int:
    stack = []
    for env in ENV_RE.finditer(source[:position]):
        if env[1] == "begin":
            stack.append(env[2])
        elif stack and stack[-1] == env[2]:
            stack.pop()
    return len(stack)


def _choices_boundary(source: str) -> int | None:
    explicit = re.search(r"\\begin\{choices\}", source)
    if explicit:
        return explicit.start()
    options = list(re.finditer(r"(?m)^[ \t]*(?:[-*][ \t]+)?([A-E])[.、)]\s+\S", source))
    if len(options) >= 2:
        return options[0].start()
    return None


def _inside_plain_option(source: str, position: int) -> bool:
    start = source.rfind("\n", 0, position) + 1
    return bool(re.match(r"^[ \t]*(?:[-*][ \t]+)?[A-E][.、)]\s+\S", source[start:position]))


def apply_image_placements(content: str, layouts: dict | None) -> str:
    """Move explicitly placed stem images above the prompt or before choices."""

    source = str(content or "")
    placed = {
        image_key(key): str(layout["placement"])
        for key, layout in (layouts or {}).items()
        if isinstance(layout, dict) and layout.get("placement") in PLACEMENT_VALUES
    }
    if not placed:
        return source
    matches = list(IMAGE_RE.finditer(source))
    above, below, removed = [], [], []
    for match in matches:
        placement = placed.get(image_key(match.group(1)))
        if (not placement or _image_environment_depth(source, match.start())
                or _inside_plain_option(source, match.start())):
            continue
        (above if placement == "above" else below).append(match.group(0))
        removed.append(match)
    if not removed:
        return source
    rest = source
    for match in reversed(removed):
        rest = rest[:match.start()] + rest[match.end():]
    rest = rest.strip()
    if above:
        rest = "\n\n".join(above) + ("\n\n" + rest if rest else "")
    if below:
        boundary = _choices_boundary(rest)
        block = "\n\n".join(below)
        if boundary is None:
            rest = (rest.rstrip() + "\n\n" + block).strip()
        else:
            rest = (
                rest[:boundary].rstrip()
                + "\n\n"
                + block
                + "\n\n"
                + rest[boundary:].lstrip()
            ).strip()
    return rest


def normalize_image_layouts(value, content: str) -> dict:
    """Keep visible references, enums and bounded physical widths; never CSS/TeX."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("插图独立排版格式无效") from exc
    if not isinstance(value, dict) or len(value) > 200:
        raise ValueError("插图独立排版必须为最多 200 项的对象")
    source = content or ""
    keys = {image_key(m[1]) for m in IMAGE_RE.finditer(source)}
    top_level_keys = {
        image_key(m[1]) for m in IMAGE_RE.finditer(source)
        if not _image_environment_depth(source, m.start())
        and not _inside_plain_option(source, m.start())
    }
    result = {}
    for path, layout in value.items():
        key = image_key(path)
        if not isinstance(layout, dict):
            raise ValueError("插图独立排版格式无效")
        align, size = layout.get("align", "center"), layout.get("size", "auto")
        placement = layout.get("placement", "")
        if placement in ("", "inline"):
            placement = ""
        if placement not in ("", *PLACEMENT_VALUES):
            raise ValueError("无效的插图位置")
        if placement and key not in top_level_keys:
            raise ValueError("选项、表格或排版结构内的图片不能移动到题干上下方")
        if placement:
            align = "center"
        if align not in ("left", "center", "right") or size not in ("auto", *SIZE_CM):
            raise ValueError("无效的插图位置或尺寸")
        width = layout.get("width_cm")
        if width is not None and (type(width) not in (int, float)
                                  or not math.isfinite(width) or not 1 <= width <= 18):
            raise ValueError("插图宽度须为 1–18 厘米")
        if key in keys:
            result[key] = {"align": align, "size": size}
            if placement:
                result[key]["placement"] = placement
            if width is not None:
                result[key]["width_cm"] = round(width, 2)
    return result
