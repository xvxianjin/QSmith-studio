"""题组（共用材料）的确定性识别与逐题补齐。

PDF 试卷里常见「Questions 24-25」这类范围小标题：小标题和它下面的共用文字、
共用插图只出现一次，后面才是 24、25 两道各自的小题。按题号切分时这段原文落在
23 题之后、24 题之前，于是它被并进上一题，24/25 拿到的是空材料。本模块只做两件事：

1. 用文本规则找出范围小标题、它的共用材料和紧随其后的首个子题；
2. 把这段共用材料补到组内每一道还缺它的题目前面。

不猜内容、不改原文：补进去的字符串逐字取自试卷原文，共用材料里的公式先还原成
可见 LaTeX 再复制，避免同一公式编号被两道题重复使用。
"""
from __future__ import annotations

import re

__all__ = ["detect_question_groups", "expand_shared_pdf_groups"]

# 「Questions 24-25」「Questions 24 and 25」「第 24～25 题」这类范围小标题。
_RANGE_HEADING = re.compile(
    r"^[ \t]{0,3}(?:#{1,6}[ \t]*)?(?:\*\*|__)?[ \t]*"
    r"(?:questions?|items?|problems?)[ \t]*[：:]?[ \t]*[（(]?[ \t]*"
    r"(\d{1,3})[ \t]*(?:[-–—~～][ \t]*|(?:and|&|through|to)[ \t]+)"
    r"(\d{1,3})[ \t]*[)）]?"
    r"|^[ \t]{0,3}(?:#{1,6}[ \t]*)?(?:\*\*|__)?[ \t]*(?:第[ \t]*)?"
    r"(\d{1,3})[ \t]*(?:[-–—~～][ \t]*|至[ \t]*)(\d{1,3})[ \t]*题",
    re.IGNORECASE | re.MULTILINE,
)
# 行首题号：「24.」「24．」「24)」「(24)」。小数点后的数字不算题号。
_CHILD_HEADING = re.compile(
    r"^[ \t]{0,3}(?:#{1,6}[ \t]*)?(?:\*\*|__)?[ \t]*[（(]?[ \t]*(\d{1,3})[ \t]*"
    r"(?:[.．、](?!\d)|[)）])",
    re.MULTILINE,
)
_CONTENT_HEADING = re.compile(
    r"^[ \t]*(?:#{1,6}[ \t]*)?(?:\*\*|__)?[ \t]*[（(]?[ \t]*(\d{1,3})[ \t]*"
    r"(?:[.．、](?!\d)|[)）])"
)
_LOCK_ID = re.compile(r"""<mathbank-math\s+id\s*=\s*(["'])(MBM_[A-Za-z0-9_-]+)\1\s*>""")
_LOCK_BLOCK = re.compile(r"<mathbank-math\b[^>]*>.*?</mathbank-math\s*>", re.DOTALL)
_URL = re.compile(r"!\[[^\]]*\]\(\s*<?([^)\s>]+)")
_SLOT = re.compile(r"\[(?:插图|图片|figure)[^\]]*待补[^\]]*\]|\[\[FIGURE[^\]]*\]\]", re.IGNORECASE)
_CHOICE_CUT = re.compile(r"\\begin\{choices\}|(?m:^[ \t]*[A-E][.．、)])")

_MAX_GROUP_SIZE = 10
_MAX_STIMULUS_SCAN = 4000
_KEY_LENGTH = 40
_HEADING_TAIL = 80


def _plain(value: str) -> str:
    """只留文字和数字，用来做与排版无关的包含判断。"""
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", str(value or "").lower())


def _content_probe(value: str) -> str:
    """Use the distinctive stem text of a parsed card for source fallback."""
    text = str(value or "")
    heading = _CHILD_HEADING.search(text)
    if heading:
        text = text[heading.end():]
    text = _CHOICE_CUT.split(text, maxsplit=1)[0]
    return _plain(text)[:160]


def _as_int(value) -> int | None:
    match = re.fullmatch(r"[ \t]*(\d{1,3})[ \t]*", str(value if value is not None else ""))
    return int(match.group(1)) if match else None


def _child_sources(text: str, first_child, numbers: list[int]) -> list[dict]:
    """Return each child question's source segment for mapping fallback."""
    following = _RANGE_HEADING.search(text, first_child.end())
    limit = following.start() if following else len(text)
    found = []
    seen = set()
    for candidate in _CHILD_HEADING.finditer(text, first_child.start(), limit):
        number = _as_int(candidate.group(1))
        if number not in numbers or number in seen:
            continue
        seen.add(number)
        found.append({"number": number, "start": candidate.start()})
    for index, child in enumerate(found):
        child["end"] = found[index + 1]["start"] if index + 1 < len(found) else limit
    return found


def _covered(probe: str, content: str, *, width: int = 12, ratio: float = 0.6) -> bool:
    """材料是否已经在这道题的正文里（允许漏掉个别词和标题前缀）。"""
    if not probe or not content:
        return False
    if len(probe) <= width:
        return probe in content
    shingles = [probe[index:index + width] for index in range(len(probe) - width + 1)]
    hits = sum(1 for shingle in shingles if shingle in content)
    return hits / len(shingles) >= ratio


def detect_question_groups(source: str) -> list[dict]:
    """找出试卷里的范围小标题及其共用材料。找不到就返回空列表。"""
    text = str(source or "")
    groups: list[dict] = []
    covered: list[tuple[int, int]] = []
    for match in _RANGE_HEADING.finditer(text):
        first = _as_int(match.group(1) or match.group(3))
        last = _as_int(match.group(2) or match.group(4))
        if first is None or last is None or not 1 <= first < last:
            continue
        if last - first + 1 > _MAX_GROUP_SIZE:
            continue
        if any(start < match.end() and match.start() < end for start, end in covered):
            continue
        # 共用材料到本组第一道小题的题号行为止；规则找不到就不猜。
        child = next((candidate for candidate in _CHILD_HEADING.finditer(
            text, match.end(), min(len(text), match.end() + _MAX_STIMULUS_SCAN))
            if _as_int(candidate.group(1)) == first), None)
        if child is None:
            continue
        body_start = match.end()
        line_end = text.find("\n", body_start)
        line_end = len(text) if line_end < 0 else line_end
        sentence = re.match(r"^[^\n]*?[.。!?！？](?=\s|$)", text[body_start:line_end])
        if sentence and len(sentence.group(0)) <= _HEADING_TAIL:
            # 「Questions 24-25 refer to the figure below.」整句都是小标题，
            # 同一行里紧随其后的内容才属于共用材料。
            heading = text[match.start():body_start + sentence.end()].strip()
            body_start += sentence.end()
        else:
            heading = text[match.start():line_end].strip()
            body_start = line_end
        if child.start() <= body_start:
            continue
        stimulus = text[body_start:child.start()]
        if not _plain(stimulus):
            # 只有小标题、没有共用材料，补进去也没有信息量。
            continue
        if any(_as_int(candidate.group(1)) in range(first, last + 1)
               for candidate in _CHILD_HEADING.finditer(stimulus)):
            # 材料里还夹着本组的题号，说明区间判断不可靠。
            continue
        groups.append({
            "group_id": "",
            "numbers": list(range(first, last + 1)),
            "first": first,
            "last": last,
            "heading": heading,
            "heading_start": match.start(),
            "heading_end": body_start,
            "stimulus": stimulus.strip(),
            "stimulus_start": body_start,
            "stimulus_end": child.start(),
            "child_sources": _child_sources(
                text, child, list(range(first, last + 1))),
        })
        covered.append((match.start(), child.start()))
    seen: dict[str, int] = {}
    for group in groups:
        base = f"pdf-q{group['first']}-{group['last']}"
        seen[base] = seen.get(base, 0) + 1
        group["group_id"] = base if seen[base] == 1 else f"{base}-{seen[base]}"
    return groups


def _lock_map(locks) -> dict[str, str]:
    mapping = {}
    for lock in locks or ():
        lock_id = getattr(lock, "lock_id", None)
        original = getattr(lock, "original", None)
        if lock_id and original:
            mapping[str(lock_id)] = str(original)
    return mapping


def _visible(text: str, locks: dict[str, str]) -> str:
    """把公式编号换回可见 LaTeX，供跨题复制；查不到编号就原样保留。"""
    def replace(match):
        token = _LOCK_ID.match(match.group(0))
        return locks.get(token.group(2), match.group(0)) if token else match.group(0)

    return _LOCK_BLOCK.sub(replace, text)


def _number_index(
    questions: list[dict], source_matches, groups=(), source: str = "", locks=None,
) -> dict[int, int]:
    """题号 → 拆分结果下标，只认正文来源匹配。"""
    index_of: dict[int, int] = {}
    for match in source_matches or ():
        if not isinstance(match, dict):
            continue
        if match.get("field") not in (None, "content"):
            continue
        number = _as_int(match.get("source_number"))
        index = match.get("question_index")
        if number is None or not isinstance(index, int) or not 0 <= index < len(questions):
            continue
        own = _as_int(questions[index].get("source_number"))
        if own is not None and own != number:
            # 来源匹配下标与题目自带题号冲突时不采信，交给后面的题号扫描。
            continue
        index_of.setdefault(number, index)
    for index, question in enumerate(questions):
        number = _as_int(question.get("source_number"))
        if number is not None:
            index_of.setdefault(number, index)
    if not index_of:
        return index_of
    used = set(index_of.values())
    for index, question in enumerate(questions):
        if index in used:
            continue
        heading = _CONTENT_HEADING.match(str(question.get("content") or ""))
        number = _as_int(heading.group(1)) if heading else None
        if number is not None and number not in index_of:
            index_of[number] = index
            used.add(index)
    # A table-shaped choice card can lose its source_match even though its
    # stem is still present verbatim in the source. Fill only unique matches.
    locks_by_id = _lock_map(locks)
    probes = {
        index: _content_probe(question.get("content")) for index, question in enumerate(questions)
    }
    for group in groups:
        for child in group.get("child_sources") or ():
            number = child["number"]
            if number in index_of:
                continue
            plain = _plain(_visible(source[child["start"]:child["end"]], locks_by_id))
            if not plain:
                continue
            matches = [index for index, probe in probes.items()
                       if index not in used and len(probe) >= 24 and probe in plain]
            if len(matches) != 1:
                continue
            index = matches[0]
            owners = [candidate["number"] for other in groups
                      for candidate in other.get("child_sources") or ()
                      if probes[index] in _plain(_visible(
                          source[candidate["start"]:candidate["end"]], locks_by_id))]
            if owners == [number]:
                index_of[number] = index
                used.add(index)
    return index_of


def _stimulus_pages(text: str, page_texts, page_indices) -> list[int]:
    """按页正文定位共用材料出现的页码，找不到就返回空列表。"""
    key = _plain(text)[:_KEY_LENGTH]
    if not key or not page_texts:
        return []
    indices = list(page_indices or range(len(page_texts)))
    pages = []
    for position, page_text in enumerate(page_texts):
        if key not in _plain(page_text):
            continue
        try:
            pages.append(int(indices[position]) + 1)
        except (IndexError, TypeError, ValueError):
            pages.append(position + 1)
    return pages


def _mark(question: dict, group: dict, number: int, position: int, total: int) -> None:
    question["pdf_question_group"] = {
        "group_id": group["group_id"],
        "numbers": list(group["numbers"]),
        "position": position,
        "total": total,
        "heading": group["heading"],
    }


def expand_shared_pdf_groups(
    questions: list[dict], source: str, locks=(), source_matches=(),
    *, page_texts=None, page_indices=None,
) -> dict:
    """把题组共用材料补到每个缺它的子题前面，并返回可核对的过程报告。"""
    report = {
        "status": "completed",
        "groups_detected": 0,
        "groups_expanded": 0,
        "questions_updated": 0,
        "groups": [],
        "skipped": [],
        "validation": {"ok": True, "checked": 0, "missing": []},
    }
    groups = detect_question_groups(source)
    report["groups_detected"] = len(groups)
    if not groups:
        report["status"] = "no_groups"
        return report
    if not questions:
        report["status"] = "no_questions"
        return report
    locks_by_id = _lock_map(locks)
    index_of = _number_index(questions, source_matches, groups, str(source or ""), locks)
    keys: dict[str, str] = {}
    if not index_of:
        report["status"] = "no_numbers"
        return report
    for group in groups:
        entry = {
            "group_id": group["group_id"],
            "numbers": list(group["numbers"]),
            "heading": group["heading"],
            "stimulus_start": group["stimulus_start"],
            "stimulus_end": group["stimulus_end"],
            "stimulus_pages": _stimulus_pages(
                _visible(group["stimulus"], locks_by_id), page_texts, page_indices),
            "formula_locks": len(_LOCK_BLOCK.findall(group["stimulus"])),
            "images": len(_URL.findall(group["stimulus"])) + len(_SLOT.findall(group["stimulus"])),
            "children": [],
            "adjacent_with_stimulus": [],
        }
        present = [(number, index_of[number]) for number in group["numbers"] if number in index_of]
        missing_numbers = [number for number in group["numbers"] if number not in index_of]
        if missing_numbers:
            entry["missing_numbers"] = missing_numbers
        if len(present) < 2:
            entry["action"] = "skipped"
            entry["reason"] = "children_not_found"
            report["skipped"].append({"group_id": group["group_id"],
                                      "numbers": entry["numbers"],
                                      "reason": "children_not_found"})
            report["groups"].append(entry)
            continue
        body = _visible(group["stimulus"], locks_by_id).strip()
        body_key = _plain(body)
        # 只有小标题的组早被跳过；材料太短时连小标题一起比对，避免几个词
        # 就判定为「已经有了」而不补。
        probe = body_key if len(body_key) >= 24 else _plain(group["heading"] + body)
        if not probe:
            entry["action"] = "skipped"
            entry["reason"] = "empty_stimulus"
            report["skipped"].append({"group_id": group["group_id"],
                                      "numbers": entry["numbers"],
                                      "reason": "empty_stimulus"})
            report["groups"].append(entry)
            continue
        insert = f"{group['heading']}\n\n{body}" if body else group["heading"]
        for position, (number, index) in enumerate(present, 1):
            question = questions[index]
            _mark(question, group, number, position, len(present))
            content = str(question.get("content") or "")
            if _covered(probe, _plain(content)):
                entry["children"].append({"question_index": index, "source_number": number,
                                          "action": "already_present"})
                continue
            question["content"] = f"{insert}\n\n{content}" if content.strip() else insert
            entry["children"].append({"question_index": index, "source_number": number,
                                      "action": "prepended"})
            report["questions_updated"] += 1
        if any(child["action"] == "prepended" for child in entry["children"]):
            entry["action"] = "expanded"
            report["groups_expanded"] += 1
        else:
            entry["action"] = "already_present"
        keys[group["group_id"]] = probe
        # 上一题常把这段材料当成自己的结尾：只记录，不删原文。
        adjacent = index_of.get(group["first"] - 1)
        if adjacent is not None and adjacent not in {index for _n, index in present}:
            if _covered(probe, _plain(str(questions[adjacent].get("content") or ""))):
                entry["adjacent_with_stimulus"].append(adjacent)
        report["groups"].append(entry)
    for entry in report["groups"]:
        probe = keys.get(entry["group_id"])
        if not probe:
            continue
        for child in entry["children"]:
            index = child["question_index"]
            report["validation"]["checked"] += 1
            if not _covered(probe, _plain(str(questions[index].get("content") or ""))):
                report["validation"]["missing"].append(child)
    report["validation"]["ok"] = not report["validation"]["missing"]
    return report
