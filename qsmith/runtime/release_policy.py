"""Single-source release and update path/ZIP safety policy.

This module is standard-library only and has no import-time side effects.  It
is the single authority shared by ``scripts/build_release.py``,
``scripts/release_overlay.py``, ``qsmith/runtime/self_update.py`` and
``scripts/apply_update.py`` (the updater copies this file into its runner).

Public API
----------
Exceptions
    ``ReleasePolicyError`` (subclass of ``RuntimeError``).

Constants
    ``PROTECTED_DATA_PATHS``
        Root-relative user data paths that releases and updates must never
        touch (matches the overlay's hard-protected paths).
    ``FORBIDDEN_PATH_PARTS`` / ``ALLOWED_HIDDEN_NAMES`` /
    ``ALLOWED_UPLOAD_KEEP``
        Forbidden directory/file parts and the only allowed dot files.
    ``DATABASE_SUFFIXES`` / ``SENSITIVE_SUFFIXES``
        Database/companion and local export/artifact suffixes.
    ``MAX_ZIP_MEMBERS`` / ``MAX_ZIP_MEMBER_BYTES`` / ``MAX_ZIP_TOTAL_BYTES`` /
    ``MAX_ZIP_COMPRESSION_RATIO`` / ``MIN_RATIO_CHECK_BYTES`` /
    ``MAX_ZIP_PATH_LENGTH``
        Default bounds for ``validate_zip_members`` / ``validate_zip_file``.

Paths and sensitivity
    ``validate_relative_path(value, label="path") -> PurePosixPath``
        Strict canonical POSIX relative path validation; raises on absolute
        paths, ``..``/``.``/empty parts, backslashes, colons, control
        characters, trailing spaces/dots, and non-canonical separators.
    ``sensitive_path_reason(relative_path, *, allow_upload_keep=True)``
        Return a human-readable violation string or ``None``.  Unsafe paths
        fail closed with ``"unsafe path"`` instead of raising.
    ``is_sensitive_path(relative_path, *, allow_upload_keep=True) -> bool``
    ``release_path_violation(relative_path, *, allow_upload_keep=True)``
        Alias of ``sensitive_path_reason`` for release tree/ZIP checks.
    ``is_protected_data_path(relative_path, extra=(), *, allow_upload_keep=False)``
        Overlay/update protection check (case-insensitive roots plus root-level
        database/companion files).
    ``assert_unique_paths(paths, label="paths")``
        Reject exact duplicates, case-insensitive collisions, and file/dir
        prefix collisions.

Links, junctions, traversal
    ``metadata_is_link_or_junction(metadata) -> bool``
        Pure check on an ``os.stat_result`` (``S_ISLNK``, Windows
        ``st_file_attributes & FILE_ATTRIBUTE_REPARSE_POINT``, and
        ``st_reparse_tag`` for mount-point/symlink reparse tags).
    ``is_link_or_junction(path) -> bool``
    ``assert_not_link_or_junction(path, label="path") -> Path``
    ``assert_within_root(root, target, label="path", *, check_target=True)``
        Lexical containment plus per-component link/junction checks and a
        resolved-parent containment check.  Returns the absolute target path.
    ``path_has_local_parent(root, target) -> bool``
    ``iter_tree_entries(root, *, label="tree")``
        Yield ``(PurePosixPath, Path, is_directory)``; raises on any link,
        junction, reparse point, special file, unsafe name, or escape.
    ``walk_tree_files(root, *, label="tree")``
    ``walk_tree_directories(root, *, label="tree")``

ZIP archives
    ``validate_zip_member_name(name, label="ZIP member") -> (name, is_dir)``
        Reject absolute paths, ``..``/``.``/empty components, backslashes,
        colons, control characters, and non-canonical names.
    ``is_zip_symlink(info) -> bool``
    ``validate_zip_members(zip_ref, *, label="archive", ...) -> list[ZipInfo]``
        Reject symlink/special members, duplicate/case-colliding paths,
        file/directory prefix conflicts, excessive member counts,
        per-member/total uncompressed sizes, and suspicious compression
        ratios.  ``reject_sensitive=True`` also applies
        ``release_path_violation`` to every member.
    ``validate_zip_file(path, *, label="archive", verify_crc=True, ...)``
        Open a ZIP, validate member headers *before* CRC reading (so bombs are
        rejected before decompression), then verify CRCs when requested.
    ``validate_zip_archive(...)``
        Alias/wrapper for ``validate_zip_file``.
    ``extract_zip_file(path, destination, *, label="archive", ...)``
        Validate then extract with per-component link checks and byte limits.

All functions are deterministic and do not read environment variables, create
directories at import time, or touch the network.
"""

from __future__ import annotations

import os
import stat
import zipfile
from pathlib import Path, PurePath, PurePosixPath
from typing import Iterable, Iterator

__all__ = [
    "ALLOWED_HIDDEN_NAMES",
    "ALLOWED_UPLOAD_KEEP",
    "ALLOWED_RUNTIME_ARCHIVE_PATHS",
    "DATABASE_SUFFIXES",
    "FILE_ATTRIBUTE_REPARSE_POINT",
    "FORBIDDEN_PATH_PARTS",
    "IO_REPARSE_TAG_MOUNT_POINT",
    "IO_REPARSE_TAG_SYMLINK",
    "MAX_ZIP_COMPRESSION_RATIO",
    "MAX_ZIP_MEMBERS",
    "MAX_ZIP_MEMBER_BYTES",
    "MAX_ZIP_PATH_LENGTH",
    "MAX_ZIP_TOTAL_BYTES",
    "MIN_RATIO_CHECK_BYTES",
    "PROTECTED_DATA_PATHS",
    "ReleasePolicyError",
    "SENSITIVE_SUFFIXES",
    "assert_not_link_or_junction",
    "assert_unique_paths",
    "assert_within_root",
    "extract_zip_file",
    "is_link_or_junction",
    "is_protected_data_path",
    "is_sensitive_path",
    "is_zip_symlink",
    "iter_tree_entries",
    "metadata_is_link_or_junction",
    "path_has_local_parent",
    "release_path_violation",
    "sensitive_path_reason",
    "validate_relative_path",
    "validate_zip_archive",
    "validate_zip_file",
    "validate_zip_member_name",
    "validate_zip_members",
    "walk_tree_directories",
    "walk_tree_files",
]


class ReleasePolicyError(RuntimeError):
    """Raised when a release/update path or archive violates policy."""


# Windows reparse-point flags/tags (kept as literals so the policy works on
# every host, including POSIX test runners simulating Windows metadata).
FILE_ATTRIBUTE_REPARSE_POINT = 0x400
IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003
IO_REPARSE_TAG_SYMLINK = 0xA000000C

# Keep the order/value aligned with release_overlay.HARD_PROTECTED_PATHS and
# build_release.OVERLAY_PROTECTED_PATHS.  These are user data, never release
# members or update targets.
PROTECTED_DATA_PATHS = (
    ".env",
    ".system_generated",
    "data_backup",
    "math_question_bank.db",
    "math_question_bank.db-wal",
    "math_question_bank.db-shm",
    "static/uploads",
    "venv",
)

# Case-insensitive path parts that must never appear in a release tree or
# archive.  ``uploads`` is handled separately so the reviewed
# ``static/uploads/.gitkeep`` placeholder can be allowed.
FORBIDDEN_PATH_PARTS = frozenset(
    {
        ".build_cache",
        ".ds_store",
        ".git",
        ".github",
        ".pytest",
        ".pytest_cache",
        ".system_generated",
        ".venv",
        "__pycache__",
        "data_backup",
        "desktop",
        "docs",
        "release_output",
        "restored_content_sources",
        "scratch",
        "test_uploads",
        "tests",
        "venv",
    }
)

ALLOWED_HIDDEN_NAMES = frozenset({".gitkeep", ".rels"})
ALLOWED_UPLOAD_KEEP = "static/uploads/.gitkeep"

_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{number}" for number in range(1, 10)),
        *(f"lpt{number}" for number in range(1, 10)),
    }
)

DATABASE_SUFFIXES = (
    ".db",
    ".db-journal",
    ".db-shm",
    ".db-wal",
    ".sqlite",
    ".sqlite-journal",
    ".sqlite-shm",
    ".sqlite-wal",
    ".sqlite3",
    ".sqlite3-journal",
    ".sqlite3-shm",
    ".sqlite3-wal",
)

SENSITIVE_SUFFIXES = (
    *DATABASE_SUFFIXES,
    ".log",
    ".failed_attempt",
    ".pdf",
    ".zip",
    ".tar",
    ".tar.gz",
    ".tgz",
    ".7z",
    ".pyc",
    ".pyo",
)

# Reviewed archives that are part of the pinned embedded Python runtime.
# Standard library modules live in this ZIP; every other archive stays banned.
ALLOWED_RUNTIME_ARCHIVE_PATHS = frozenset({"python/python310.zip"})

# ZIP bounds.  These are deliberately finite but generous enough for the
# pinned embedded Python runtime, wheels, and the desktop host runtime.
MAX_ZIP_MEMBERS = 100_000
MAX_ZIP_MEMBER_BYTES = 512 * 1024 * 1024
MAX_ZIP_TOTAL_BYTES = 2 * 1024 * 1024 * 1024
MAX_ZIP_COMPRESSION_RATIO = 200
MIN_RATIO_CHECK_BYTES = 1024 * 1024
MAX_ZIP_PATH_LENGTH = 4096

_FORBIDDEN_PATH_PARTS_FOLDED = frozenset(
    part.casefold() for part in FORBIDDEN_PATH_PARTS
)
_ALLOWED_HIDDEN_NAMES_FOLDED = frozenset(
    name.casefold() for name in ALLOWED_HIDDEN_NAMES
)
_ALLOWED_UPLOAD_KEEP_FOLDED = ALLOWED_UPLOAD_KEEP.casefold()
_ALLOWED_UPLOAD_DIRECTORY_FOLDED = PurePosixPath(ALLOWED_UPLOAD_KEEP).parent.as_posix().casefold()


def _as_fs_text(value, label: str) -> str:
    if isinstance(value, PurePath):
        return value.as_posix()
    if isinstance(value, str):
        return value
    if isinstance(value, os.PathLike):
        raw = os.fspath(value)
        if not isinstance(raw, str):
            raise ReleasePolicyError(f"{label} must be a text path")
        return raw
    raise ReleasePolicyError(f"{label} must be a text path")


def _check_common_text(text: str, label: str) -> None:
    if not text:
        raise ReleasePolicyError(f"{label} must not be empty")
    if "\x00" in text:
        raise ReleasePolicyError(f"{label} contains a NUL byte")
    if "\\" in text:
        raise ReleasePolicyError(f"{label} must use POSIX separators")
    if ":" in text:
        raise ReleasePolicyError(f"{label} must not contain a colon")
    if any(ord(character) < 32 or ord(character) == 127 for character in text):
        raise ReleasePolicyError(f"{label} contains a control character")


def _check_component(part: str, label: str) -> None:
    if part in {"", ".", ".."}:
        raise ReleasePolicyError(f"{label} contains an unsafe path component")
    if part != part.rstrip(" ."):
        raise ReleasePolicyError(
            f"{label} contains a component ending in a space or dot"
        )
    base = part.split(".", 1)[0].casefold()
    if base in _WINDOWS_RESERVED_NAMES:
        raise ReleasePolicyError(f"{label} contains a reserved device name")


def validate_relative_path(value, label: str = "path") -> PurePosixPath:
    """Validate and return a canonical POSIX relative path."""
    text = _as_fs_text(value, label)
    _check_common_text(text, label)
    if text.startswith("/"):
        raise ReleasePolicyError(f"{label} must be relative: {text!r}")
    path = PurePosixPath(text)
    if path.is_absolute():
        raise ReleasePolicyError(f"{label} must be relative: {text!r}")
    if path.as_posix() != text:
        raise ReleasePolicyError(f"{label} is not canonical: {text!r}")
    for part in path.parts:
        _check_component(part, label)
    if len(text) > MAX_ZIP_PATH_LENGTH:
        raise ReleasePolicyError(f"{label} is longer than the path limit")
    return path


def _is_database_name(name: str) -> bool:
    lowered = name.casefold()
    if lowered.endswith(".db") or ".db-" in lowered or ".db." in lowered:
        return True
    return ".sqlite" in lowered


def _name_sensitivity_reason(name: str) -> str | None:
    lowered = name.casefold()
    if (
        lowered == ".env"
        or lowered.startswith(".env.")
        or lowered.endswith(".env.local")
    ):
        return "local environment or secret file"
    if _is_database_name(name):
        return "persistent database or companion file"
    if lowered.endswith(".log"):
        return "runtime log"
    if lowered.endswith(".failed_attempt"):
        return "failed attempt artifact"
    if lowered.endswith((".pdf", ".zip", ".tar", ".tar.gz", ".tgz", ".7z")):
        return "local export or archive"
    if lowered.endswith((".pyc", ".pyo")):
        return "compiled Python artifact"
    return None


def _sensitive_path_reason(
    path: PurePosixPath, *, allow_upload_keep: bool
) -> str | None:
    folded_name = path.as_posix().casefold()
    if folded_name in ALLOWED_RUNTIME_ARCHIVE_PATHS:
        return None
    if allow_upload_keep and folded_name == _ALLOWED_UPLOAD_KEEP_FOLDED:
        return None
    folded_parts = tuple(part.casefold() for part in path.parts)
    if "uploads" in folded_parts:
        return "user uploads"
    for part, folded in zip(path.parts, folded_parts):
        if folded in _FORBIDDEN_PATH_PARTS_FOLDED:
            return "forbidden release directory or local artifact"
        reason = _name_sensitivity_reason(part)
        if reason:
            return reason
        if part.startswith(".") and folded not in _ALLOWED_HIDDEN_NAMES_FOLDED:
            return "hidden or local state file"
    return None


def sensitive_path_reason(
    relative_path, *, allow_upload_keep: bool = True
) -> str | None:
    """Return why *relative_path* is forbidden, or ``None`` when allowed."""
    try:
        path = validate_relative_path(relative_path)
    except ReleasePolicyError:
        return "unsafe path"
    return _sensitive_path_reason(path, allow_upload_keep=allow_upload_keep)


def release_path_violation(
    relative_path, *, allow_upload_keep: bool = True
) -> str | None:
    """Alias of :func:`sensitive_path_reason` for release checks."""
    return sensitive_path_reason(
        relative_path, allow_upload_keep=allow_upload_keep
    )


def is_sensitive_path(
    relative_path, *, allow_upload_keep: bool = True
) -> bool:
    """Return ``True`` when *relative_path* violates release path policy."""
    return sensitive_path_reason(
        relative_path, allow_upload_keep=allow_upload_keep
    ) is not None


def is_protected_data_path(
    relative_path,
    extra: Iterable = (),
    *,
    allow_upload_keep: bool = False,
) -> bool:
    """Return whether *relative_path* is user data protected from updates."""
    try:
        path = validate_relative_path(relative_path, label="protected path")
    except ReleasePolicyError:
        return True
    if (
        allow_upload_keep
        and path.as_posix().casefold() == _ALLOWED_UPLOAD_KEEP_FOLDED
    ):
        return False
    folded = path.as_posix().casefold()
    roots = list(PROTECTED_DATA_PATHS)
    roots.extend(extra)
    for root in roots:
        try:
            root_path = validate_relative_path(root, label="protected root")
        except ReleasePolicyError:
            continue
        root_text = root_path.as_posix().casefold()
        if folded == root_text or folded.startswith(root_text + "/"):
            return True
    if len(path.parts) == 1 and _is_database_name(path.name):
        return True
    return False


def assert_unique_paths(paths: Iterable, label: str = "paths") -> set[str]:
    """Reject duplicate, case-colliding, and path/file prefix collisions."""
    seen: dict[str, PurePosixPath] = {}
    for value in paths:
        path = validate_relative_path(value, label=label)
        key = path.as_posix().casefold()
        previous = seen.get(key)
        if previous is not None:
            if previous.as_posix() == path.as_posix():
                raise ReleasePolicyError(
                    f"{label} contains a duplicate path: {path.as_posix()}"
                )
            raise ReleasePolicyError(
                f"{label} contains a case-insensitive path collision: "
                f"{previous.as_posix()} and {path.as_posix()}"
            )
        seen[key] = path
    for path in seen.values():
        for parent in path.parents:
            if parent == PurePosixPath("."):
                continue
            if parent.as_posix().casefold() in seen:
                raise ReleasePolicyError(
                    f"{label} contains a file/directory path conflict: "
                    f"{parent.as_posix()} and {path.as_posix()}"
                )
    return {path.as_posix() for path in seen.values()}


def metadata_is_link_or_junction(metadata) -> bool:
    """Return ``True`` for symlinks and Windows junctions/reparse points."""
    mode = getattr(metadata, "st_mode", 0) or 0
    if stat.S_ISLNK(mode):
        return True
    attributes = getattr(metadata, "st_file_attributes", 0) or 0
    if attributes & FILE_ATTRIBUTE_REPARSE_POINT:
        return True
    reparse_tag = getattr(metadata, "st_reparse_tag", 0) or 0
    if reparse_tag in {IO_REPARSE_TAG_MOUNT_POINT, IO_REPARSE_TAG_SYMLINK}:
        return True
    return False


def is_link_or_junction(path) -> bool:
    """Return whether an existing path is a link, junction, or reparse point."""
    try:
        metadata = os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise ReleasePolicyError(f"cannot inspect path metadata: {path}") from exc
    return metadata_is_link_or_junction(metadata)


def assert_not_link_or_junction(path, label: str = "path") -> Path:
    """Return *path* as ``Path`` or fail closed if it is a link/junction."""
    target = Path(path)
    try:
        metadata = os.lstat(target)
    except OSError as exc:
        raise ReleasePolicyError(f"{label} is missing or inaccessible") from exc
    if metadata_is_link_or_junction(metadata):
        raise ReleasePolicyError(
            f"{label} is a symbolic link, junction, or reparse point"
        )
    return target


def _is_within(root: str, candidate: str) -> bool:
    root_norm = os.path.normcase(os.path.normpath(root))
    candidate_norm = os.path.normcase(os.path.normpath(candidate))
    try:
        return os.path.commonpath([root_norm, candidate_norm]) == root_norm
    except ValueError:
        return False


def assert_within_root(
    root,
    target,
    label: str = "path",
    *,
    check_target: bool = True,
) -> Path:
    """Ensure *target* stays under *root* without crossing links/junctions."""
    root_abs = Path(os.path.abspath(os.fspath(root)))
    target_path = Path(target)
    if not target_path.is_absolute():
        target_path = root_abs / target_path
    target_abs = Path(os.path.abspath(target_path))

    try:
        rel_text = os.path.relpath(target_abs, root_abs)
    except ValueError as exc:
        raise ReleasePolicyError(f"{label} escapes its root") from exc
    if rel_text == os.curdir:
        rel_parts: tuple[str, ...] = ()
    else:
        rel_parts = Path(rel_text).parts
        if rel_parts and rel_parts[0] == os.pardir:
            raise ReleasePolicyError(f"{label} escapes its root")

    try:
        root_metadata = os.lstat(root_abs)
    except FileNotFoundError:
        root_metadata = None
    except OSError as exc:
        raise ReleasePolicyError("cannot inspect path root") from exc
    if root_metadata is not None and metadata_is_link_or_junction(root_metadata):
        raise ReleasePolicyError(
            "path root is a symbolic link, junction, or reparse point"
        )

    components = rel_parts if check_target else rel_parts[:-1]
    current = root_abs
    for part in components:
        current = current / part
        try:
            metadata = os.lstat(current)
        except FileNotFoundError:
            break
        except OSError as exc:
            raise ReleasePolicyError(f"cannot inspect {label}") from exc
        if metadata_is_link_or_junction(metadata):
            raise ReleasePolicyError(
                f"{label} crosses a symbolic link, junction, or reparse point"
            )

    root_resolved = os.path.realpath(root_abs)
    if not _is_within(root_resolved, os.path.realpath(target_abs.parent)):
        raise ReleasePolicyError(f"{label} escapes its root")
    if check_target and os.path.lexists(target_abs):
        if not _is_within(root_resolved, os.path.realpath(target_abs)):
            raise ReleasePolicyError(f"{label} escapes its root")
    return target_abs


def path_has_local_parent(root, target) -> bool:
    """Return whether *target*'s parent chain is local and link-free."""
    try:
        assert_within_root(root, target, label="path", check_target=False)
    except ReleasePolicyError:
        return False
    return True


def iter_tree_entries(root, *, label: str = "tree") -> Iterator[tuple]:
    """Yield ``(relative_path, path, is_directory)`` while rejecting links."""
    root_path = Path(os.path.abspath(os.fspath(root)))
    try:
        root_metadata = os.lstat(root_path)
    except OSError as exc:
        raise ReleasePolicyError(f"{label} is missing or inaccessible") from exc
    if metadata_is_link_or_junction(root_metadata):
        raise ReleasePolicyError(
            f"{label} root is a symbolic link, junction, or reparse point"
        )
    if not stat.S_ISDIR(root_metadata.st_mode):
        raise ReleasePolicyError(f"{label} root is not a directory")
    root_resolved = os.path.realpath(root_path)

    stack: list[tuple[Path, PurePosixPath]] = [(root_path, PurePosixPath())]
    while stack:
        directory, relative_directory = stack.pop()
        try:
            with os.scandir(directory) as iterator:
                entries = sorted(iterator, key=lambda entry: entry.name)
        except OSError as exc:
            raise ReleasePolicyError(f"cannot read {label} directory") from exc
        for entry in entries:
            relative = relative_directory / entry.name
            try:
                relative = validate_relative_path(
                    relative.as_posix(), label=f"{label} entry"
                )
            except ReleasePolicyError as exc:
                raise ReleasePolicyError(
                    f"{label} contains an unsafe entry name: {entry.name!r}"
                ) from exc
            try:
                metadata = os.lstat(entry.path)
            except OSError as exc:
                raise ReleasePolicyError(f"cannot inspect {label} entry") from exc
            if metadata_is_link_or_junction(metadata):
                raise ReleasePolicyError(
                    f"{label} contains a symbolic link, junction, or reparse "
                    f"point: {relative.as_posix()}"
                )
            if not _is_within(root_resolved, os.path.realpath(entry.path)):
                raise ReleasePolicyError(
                    f"{label} entry escapes its root: {relative.as_posix()}"
                )
            if stat.S_ISDIR(metadata.st_mode):
                yield relative, Path(entry.path), True
                stack.append((Path(entry.path), relative))
            elif stat.S_ISREG(metadata.st_mode):
                yield relative, Path(entry.path), False
            else:
                raise ReleasePolicyError(
                    f"{label} contains a special file: {relative.as_posix()}"
                )


def walk_tree_files(root, *, label: str = "tree") -> list[tuple[PurePosixPath, Path]]:
    """Return sorted regular files under *root*; reject links/junctions."""
    files = [
        (relative, path)
        for relative, path, is_directory in iter_tree_entries(root, label=label)
        if not is_directory
    ]
    files.sort(key=lambda item: item[0].as_posix())
    return files


def walk_tree_directories(
    root, *, label: str = "tree"
) -> list[tuple[PurePosixPath, Path]]:
    """Return sorted directories under *root*; reject links/junctions."""
    directories = [
        (relative, path)
        for relative, path, is_directory in iter_tree_entries(root, label=label)
        if is_directory
    ]
    directories.sort(key=lambda item: item[0].as_posix())
    return directories


def validate_zip_member_name(
    name, label: str = "ZIP member"
) -> tuple[str, bool]:
    """Validate a ZIP member path and return ``(normalized, is_directory)``."""
    if not isinstance(name, str) or not name:
        raise ReleasePolicyError(f"{label} has an empty or invalid name")
    _check_common_text(name, label)
    if name.startswith("/"):
        raise ReleasePolicyError(f"{label} is absolute: {name!r}")
    is_directory = name.endswith("/")
    normalized = name[:-1] if is_directory else name
    if not normalized or normalized.endswith("/"):
        raise ReleasePolicyError(f"{label} has an empty path component")
    try:
        relative = validate_relative_path(normalized, label=label)
    except ReleasePolicyError as exc:
        raise ReleasePolicyError(
            f"{label} has an unsafe path: {name!r}"
        ) from exc
    return relative.as_posix(), is_directory


def _zip_external_mode(info) -> int:
    return (getattr(info, "external_attr", 0) or 0) >> 16


def is_zip_symlink(info) -> bool:
    """Return ``True`` when a ZIP member carries Unix symlink mode bits."""
    mode = _zip_external_mode(info)
    return stat.S_ISLNK(mode)


def _is_special_zip_member(info) -> bool:
    mode = _zip_external_mode(info)
    file_type = stat.S_IFMT(mode)
    return file_type not in {0, stat.S_IFREG, stat.S_IFDIR}


def validate_zip_members(
    zip_ref,
    *,
    label: str = "archive",
    max_members: int = MAX_ZIP_MEMBERS,
    max_member_bytes: int = MAX_ZIP_MEMBER_BYTES,
    max_total_bytes: int = MAX_ZIP_TOTAL_BYTES,
    max_compression_ratio: float = MAX_ZIP_COMPRESSION_RATIO,
    min_ratio_check_bytes: int = MIN_RATIO_CHECK_BYTES,
    reject_sensitive: bool = False,
) -> list[zipfile.ZipInfo]:
    """Validate all ZIP member headers and return the reviewed member list."""
    infos = list(zip_ref.infolist())
    if len(infos) > max_members:
        raise ReleasePolicyError(
            f"{label} contains too many ZIP members ({len(infos)} > {max_members})"
        )
    seen: dict[str, str] = {}
    file_keys: set[str] = set()
    total_bytes = 0
    validated: list[zipfile.ZipInfo] = []
    for info in infos:
        raw_name = info.filename
        normalized, is_directory = validate_zip_member_name(
            raw_name, label=f"{label} member"
        )
        if is_zip_symlink(info):
            raise ReleasePolicyError(
                f"{label} contains a symbolic link member: {normalized}"
            )
        if _is_special_zip_member(info):
            raise ReleasePolicyError(
                f"{label} contains a special file member: {normalized}"
            )
        key = normalized.casefold()
        previous = seen.get(key)
        if previous is not None:
            if previous == normalized:
                raise ReleasePolicyError(
                    f"{label} contains a duplicate member path: {normalized}"
                )
            raise ReleasePolicyError(
                f"{label} contains a case-insensitive path collision: "
                f"{previous} and {normalized}"
            )
        seen[key] = normalized
        if reject_sensitive:
            reason = sensitive_path_reason(normalized)
            # The reviewed uploads placeholder is packed with its empty
            # parent directory by some archive tools; only that directory
            # entry is tolerated, never files under static/uploads/.
            if reason and is_directory and key == _ALLOWED_UPLOAD_DIRECTORY_FOLDED:
                reason = None
            if reason:
                raise ReleasePolicyError(
                    f"{label} contains forbidden member {normalized} ({reason})"
                )
        if not is_directory:
            file_keys.add(key)
            file_size = info.file_size
            compressed_size = info.compress_size
            if file_size < 0 or compressed_size < 0:
                raise ReleasePolicyError(
                    f"{label} member has an invalid size: {normalized}"
                )
            if file_size > max_member_bytes:
                raise ReleasePolicyError(
                    f"{label} member exceeds the single-file size limit: "
                    f"{normalized}"
                )
            if file_size > 0 and compressed_size <= 0:
                raise ReleasePolicyError(
                    f"{label} member has an invalid compression ratio: "
                    f"{normalized}"
                )
            total_bytes += file_size
            if total_bytes > max_total_bytes:
                raise ReleasePolicyError(
                    f"{label} exceeds the total uncompressed size limit"
                )
            if file_size > min_ratio_check_bytes:
                if compressed_size <= 0:
                    raise ReleasePolicyError(
                        f"{label} member has an invalid compression ratio: "
                        f"{normalized}"
                    )
                if file_size / compressed_size > max_compression_ratio:
                    raise ReleasePolicyError(
                        f"{label} member exceeds the compression ratio limit: "
                        f"{normalized}"
                    )
        validated.append(info)
    for key, original in seen.items():
        parts = key.split("/")
        for index in range(1, len(parts)):
            parent = "/".join(parts[:index])
            if parent in file_keys:
                raise ReleasePolicyError(
                    f"{label} contains a file/directory path conflict: "
                    f"{seen[parent]} and {original}"
                )
    return validated


def validate_zip_file(
    path,
    *,
    label: str = "archive",
    verify_crc: bool = True,
    **limits,
) -> list[zipfile.ZipInfo]:
    """Validate a ZIP file's headers (and optionally CRCs) before extraction."""
    try:
        with zipfile.ZipFile(path, "r") as zip_ref:
            members = validate_zip_members(zip_ref, label=label, **limits)
            if verify_crc:
                corrupt_member = zip_ref.testzip()
                if corrupt_member is not None:
                    raise ReleasePolicyError(
                        f"{label} contains a corrupt member: {corrupt_member}"
                    )
            return members
    except ReleasePolicyError:
        raise
    except (OSError, zipfile.BadZipFile) as exc:
        raise ReleasePolicyError(f"{label} is not a valid ZIP archive") from exc


def validate_zip_archive(
    path,
    *,
    label: str = "archive",
    verify_crc: bool = True,
    **limits,
) -> list[zipfile.ZipInfo]:
    """Compatibility wrapper around :func:`validate_zip_file`."""
    return validate_zip_file(
        path, label=label, verify_crc=verify_crc, **limits
    )


def extract_zip_file(
    path,
    destination,
    *,
    label: str = "archive",
    verify_crc: bool = True,
    **limits,
) -> list[str]:
    """Validate *path* and extract it safely under *destination*."""
    destination_path = Path(os.path.abspath(os.fspath(destination)))
    destination_path.mkdir(parents=True, exist_ok=True)
    assert_not_link_or_junction(destination_path, f"{label} destination")
    members = validate_zip_file(
        path, label=label, verify_crc=verify_crc, **limits
    )
    extracted: list[str] = []
    with zipfile.ZipFile(path, "r") as zip_ref:
        for info in members:
            normalized, is_directory = validate_zip_member_name(
                info.filename, label=f"{label} member"
            )
            target = destination_path.joinpath(
                *PurePosixPath(normalized).parts
            )
            assert_within_root(destination_path, target, label=f"{label} member")
            if is_directory:
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            assert_within_root(destination_path, target, label=f"{label} member")
            written = 0
            expected_size = info.file_size
            with zip_ref.open(info, "r") as source, target.open("wb") as sink:
                while True:
                    chunk = source.read(1024 * 1024)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > expected_size:
                        raise ReleasePolicyError(
                            f"{label} member exceeded its declared size: {normalized}"
                        )
                    sink.write(chunk)
            if written != expected_size:
                raise ReleasePolicyError(
                    f"{label} member was truncated: {normalized}"
                )
            mode = _zip_external_mode(info) & 0o777
            if mode and os.name != "nt":
                try:
                    os.chmod(target, mode)
                except OSError:
                    pass
            extracted.append(normalized)
    return extracted
