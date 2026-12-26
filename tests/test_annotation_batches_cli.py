"""Exercise the real annotation CLI in disposable source copies."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import textwrap

import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def cli(tmp_path):
    for directory in ("scripts", "qsmith"):
        shutil.copytree(
            ROOT / directory, tmp_path / directory,
            ignore=shutil.ignore_patterns(
                "__pycache__", "*.pyc", "*.db", ".env",
                "resources" if directory == "scripts" else "never-match",
            ),
        )
    environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
    environment.pop("PYTHONPATH", None)

    def python(source):
        result = subprocess.run(
            [sys.executable, "-B", "-c", textwrap.dedent(source)],
            cwd=tmp_path, env=environment, capture_output=True, timeout=60,
        )
        stdout = result.stdout.decode("utf-8")
        stderr = result.stderr.decode("utf-8")
        assert result.returncode == 0, stdout + stderr
        return stdout

    python(r'''
        from pathlib import Path
        from qsmith.paths import PROJECT_ROOT, DATABASE_FILE, DATA_BACKUP_DIR
        from qsmith.storage.database import Base, engine, SessionLocal, Question, KnowledgePoint
        from qsmith.storage.db_migrations import LATEST_SCHEMA_VERSION
        assert PROJECT_ROOT.resolve() == Path.cwd().resolve()
        assert DATABASE_FILE.resolve().is_relative_to(PROJECT_ROOT.resolve())
        assert DATA_BACKUP_DIR.resolve().is_relative_to(PROJECT_ROOT.resolve())
        Base.metadata.create_all(engine)
        with engine.begin() as connection:
            connection.exec_driver_sql(f'PRAGMA user_version={LATEST_SCHEMA_VERSION}')
        db = SessionLocal()
        db.add(KnowledgePoint(code='phys:cn_hs:mech:newton', course_id='cn_hs_physics',
                              name='Newton', original_name='Newton', source='qsmith'))
        db.add(Question(content='A block slides on a smooth plane.',
                        answer_markdown="Apply Newton's second law.",
                        review='Check the force direction.',
                        course_id='cn_hs_physics', subject='physics',
                        image_paths=['/static/uploads/fig.png']))
        db.add(Question(content='Missing image question.',
                        course_id='cn_hs_physics', subject='physics',
                        image_paths=['/static/uploads/missing.png']))
        db.add(Question(content='No teaching tags',
                        course_id='cn_hs_physics', subject='physics'))
        db.add(Question(content='Never processed',
                        course_id='cn_hs_physics', subject='physics'))
        db.commit(); db.close()
        Path('static/uploads').mkdir(parents=True)
        (Path('static/uploads') / 'fig.png').write_bytes(b'png-bytes')
        (Path('static/uploads') / 'missing.png').write_bytes(b'synthetic-placeholder')
    ''')

    def run(*arguments, expected=0):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "scripts.annotation_batches", *arguments],
            cwd=tmp_path, env=environment, capture_output=True, timeout=60,
        )
        result.stdout = result.stdout.decode("utf-8")
        result.stderr = result.stderr.decode("utf-8")
        assert result.returncode == expected, result.stdout + result.stderr
        return result

    run.python = python
    run.root = tmp_path
    return run


def _prepare_one(cli, question_id):
    result = json.loads(cli("prepare", "--ids", str(question_id), "--write", "--batch-id", "b1").stdout)
    assert result["committed"] is True and result["all_ok"] is True
    item = next(row for row in result["results"] if row["question_id"] == question_id)
    assert item["ok"] is True
    return item


def _proposal(cli, prepared, *, code="phys:cn_hs:mech:newton",
              quote="Newton's second law", content=None, empty=False):
    if empty:
        points, facets = [], []
    else:
        points = [{
            "code": code, "role": "main", "evidence_source": "answer_markdown",
            "evidence_quote": quote, "reason": "force law",
        }]
        facets = [{
            "facet_type": "condition", "content": content or "smooth plane",
            "evidence_source": "content", "evidence_quote": "smooth plane",
            "confidence": None,
        }]
    return {
        **{key: prepared[key] for key in (
            "question_id", "generation", "course_id", "source_fingerprint",
            "catalog_digest", "policy_version",
        )},
        "batch_id": "b1", "annotator_id": "annotator-a",
        "knowledge_points": points, "facets": facets,
    }


def _write_json(path, payload):
    Path(path).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _review(cli, proposal, reviewer_id="reviewer-b", status="approved"):
    proposal_path = cli.root / "proposal.json"
    _write_json(proposal_path, proposal)
    result = json.loads(cli(
        "review", "--proposal", str(proposal_path),
        "--reviewer-id", reviewer_id, "--status", status, "--note", "checked",
    ).stdout)
    review_path = cli.root / "review.json"
    _write_json(review_path, result)
    return result, review_path


def test_export_reports_unprocessed_catalog_and_missing_images(cli):
    (cli.root / "static/uploads/missing.png").unlink()
    result = json.loads(cli("export", "--course", "cn_hs_physics").stdout)
    assert result["total"] == 4
    by_id = {item["question_id"]: item for item in result["items"]}
    assert by_id[1]["annotation_status"] == "unprocessed"
    assert {row["path"] for row in by_id[1]["image_manifest"]} == {"static/uploads/fig.png"}
    assert all(row["sha256"] != "missing" for row in by_id[1]["image_manifest"])
    assert by_id[2]["image_manifest"][0]["sha256"] == "missing"
    catalog_codes = {row["code"] for row in result["catalog"]["cn_hs_physics"]}
    assert "phys:cn_hs:mech:newton" in catalog_codes
    (cli.root / "static/uploads/missing.png").write_bytes(b"synthetic-placeholder")


def test_prepare_dry_run_does_not_persist(cli):
    result = json.loads(cli("prepare", "--ids", "4").stdout)
    assert result["dry_run"] is True and result["committed"] is False
    assert result["results"][0]["state"] == "pending"
    verify = json.loads(cli("verify", "--ids", "4").stdout)
    assert verify["items"][0]["processed"] is False
    assert verify["items"][0]["annotation_status"] == "unprocessed"


def test_full_reviewed_pipeline_is_idempotent(cli):
    prepared = _prepare_one(cli, 1)
    assert prepared["state"] == "pending"
    proposal = _proposal(cli, prepared)
    proposal_path = cli.root / "proposal.json"
    _write_json(proposal_path, proposal)

    validation = json.loads(cli("validate", "--proposal", str(proposal_path)).stdout)
    assert validation["all_ok"] is True
    assert validation["results"][0]["missing_images"] == []

    review, review_path = _review(cli, proposal)
    assert len(review["proposal_digest"]) == 64
    assert review["status"] == "approved" and review["reviewer_id"] == "reviewer-b"
    applied = json.loads(cli(
        "apply", "--proposal", str(proposal_path), "--review", str(review_path), "--write",
    ).stdout)
    assert applied["committed"] is True and applied["all_ok"] is True
    assert applied["results"][0]["applied"] is True

    verify = json.loads(cli("verify", "--ids", "1").stdout)["items"][0]
    assert verify["processed"] is True and verify["annotation_status"] == "reviewed"
    assert len(verify["points"]) == 1 and len(verify["facets"]) == 1

    applied_again = json.loads(cli(
        "apply", "--proposal", str(proposal_path), "--review", str(review_path), "--write",
    ).stdout)
    assert applied_again["results"][0]["applied"] is False


def test_apply_rejects_bad_proposal_without_changing_db(cli):
    prepared = _prepare_one(cli, 1)
    proposal = _proposal(cli, prepared, quote="rough plane")
    proposal_path = cli.root / "bad-proposal.json"
    _write_json(proposal_path, proposal)
    review, review_path = _review(cli, proposal)
    result = cli(
        "apply", "--proposal", str(proposal_path), "--review", str(review_path), "--write",
        expected=2,
    )
    payload = json.loads(result.stdout)
    assert payload["all_ok"] is False and payload["committed"] is False
    assert payload["results"][0]["error"]["code"] == "invalid_quote"
    verify = json.loads(cli("verify", "--ids", "1").stdout)["items"][0]
    assert verify["annotation_status"] == "pending"
    assert verify["points"] == [] and verify["facets"] == []


def test_review_and_apply_reject_self_review_and_digest_mismatch(cli):
    prepared = _prepare_one(cli, 1)
    proposal = _proposal(cli, prepared)
    proposal_path = cli.root / "proposal.json"
    _write_json(proposal_path, proposal)
    self_review = cli(
        "review", "--proposal", str(proposal_path), "--reviewer-id", "annotator-a",
        expected=2,
    )
    assert "reviewer_id 不能与 annotator_id 相同" in self_review.stdout

    review, review_path = _review(cli, proposal)
    mutated = dict(proposal, facets=[{**proposal["facets"][0], "content": "changed"}])
    mutated_path = cli.root / "mutated.json"
    _write_json(mutated_path, mutated)
    result = cli(
        "apply", "--proposal", str(mutated_path), "--review", str(review_path), "--write",
        expected=2,
    )
    assert json.loads(result.stdout)["results"][0]["error"]["code"] == "proposal_changed"


def test_reviewed_empty_is_distinct_from_unprocessed(cli):
    prepared = _prepare_one(cli, 3)
    proposal = _proposal(cli, prepared, empty=True)
    proposal_path = cli.root / "empty-proposal.json"
    _write_json(proposal_path, proposal)
    review, review_path = _review(cli, proposal)
    result = json.loads(cli(
        "apply", "--proposal", str(proposal_path), "--review", str(review_path), "--write",
    ).stdout)
    assert result["committed"] is True
    verify = json.loads(cli("verify", "--ids", "3,4").stdout)["items"]
    empty = next(item for item in verify if item["question_id"] == 3)
    unprocessed = next(item for item in verify if item["question_id"] == 4)
    assert empty["processed"] is True and empty["reviewed_empty"] is True
    assert unprocessed["processed"] is False and unprocessed["reviewed_empty"] is False


def test_checkpoint_skips_already_applied_and_library_parity(cli):
    prepared = _prepare_one(cli, 1)
    proposal = _proposal(cli, prepared)
    proposal_path = cli.root / "proposal.json"
    _write_json(proposal_path, proposal)
    review, review_path = _review(cli, proposal)
    checkpoint = cli.root / "checkpoint.json"
    first = json.loads(cli(
        "apply", "--proposal", str(proposal_path), "--review", str(review_path),
        "--write", "--checkpoint", str(checkpoint),
    ).stdout)
    assert first["committed"] is True and first["results"][0]["applied"] is True
    second = json.loads(cli(
        "apply", "--proposal", str(proposal_path), "--review", str(review_path),
        "--write", "--checkpoint", str(checkpoint),
    ).stdout)
    assert second["results"][0]["skipped"] is True

    parity = json.loads(cli.python(r'''
        import json
        from sqlalchemy.orm import Session
        from qsmith.storage.database import engine
        from qsmith.questions.question_annotation_batch import export_pending
        with Session(engine) as db:
            export = export_pending(db, course_id="cn_hs_physics")
        print(json.dumps({"total": export["total"], "catalog_codes": sorted(export["catalog"]["cn_hs_physics"], key=lambda row: row["code"])}))
    '''))
    cli_export = json.loads(cli("export", "--course", "cn_hs_physics").stdout)
    assert parity["total"] == cli_export["total"]
    assert parity["catalog_codes"] == sorted(cli_export["catalog"]["cn_hs_physics"], key=lambda row: row["code"])


def test_external_review_pass_normalizes_and_preserves_chinese_note(cli):
    prepared = _prepare_one(cli, 1)
    proposal = _proposal(cli, prepared)
    proposal_path = cli.root / "proposal.json"
    _write_json(proposal_path, proposal)
    from qsmith.questions.question_annotations import proposal_digest
    external = {
        "question_id": proposal["question_id"],
        "generation": proposal["generation"],
        "proposal_digest": proposal_digest(proposal),
        "reviewer_id": "reviewer-b",
        "verdict": "pass",
        "note": "批注通过，中文备注保留",
    }
    review_path = cli.root / "external-review.json"
    _write_json(review_path, external)
    result = json.loads(cli(
        "apply", "--proposal", str(proposal_path), "--review", str(review_path), "--write",
    ).stdout)
    assert result["committed"] is True and result["results"][0]["applied"] is True
    verify = json.loads(cli("verify", "--ids", "1").stdout)["items"][0]
    assert verify["state"]["review_note"] == "批注通过，中文备注保留"
    assert verify["state"]["reviewer_id"] == "reviewer-b"


def test_external_review_missing_digest_is_rejected(cli):
    prepared = _prepare_one(cli, 1)
    proposal = _proposal(cli, prepared)
    proposal_path = cli.root / "proposal.json"
    _write_json(proposal_path, proposal)
    review_path = cli.root / "no-digest-review.json"
    _write_json(review_path, {
        "question_id": proposal["question_id"],
        "generation": proposal["generation"],
        "reviewer_id": "reviewer-b",
        "decision": "approved",
        "note": "missing digest",
    })
    result = cli(
        "apply", "--proposal", str(proposal_path), "--review", str(review_path), "--write",
        expected=2,
    )
    payload = json.loads(result.stdout)
    assert payload["status"] == "error"
    assert payload["error"]["code"] == "missing_proposal_digest"
    assert result.stderr.strip() == ""


def test_external_review_unknown_and_ambiguous_decisions_are_rejected(cli):
    prepared = _prepare_one(cli, 3)
    proposal = _proposal(cli, prepared, empty=True)
    proposal_path = cli.root / "proposal.json"
    _write_json(proposal_path, proposal)
    from qsmith.questions.question_annotations import proposal_digest
    digest = proposal_digest(proposal)
    for decision, code in (
        ("pass_with_issues", "invalid_review_decision"),
        ("maybe", "invalid_review_decision"),
    ):
        review_path = cli.root / "unknown-review.json"
        _write_json(review_path, {
            "question_id": proposal["question_id"],
            "generation": proposal["generation"],
            "proposal_digest": digest,
            "reviewer_id": "reviewer-b",
            "decision": decision,
        })
        payload = json.loads(cli(
            "apply", "--proposal", str(proposal_path),
            "--review", str(review_path), "--write", expected=2,
        ).stdout)
        assert payload["status"] == "error"
        assert payload["error"]["code"] == code

    review_path = cli.root / "ambiguous-review.json"
    _write_json(review_path, {
        "question_id": proposal["question_id"],
        "generation": proposal["generation"],
        "proposal_digest": digest,
        "reviewer_id": "reviewer-b",
        "decision": "approved",
        "status": "rejected",
    })
    payload = json.loads(cli(
        "apply", "--proposal", str(proposal_path),
        "--review", str(review_path), "--write", expected=2,
    ).stdout)
    assert payload["error"]["code"] == "ambiguous_review_decision"


def test_rejected_needs_fix_and_needs_evidence_block_writes(cli):
    prepared = _prepare_one(cli, 3)
    proposal = _proposal(cli, prepared, empty=True)
    proposal_path = cli.root / "proposal.json"
    _write_json(proposal_path, proposal)
    from qsmith.questions.question_annotations import proposal_digest
    digest = proposal_digest(proposal)
    for decision in ("rejected", "needs_fix", "needs_evidence"):
        review_path = cli.root / f"review-{decision}.json"
        _write_json(review_path, {
            "question_id": proposal["question_id"],
            "generation": proposal["generation"],
            "proposal_digest": digest,
            "reviewer_id": "reviewer-b",
            "decision": decision,
            "note": "阻止写入",
        })
        payload = json.loads(cli(
            "apply", "--proposal", str(proposal_path),
            "--review", str(review_path), "--write", expected=2,
        ).stdout)
        assert payload["all_ok"] is False
        assert payload["results"][0]["error"]["code"] == "review_not_approved"
    verify = json.loads(cli("verify", "--ids", "3").stdout)["items"][0]
    assert verify["annotation_status"] == "pending"
    assert verify["points"] == [] and verify["facets"] == []


def test_course_and_identity_mismatch_block_writes(cli):
    prepared = _prepare_one(cli, 1)
    proposal = _proposal(cli, prepared)
    proposal_path = cli.root / "proposal.json"

    course_mismatch = dict(proposal, course_id="cn_hs_math")
    _write_json(proposal_path, course_mismatch)
    review, review_path = _review(cli, course_mismatch)
    payload = json.loads(cli(
        "apply", "--proposal", str(proposal_path), "--review", str(review_path), "--write",
        expected=2,
    ).stdout)
    assert payload["results"][0]["error"]["code"] == "course_mismatch"

    missing_id = dict(proposal, question_id=999)
    _write_json(proposal_path, missing_id)
    review, review_path = _review(cli, missing_id)
    payload = json.loads(cli(
        "apply", "--proposal", str(proposal_path), "--review", str(review_path), "--write",
        expected=2,
    ).stdout)
    assert payload["results"][0]["error"]["code"] == "question_not_found"

    verify = json.loads(cli("verify", "--ids", "1").stdout)["items"][0]
    assert verify["annotation_status"] == "pending"


def test_batch_mixed_decisions_and_notes_roll_back_on_block(cli):
    prepared_one = _prepare_one(cli, 1)
    prepared_three = _prepare_one(cli, 3)
    proposal_one = _proposal(cli, prepared_one)
    proposal_three = _proposal(cli, prepared_three, empty=True)
    proposals = [proposal_one, proposal_three]
    from qsmith.questions.question_annotations import proposal_digest
    reviews = [
        {
            "question_id": proposal_one["question_id"],
            "generation": proposal_one["generation"],
            "proposal_digest": proposal_digest(proposal_one),
            "reviewer_id": "reviewer-b",
            "decision": "pass",
            "note": "中文通过备注",
        },
        {
            "question_id": proposal_three["question_id"],
            "generation": proposal_three["generation"],
            "proposal_digest": proposal_digest(proposal_three),
            "reviewer_id": "reviewer-b",
            "decision": "needs_fix",
            "note": "中文需修改备注",
        },
    ]
    proposal_path = cli.root / "batch-proposals.json"
    review_path = cli.root / "batch-reviews.json"
    _write_json(proposal_path, proposals)
    _write_json(review_path, reviews)
    payload = json.loads(cli(
        "apply", "--proposal", str(proposal_path), "--review", str(review_path),
        "--write", expected=2,
    ).stdout)
    assert payload["all_ok"] is False and payload["committed"] is False
    assert payload["results"][0]["ok"] is True
    assert payload["results"][1]["error"]["code"] == "review_not_approved"
    verify = {item["question_id"]: item for item in json.loads(
        cli("verify", "--ids", "1,3").stdout
    )["items"]}
    assert verify[1]["annotation_status"] == "pending"
    assert verify[3]["annotation_status"] == "pending"


def test_invalid_top_level_cli_json_reports_json_error(cli):
    proposal_path = cli.root / "scalar-proposal.json"
    Path(proposal_path).write_text('"hello"', encoding="utf-8")
    review_path = cli.root / "empty-review.json"
    _write_json(review_path, [])
    result = cli(
        "apply", "--proposal", str(proposal_path), "--review", str(review_path),
        expected=2,
    )
    payload = json.loads(result.stdout)
    assert payload["status"] == "error"
    assert "顶层必须是 JSON 对象或数组" in payload["error"]["message"]
    assert result.stderr.strip() == ""


def test_checkpoint_non_dict_reports_json_error(cli):
    prepared = _prepare_one(cli, 1)
    proposal = _proposal(cli, prepared)
    proposal_path = cli.root / "proposal.json"
    _write_json(proposal_path, proposal)
    review, review_path = _review(cli, proposal)
    checkpoint = cli.root / "bad-checkpoint.json"
    Path(checkpoint).write_text("[1, 2]", encoding="utf-8")
    result = cli(
        "apply", "--proposal", str(proposal_path), "--review", str(review_path),
        "--write", "--checkpoint", str(checkpoint), expected=2,
    )
    payload = json.loads(result.stdout)
    assert payload["status"] == "error"
    assert "checkpoint 顶层必须是 JSON 对象" in payload["error"]["message"]
    assert result.stderr.strip() == ""


def test_assemble_raw_binds_digest_and_applies_approved(cli):
    raw = [{
        "question_id": 1, "course_id": "cn_hs_physics", "annotator_id": "annotator-a",
        "state": "pending", "note": "discard me",
        "knowledge_points": [{
            "code": "phys:cn_hs:mech:newton", "role": "main",
            "evidence_source": "answer_markdown", "evidence_quote": "Newton's second law",
            "reason": "force law",
        }],
        "facets": [],
    }]
    raw_path = cli.root / "raw.json"
    _write_json(raw_path, raw)
    manifest_path = cli.root / "manifest.json"
    _write_json(manifest_path, [{
        "question_id": 1, "reviewer_id": "reviewer-b", "status": "pass", "note": "checked",
    }])
    result = json.loads(cli(
        "assemble", "--raw", str(raw_path), "--manifest", str(manifest_path),
        "--batch-id", "b1", "--write",
    ).stdout)
    assert result["committed"] is True and result["all_ok"] is True
    assert result["results"][0]["applied"] is True
    verify = json.loads(cli("verify", "--ids", "1").stdout)["items"][0]
    assert verify["annotation_status"] == "reviewed"
    assert len(verify["state"]["proposal_digest"]) == 64
    assert verify["state"]["reviewer_id"] == "reviewer-b"


def test_assemble_non_approved_blocks_all_writes(cli):
    raw = [
        {
            "question_id": 1, "course_id": "cn_hs_physics", "annotator_id": "annotator-a",
            "state": "pending", "note": "discard",
            "knowledge_points": [{
                "code": "phys:cn_hs:mech:newton", "role": "main",
                "evidence_source": "answer_markdown", "evidence_quote": "Newton's second law",
                "reason": "force law",
            }],
            "facets": [],
        },
        {
            "question_id": 3, "course_id": "cn_hs_physics", "annotator_id": "annotator-a",
            "state": "pending", "note": "discard",
            "knowledge_points": [], "facets": [],
        },
    ]
    raw_path = cli.root / "raw.json"
    _write_json(raw_path, raw)
    manifest_path = cli.root / "manifest.json"
    _write_json(manifest_path, [
        {"question_id": 1, "reviewer_id": "reviewer-b", "status": "approved", "note": "ok"},
        {"question_id": 3, "reviewer_id": "reviewer-b", "status": "needs_fix", "note": "fix"},
    ])
    result = cli(
        "assemble", "--raw", str(raw_path), "--manifest", str(manifest_path), "--write",
        expected=2,
    )
    payload = json.loads(result.stdout)
    assert payload["status"] == "error"
    assert payload["error"]["code"] == "review_not_approved"
    verify = {item["question_id"]: item for item in json.loads(
        cli("verify", "--ids", "1,3").stdout
    )["items"]}
    assert verify[1]["annotation_status"] == "unprocessed"
    assert verify[3]["annotation_status"] == "unprocessed"


def test_assemble_manifest_requires_one_explicit_known_decision(cli):
    raw = [{
        "question_id": 1, "course_id": "cn_hs_physics", "annotator_id": "annotator-a",
        "state": "pending", "note": "discard",
        "knowledge_points": [{
            "code": "phys:cn_hs:mech:newton", "role": "main",
            "evidence_source": "answer_markdown", "evidence_quote": "Newton's second law",
            "reason": "force law",
        }],
        "facets": [],
    }]
    raw_path = cli.root / "raw.json"
    manifest_path = cli.root / "manifest.json"
    _write_json(raw_path, raw)

    cases = (
        ({"question_id": 1, "reviewer_id": "reviewer-b"}, "ambiguous_review_decision"),
        ({
            "question_id": 1, "reviewer_id": "reviewer-b",
            "status": "approved", "decision": "approved",
        }, "ambiguous_review_decision"),
        ({
            "question_id": 1, "reviewer_id": "reviewer-b", "decision": "maybe",
        }, "invalid_review_decision"),
    )
    for manifest, code in cases:
        _write_json(manifest_path, [manifest])
        payload = json.loads(cli(
            "assemble", "--raw", str(raw_path), "--manifest", str(manifest_path),
            "--batch-id", "b1", "--write", expected=2,
        ).stdout)
        assert payload["status"] == "error"
        assert payload["error"]["code"] == code

    verify = json.loads(cli("verify", "--ids", "1").stdout)["items"][0]
    assert verify["annotation_status"] == "unprocessed"


def _rubric(**changes):
    return {
        "reasoning_depth": 2, "calc_load": 1, "synthesis_span": 1,
        "condition_opacity": 0, "basis": "with_answer", **changes,
    }


def _write_arguments(cli, command):
    if command == "prepare":
        return ["prepare", "--ids", "4", "--write"]
    empty = cli.root / "empty.json"
    _write_json(empty, [])
    if command == "apply":
        return ["apply", "--proposal", str(empty), "--review", str(empty), "--write"]
    return ["assemble", "--raw", str(empty), "--reviewer-id", "reviewer-b", "--write"]


@pytest.mark.parametrize("command", ["prepare", "apply", "assemble"])
@pytest.mark.parametrize("failure", ["lock", "backup", "verify"])
def test_every_write_command_fails_closed_before_opening_session(cli, command, failure):
    arguments = _write_arguments(cli, command)
    payload = json.loads(cli.python(f'''
        import hashlib
        import json
        from pathlib import Path
        from scripts import annotation_batches as batches
        from qsmith.paths import DATABASE_FILE
        before = hashlib.sha256(DATABASE_FILE.read_bytes()).hexdigest()
        events = []
        failure = {failure!r}
        class HeldLock:
            def __enter__(self):
                events.append('held')
                return self
            def __exit__(self, *args):
                events.append('released')
        def acquire():
            events.append('lock')
            if failure == 'lock':
                raise RuntimeError('injected lock failure')
            return HeldLock()
        def backup(**kwargs):
            events.append('backup')
            assert kwargs == {{'retention': None}}
            if failure == 'backup':
                raise RuntimeError('injected backup failure')
            return Path('synthetic.zip')
        def verify(path):
            events.append('verify')
            assert path == Path('synthetic.zip')
            raise RuntimeError('injected verify failure')
        def forbidden_session():
            raise AssertionError('session opened before safety checks completed')
        batches.acquire_runtime_lock = acquire
        batches.create_full_backup = backup
        batches.verify_full_backup = verify
        batches.SessionLocal = forbidden_session
        from contextlib import redirect_stdout
        import io
        output = io.StringIO()
        with redirect_stdout(output):
            code = batches.main({arguments!r})
        assert code == 2
        error = json.loads(output.getvalue())
        assert 'injected ' + failure + ' failure' in error['error']['message']
        assert hashlib.sha256(DATABASE_FILE.read_bytes()).hexdigest() == before
        print(json.dumps({{'events': events, 'code': code}}))
    '''))
    expected = ["lock"]
    if failure != "lock":
        expected += ["held", "backup"]
        if failure == "verify":
            expected += ["verify"]
        expected += ["released"]
    assert payload["events"] == expected
    verify = json.loads(cli("verify", "--ids", "4").stdout)["items"][0]
    assert verify["processed"] is False


@pytest.mark.parametrize("command", ["prepare", "apply", "assemble"])
def test_real_runtime_lock_blocks_every_write_command(cli, command):
    arguments = _write_arguments(cli, command)
    payload = json.loads(cli.python(f'''
        import hashlib
        import json
        import subprocess
        import sys
        from qsmith.paths import DATABASE_FILE, FULL_BACKUP_DIR
        from qsmith.storage.backup import acquire_runtime_lock
        before = hashlib.sha256(DATABASE_FILE.read_bytes()).hexdigest()
        with acquire_runtime_lock():
            result = subprocess.run(
                [sys.executable, '-B', '-m', 'scripts.annotation_batches', *{arguments!r}],
                capture_output=True, timeout=30,
            )
        assert result.returncode == 2
        payload = json.loads(result.stdout.decode('utf-8'))
        assert payload['error']['type'] == 'RuntimeLockError'
        assert hashlib.sha256(DATABASE_FILE.read_bytes()).hexdigest() == before
        assert not list(FULL_BACKUP_DIR.glob('*.zip'))
        with acquire_runtime_lock():
            pass
        print(json.dumps(payload))
    '''))
    assert payload["status"] == "error"


@pytest.mark.parametrize("command", ["prepare", "apply", "assemble"])
def test_dry_runs_need_neither_runtime_lock_nor_backup(cli, command):
    arguments = [argument for argument in _write_arguments(cli, command) if argument != "--write"]
    result = cli.python(f'''
        from scripts import annotation_batches as batches
        from qsmith.storage.backup import acquire_runtime_lock
        from qsmith.paths import FULL_BACKUP_DIR
        def forbidden(*args, **kwargs):
            raise AssertionError('dry-run called write protection')
        batches.acquire_runtime_lock = forbidden
        batches.create_full_backup = forbidden
        batches.verify_full_backup = forbidden
        with acquire_runtime_lock():
            assert batches.main({arguments!r}) == 0
        assert not list(FULL_BACKUP_DIR.glob('*.zip'))
    ''')
    assert json.loads(result)["committed"] is False
    verify = json.loads(cli("verify", "--ids", "4").stdout)["items"][0]
    assert verify["processed"] is False


def test_missing_asset_blocks_full_backup_and_prepare_write(cli):
    (cli.root / "static/uploads/missing.png").unlink()
    result = json.loads(cli("prepare", "--ids", "4", "--write", expected=2).stdout)
    assert result["status"] == "error"
    verify = json.loads(cli("verify", "--ids", "4").stdout)["items"][0]
    assert verify["processed"] is False
    cli.python('''
        from qsmith.paths import FULL_BACKUP_DIR
        from qsmith.storage.backup import acquire_runtime_lock
        assert not list(FULL_BACKUP_DIR.glob('*.zip'))
        with acquire_runtime_lock():
            pass
    ''')


def test_prepare_write_retains_verified_snapshot_of_pre_write_database(cli):
    _prepare_one(cli, 4)
    payload = json.loads(cli.python('''
        import json
        import sqlite3
        from qsmith.paths import DATABASE_FILE, FULL_BACKUP_DIR
        from qsmith.storage.backup import verify_full_backup
        archives = list(FULL_BACKUP_DIR.glob('*.zip'))
        assert len(archives) == 1
        manifest = verify_full_backup(archives[0])
        assert manifest['database']['row_counts']['question_annotation_states'] == 0
        db = sqlite3.connect(DATABASE_FILE)
        try:
            assert db.execute('SELECT COUNT(*) FROM question_annotation_states').fetchone()[0] == 1
        finally:
            db.close()
        print(json.dumps({'verified': True}))
    '''))
    assert payload["verified"] is True


def test_runtime_lock_is_held_through_handler_and_released_afterwards(cli):
    cli.python('''
        from scripts import annotation_batches as batches
        from qsmith.storage.backup import acquire_runtime_lock, RuntimeLockError
        checked = []
        real_verify = batches.verify_full_backup
        def verify(archive):
            result = real_verify(archive)
            checked.append('verified')
            return result
        def handler(args):
            assert checked == ['verified']
            try:
                acquire_runtime_lock()
            except RuntimeLockError:
                checked.append('locked')
            else:
                raise AssertionError('runtime lock released before handler completed')
            return 0
        batches.verify_full_backup = verify
        batches._run_prepare = handler
        assert batches.main(['prepare', '--ids', '4', '--write']) == 0
        assert checked == ['verified', 'locked']
        with acquire_runtime_lock():
            pass
    ''')


def test_cli_rubric_pipeline_persists_profile_and_rejects_tampered_basis(cli):
    prepared = _prepare_one(cli, 1)
    proposal = {**_proposal(cli, prepared), "complexity_rubric": _rubric()}
    _, review_path = _review(cli, proposal)
    proposal_path = cli.root / "proposal.json"
    _write_json(proposal_path, {**proposal, "complexity_rubric": _rubric(basis="stem_only")})
    result = json.loads(cli(
        "apply", "--proposal", str(proposal_path), "--review", str(review_path), "--write", expected=2,
    ).stdout)
    assert result["results"][0]["error"]["code"] == "proposal_changed"
    _write_json(proposal_path, proposal)
    result = json.loads(cli(
        "apply", "--proposal", str(proposal_path), "--review", str(review_path), "--write",
    ).stdout)
    assert result["committed"] is True
    payload = json.loads(cli.python('''
        import json
        from qsmith.storage.database import SessionLocal, Question, QuestionDerivedProfile
        with SessionLocal() as db:
            question = db.get(Question, 1)
            profile = db.get(QuestionDerivedProfile, 1)
            assert (question.complexity_tier, question.complexity_source) == (3, 'rubric_ai')
            assert (profile.effective_tier, profile.effective_tier_source) == (3, 'rubric_ai')
            print(json.dumps(question.complexity_rubric))
    '''))
    assert payload == _rubric()


def test_cli_assemble_rubric_preserves_manual_complexity_and_rolls_back_bad_batch(cli):
    cli.python('''
        from qsmith.storage.database import SessionLocal, Question
        with SessionLocal() as db:
            question = db.get(Question, 1)
            question.complexity_tier = 1
            question.complexity_source = 'manual'
            db.commit()
    ''')
    raw = [
        {"question_id": 1, "annotator_id": "annotator-a", "complexity_rubric": _rubric()},
        {"question_id": 3, "annotator_id": "annotator-a", "complexity_rubric": {}},
    ]
    raw_path = cli.root / "rubric-raw.json"
    _write_json(raw_path, raw)
    result = json.loads(cli(
        "assemble", "--raw", str(raw_path), "--reviewer-id", "reviewer-b",
        "--batch-id", "b", "--write", expected=2,
    ).stdout)
    assert result["error"]["code"] == "invalid_complexity_rubric"
    verify = json.loads(cli("verify", "--ids", "1,3").stdout)["items"]
    assert all(item["processed"] is False for item in verify)
    raw[1]["complexity_rubric"] = _rubric()
    _write_json(raw_path, raw)
    result = json.loads(cli(
        "assemble", "--raw", str(raw_path), "--reviewer-id", "reviewer-b", "--batch-id", "b", "--write",
    ).stdout)
    assert result["committed"] is True
    cli.python('''
        from qsmith.storage.database import SessionLocal, Question, QuestionDerivedProfile
        with SessionLocal() as db:
            manual = db.get(Question, 1)
            assert (manual.complexity_tier, manual.complexity_source, manual.complexity_rubric) == (1, 'manual', {})
            assert db.get(QuestionDerivedProfile, 1).effective_tier_source == 'manual'
            assert db.get(Question, 3).complexity_source == 'rubric_ai'
            assert db.get(QuestionDerivedProfile, 3).effective_tier == 3
    ''')
