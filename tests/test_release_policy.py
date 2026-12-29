import io
import os
import stat
import warnings
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from qsmith.runtime import release_policy as policy


def _zip_bytes(entries, *, compression=zipfile.ZIP_STORED):
    buffer = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with zipfile.ZipFile(buffer, "w", compression=compression) as archive:
            for name, payload in entries:
                info = zipfile.ZipInfo(name)
                info.compress_type = compression
                archive.writestr(info, payload)
    return buffer.getvalue()


def _write_zip(path, entries, *, compression=zipfile.ZIP_STORED):
    path.write_bytes(_zip_bytes(entries, compression=compression))
    return path


@pytest.mark.parametrize(
    "relative_path",
    [
        ".env",
        ".env.local",
        ".env.production",
        "service/.env",
        "service/development.env.local",
        "service/.env.example",
        ".ENV",
        "math.db",
        "math.db-wal",
        "math.db-shm",
        "math.db-journal",
        "math.db.backup",
        "math.db.sha256",
        "local.sqlite",
        "local.sqlite-wal",
        "local.sqlite-shm",
        "local.sqlite-journal",
        "local.sqlite.bak",
        "local.sqlite3",
        "local.sqlite3-wal",
        "local.sqlite3-shm",
        "local.sqlite3-journal",
        "local.sqlite3.backup",
        "server.log",
        "retry.failed_attempt",
        "paper.pdf",
        "export.zip",
        "export.tar",
        "export.tar.gz",
        "export.tgz",
        "export.7z",
        "qsmith/__pycache__/module.cpython-310.pyc",
        "qsmith/module.pyc",
        "static/uploads/user.png",
        "STATIC/Uploads/User.PNG",
        "data_backup/questions.json",
        "venv/pyvenv.cfg",
        ".venv/pyvenv.cfg",
        ".system_generated/local_token",
        "docs/plan.md",
        "tests/test_release.py",
        "scratch/notes.txt",
        "static/test_uploads/capture.png",
        ".pytest_cache/v/cache/nodeids",
        "nested/.DS_Store",
        "desktop/Program.cs",
        "desktop-runtime/../../escape.txt",
    ],
)
def test_sensitive_path_variants_are_rejected(relative_path):
    assert policy.is_sensitive_path(relative_path)
    assert policy.sensitive_path_reason(relative_path)
    assert policy.release_path_violation(relative_path)


@pytest.mark.parametrize(
    "relative_path",
    [
        "main.py",
        "qsmith/runtime/release_policy.py",
        "qsmith/resources/courses.json",
        "qsmith/resources/knowledge_prompt_profiles/conservative_classification.v1.txt",
        "templates/exam-zh/exam-zh.cls",
        "static/css/app.css",
        "static/lib/fonts/Inter-OFL.txt",
        "static/uploads/.gitkeep",
        "python/site-packages/certifi/cacert.pem",
        "python/site-packages/docx/templates/document.xml.rels",
        "python/python310.zip",
        "desktop-runtime/Microsoft.Web.WebView2.Core.dll",
        "QSmith Studio.exe",
        "QSmith Studio 覆盖升级说明.txt",
        ".gitkeep",
        ".rels",
    ],
)
def test_reviewed_release_paths_stay_allowed(relative_path):
    assert not policy.is_sensitive_path(relative_path)
    assert policy.release_path_violation(relative_path) is None


def test_upload_placeholder_requires_explicit_allowance():
    assert not policy.is_sensitive_path("static/uploads/.gitkeep")
    assert policy.is_sensitive_path(
        "static/uploads/.gitkeep", allow_upload_keep=False
    )
    assert policy.is_sensitive_path("static/uploads/sub/.gitkeep")


def test_only_reviewed_runtime_archive_is_allowed():
    assert policy.release_path_violation("python/python310.zip") is None
    assert policy.release_path_violation("python/PYTHON310.ZIP") is None
    assert policy.release_path_violation("python/other.zip") == "local export or archive"
    assert policy.release_path_violation("static/python/python310.zip") == "local export or archive"


def test_protected_data_paths_match_overlay_contract():
    assert ".env" in policy.PROTECTED_DATA_PATHS
    assert "static/uploads" in policy.PROTECTED_DATA_PATHS
    for protected in (
        ".env",
        ".env/anything",
        "qsmith.db",
        "qsmith.db-wal",
        "data_backup/snapshots/a.json",
        "static/uploads/user.png",
        "venv/bin/python",
        ".system_generated/server.log",
    ):
        assert policy.is_protected_data_path(protected)
    assert not policy.is_protected_data_path("main.py")
    assert not policy.is_protected_data_path("qsmith/resources/courses.json")
    assert policy.is_protected_data_path("static/uploads/.gitkeep")
    assert not policy.is_protected_data_path(
        "static/uploads/.gitkeep", allow_upload_keep=True
    )


@pytest.mark.parametrize(
    "value",
    [
        "",
        "/absolute.txt",
        "C:/drive.txt",
        "C:relative.txt",
        "a\\b.txt",
        "a//b.txt",
        "./a.txt",
        "a/./b.txt",
        "a/../b.txt",
        "../outside.txt",
        "a/",
        "a:b.txt",
        "a\x00b.txt",
        "a\nb.txt",
        "CON",
        "con.txt",
        "a ",
        "a.",
        "a /b",
        "a./b",
        "x" * (policy.MAX_ZIP_PATH_LENGTH + 1),
    ],
)
def test_validate_relative_path_rejects_unsafe_names(value):
    with pytest.raises(policy.ReleasePolicyError):
        policy.validate_relative_path(value)
    assert policy.sensitive_path_reason(value) == "unsafe path"


def test_validate_relative_path_accepts_canonical_posix_and_path_objects():
    assert policy.validate_relative_path("a/b.py").as_posix() == "a/b.py"
    assert policy.validate_relative_path(Path("a") / "b.py").as_posix() == "a/b.py"
    assert policy.validate_relative_path("QSmith Studio 覆盖升级说明.txt").as_posix() == "QSmith Studio 覆盖升级说明.txt"


def test_assert_unique_paths_rejects_duplicates_case_collisions_and_prefixes():
    assert policy.assert_unique_paths(["a.py", "b.py"]) == {"a.py", "b.py"}
    with pytest.raises(policy.ReleasePolicyError, match="duplicate"):
        policy.assert_unique_paths(["a.py", "a.py"])
    with pytest.raises(policy.ReleasePolicyError, match="case-insensitive"):
        policy.assert_unique_paths(["File.py", "file.py"])
    with pytest.raises(policy.ReleasePolicyError, match="file/directory"):
        policy.assert_unique_paths(["a", "a/b.py"])


def test_metadata_detects_symlinks_and_windows_junction_reparse_points():
    regular = SimpleNamespace(st_mode=stat.S_IFREG | 0o644, st_file_attributes=0x80)
    assert not policy.metadata_is_link_or_junction(regular)
    symlink = SimpleNamespace(st_mode=stat.S_IFLNK | 0o777)
    assert policy.metadata_is_link_or_junction(symlink)
    junction = SimpleNamespace(
        st_mode=stat.S_IFDIR,
        st_file_attributes=policy.FILE_ATTRIBUTE_REPARSE_POINT,
    )
    assert policy.metadata_is_link_or_junction(junction)
    mount = SimpleNamespace(
        st_mode=stat.S_IFDIR,
        st_reparse_tag=policy.IO_REPARSE_TAG_MOUNT_POINT,
    )
    assert policy.metadata_is_link_or_junction(mount)
    symlink_reparse = SimpleNamespace(
        st_mode=stat.S_IFDIR,
        st_reparse_tag=policy.IO_REPARSE_TAG_SYMLINK,
    )
    assert policy.metadata_is_link_or_junction(symlink_reparse)


def test_walk_and_path_checks_reject_actual_symlinks(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (root / "safe.txt").write_text("safe", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_file = outside / "secret.txt"
    outside_file.write_text("secret", encoding="utf-8")
    try:
        (root / "link.txt").symlink_to(outside_file)
        (root / "linked").symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlinks unavailable on this host: {exc}")
    assert policy.is_link_or_junction(root / "link.txt")
    assert policy.is_link_or_junction(root / "linked")
    with pytest.raises(policy.ReleasePolicyError):
        policy.assert_not_link_or_junction(root / "link.txt")
    with pytest.raises(policy.ReleasePolicyError):
        policy.assert_within_root(root, root / "link.txt")
    with pytest.raises(policy.ReleasePolicyError):
        policy.assert_within_root(root, root / "linked" / "secret.txt")
    with pytest.raises(policy.ReleasePolicyError):
        policy.walk_tree_files(root)
    assert not policy.path_has_local_parent(root, root / "linked" / "secret.txt")


def test_junction_crossing_is_rejected_without_symlink_privilege(
    tmp_path, monkeypatch
):
    root = tmp_path / "root"
    junction = root / "junction"
    (junction / "nested").mkdir(parents=True)
    (junction / "nested" / "file.txt").write_text("data", encoding="utf-8")
    real_lstat = os.lstat
    flagged = os.path.normcase(os.path.abspath(junction))

    def fake_lstat(path, *args, **kwargs):
        metadata = real_lstat(path, *args, **kwargs)
        if os.path.normcase(os.path.abspath(os.fspath(path))) == flagged:
            return SimpleNamespace(
                st_mode=metadata.st_mode,
                st_file_attributes=policy.FILE_ATTRIBUTE_REPARSE_POINT,
                st_reparse_tag=policy.IO_REPARSE_TAG_MOUNT_POINT,
            )
        return metadata

    monkeypatch.setattr(policy.os, "lstat", fake_lstat)
    with pytest.raises(policy.ReleasePolicyError):
        policy.assert_within_root(
            root, junction / "nested" / "file.txt", label="target"
        )
    with pytest.raises(policy.ReleasePolicyError):
        policy.walk_tree_files(root, label="tree")
    assert not policy.path_has_local_parent(root, junction / "nested" / "file.txt")


def test_assert_within_root_rejects_lexical_and_resolved_escapes(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    inside = root / "nested" / "new.txt"
    assert policy.assert_within_root(root, inside) == Path(
        os.path.abspath(inside)
    )
    with pytest.raises(policy.ReleasePolicyError):
        policy.assert_within_root(root, root / ".." / "outside.txt")
    outside = tmp_path / "outside.txt"
    with pytest.raises(policy.ReleasePolicyError):
        policy.assert_within_root(root, outside)


def test_iter_tree_entries_and_walk_helpers(tmp_path):
    root = tmp_path / "root"
    (root / "sub").mkdir(parents=True)
    (root / "sub" / "b.txt").write_text("b", encoding="utf-8")
    (root / "a.txt").write_text("a", encoding="utf-8")
    entries = list(policy.iter_tree_entries(root, label="test tree"))
    assert {(relative.as_posix(), is_dir) for relative, _, is_dir in entries} == {
        ("sub", True),
        ("sub/b.txt", False),
        ("a.txt", False),
    }
    assert [relative.as_posix() for relative, _ in policy.walk_tree_files(root)] == [
        "a.txt",
        "sub/b.txt",
    ]
    assert [
        relative.as_posix() for relative, _ in policy.walk_tree_directories(root)
    ] == ["sub"]


@pytest.mark.parametrize(
    "name",
    [
        "",
        "/absolute.txt",
        "C:/drive.txt",
        "a\\b.txt",
        "../escape.txt",
        "a/../b.txt",
        "./a.txt",
        "a//b.txt",
        "a:b.txt",
        "a\x00b.txt",
        "a\nb.txt",
        "a//",
        "CON",
        "a.",
    ],
)
def test_zip_member_name_validation_rejects_unsafe_names(name):
    with pytest.raises(policy.ReleasePolicyError):
        policy.validate_zip_member_name(name)


def test_zip_member_name_validation_returns_normalized_directory_flag():
    assert policy.validate_zip_member_name("dir/file.txt") == (
        "dir/file.txt",
        False,
    )
    assert policy.validate_zip_member_name("dir/") == ("dir", True)


@pytest.mark.parametrize(
    "entries",
    [
        [("../escape.txt", b"x")],
        [("/absolute.txt", b"x")],
        [("C:/drive.txt", b"x")],
        [("a:b.txt", b"x")],
        [("a//b.txt", b"x")],
        [("a/./b.txt", b"x")],
    ],
)
def test_zip_rejects_unsafe_member_paths(tmp_path, entries):
    archive = _write_zip(tmp_path / "unsafe.zip", entries)
    with pytest.raises(policy.ReleasePolicyError):
        policy.validate_zip_file(archive, label="unsafe archive")


def test_zip_rejects_symlink_and_special_entries(tmp_path):
    archive = tmp_path / "symlink.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        info = zipfile.ZipInfo("link")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        bundle.writestr(info, "target")
    with pytest.raises(policy.ReleasePolicyError, match="symbolic link"):
        policy.validate_zip_file(archive, label="symlink archive")

    special = tmp_path / "special.zip"
    with zipfile.ZipFile(special, "w") as bundle:
        info = zipfile.ZipInfo("pipe")
        info.create_system = 3
        info.external_attr = (stat.S_IFIFO | 0o600) << 16
        bundle.writestr(info, "data")
    with pytest.raises(policy.ReleasePolicyError, match="special file"):
        policy.validate_zip_file(special, label="special archive")


def test_zip_rejects_duplicate_and_case_colliding_members(tmp_path):
    duplicate = _write_zip(
        tmp_path / "duplicate.zip",
        [("same.txt", b"a"), ("same.txt", b"b")],
    )
    with pytest.raises(policy.ReleasePolicyError, match="duplicate"):
        policy.validate_zip_file(duplicate, label="duplicate archive")

    collision = _write_zip(
        tmp_path / "collision.zip",
        [("File.txt", b"a"), ("file.txt", b"b")],
    )
    with pytest.raises(policy.ReleasePolicyError, match="collision"):
        policy.validate_zip_file(collision, label="collision archive")


def test_zip_rejects_file_directory_prefix_conflicts(tmp_path):
    conflict = _write_zip(
        tmp_path / "prefix-conflict.zip",
        [("qsmith/module", b"file"), ("qsmith/module/child.py", b"child")],
    )
    with pytest.raises(policy.ReleasePolicyError, match="file/directory"):
        policy.validate_zip_file(conflict, label="prefix archive")

    directory_parent = _write_zip(
        tmp_path / "directory-parent.zip",
        [("qsmith/", b""), ("qsmith/module.py", b"pass\n")],
    )
    assert policy.validate_zip_file(
        directory_parent, label="directory archive"
    )


def test_zip_rejects_member_count_and_size_limits(tmp_path):
    archive = _write_zip(
        tmp_path / "limits.zip",
        [("a.txt", b"a"), ("b.txt", b"b"), ("c.txt", b"c")],
    )
    with pytest.raises(policy.ReleasePolicyError, match="too many"):
        policy.validate_zip_file(archive, label="limit archive", max_members=2)
    with pytest.raises(policy.ReleasePolicyError, match="single-file size"):
        policy.validate_zip_file(
            archive, label="limit archive", max_member_bytes=0
        )
    with pytest.raises(policy.ReleasePolicyError, match="total uncompressed"):
        policy.validate_zip_file(
            archive,
            label="limit archive",
            max_member_bytes=10,
            max_total_bytes=2,
        )


def test_zip_rejects_compression_bombs(tmp_path):
    payload = b"A" * 200_000
    archive = _write_zip(
        tmp_path / "bomb.zip",
        [("bomb.txt", payload)],
        compression=zipfile.ZIP_DEFLATED,
    )
    with pytest.raises(policy.ReleasePolicyError, match="compression ratio"):
        policy.validate_zip_file(
            archive,
            label="bomb archive",
            min_ratio_check_bytes=0,
            max_compression_ratio=2,
        )
    default_limit = _write_zip(
        tmp_path / "bomb-default.zip",
        [("bomb.txt", b"\x00" * (2 * 1024 * 1024))],
        compression=zipfile.ZIP_DEFLATED,
    )
    with pytest.raises(policy.ReleasePolicyError, match="compression ratio"):
        policy.validate_zip_file(
            default_limit,
            label="bomb archive",
        )


def test_zip_reject_sensitive_and_validate_crc(tmp_path):
    archive = _write_zip(
        tmp_path / "sensitive.zip", [(".env", b"SECRET=1")]
    )
    assert policy.validate_zip_file(archive, label="ok without flag")
    with pytest.raises(policy.ReleasePolicyError, match="forbidden member"):
        policy.validate_zip_file(
            archive, label="sensitive archive", reject_sensitive=True
        )

    corrupt = tmp_path / "corrupt.zip"
    corrupt.write_bytes(b"not a zip")
    with pytest.raises(policy.ReleasePolicyError, match="not a valid ZIP"):
        policy.validate_zip_file(corrupt, label="broken archive")
    crc_corrupt = tmp_path / "crc-corrupt.zip"
    payload = bytearray(
        _write_zip(
            tmp_path / "crc-source.zip", [("a.txt", b"hello world")]
        ).read_bytes()
    )
    payload[payload.index(b"hello world")] ^= 0xFF
    crc_corrupt.write_bytes(payload)
    with pytest.raises(policy.ReleasePolicyError):
        policy.validate_zip_file(crc_corrupt, label="crc archive")


def test_validate_zip_archive_alias_and_extract(tmp_path):
    archive = _write_zip(
        tmp_path / "ok.zip",
        [("dir/file.txt", b"verified"), ("dir/", b"")],
    )
    assert policy.validate_zip_archive(archive, label="alias archive")
    destination = tmp_path / "out"
    extracted = policy.extract_zip_file(archive, destination, label="extract")
    assert extracted == ["dir/file.txt"]
    assert (destination / "dir" / "file.txt").read_bytes() == b"verified"

    bad = _write_zip(tmp_path / "escape.zip", [("../escape.txt", b"bad")])
    with pytest.raises(policy.ReleasePolicyError):
        policy.extract_zip_file(bad, tmp_path / "bad-out")
    assert not (tmp_path / "escape.txt").exists()


def test_zip_uploads_directory_entry_is_allowed_but_files_are_not(tmp_path):
    directory_entry = _write_zip(
        tmp_path / "uploads-dir.zip",
        [
            ("static/uploads/", b""),
            ("static/uploads/.gitkeep", b""),
        ],
    )
    assert policy.validate_zip_file(
        directory_entry,
        label="uploads directory archive",
        reject_sensitive=True,
    )
    destination = tmp_path / "uploads-out"
    extracted = policy.extract_zip_file(
        directory_entry,
        destination,
        label="uploads directory archive",
        reject_sensitive=True,
    )
    assert extracted == ["static/uploads/.gitkeep"]
    assert (destination / "static" / "uploads" / ".gitkeep").is_file()

    upload_file = _write_zip(
        tmp_path / "uploads-file.zip",
        [("static/uploads/", b""), ("static/uploads/user.png", b"secret")],
    )
    with pytest.raises(policy.ReleasePolicyError, match="user uploads"):
        policy.validate_zip_file(
            upload_file,
            label="uploads file archive",
            reject_sensitive=True,
        )

    non_directory = _write_zip(
        tmp_path / "uploads-nondir.zip",
        [("static/uploads", b"not a directory")],
    )
    with pytest.raises(policy.ReleasePolicyError, match="user uploads"):
        policy.validate_zip_file(
            non_directory,
            label="uploads non-directory archive",
            reject_sensitive=True,
        )
