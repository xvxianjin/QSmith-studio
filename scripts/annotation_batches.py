#!/usr/bin/env python3
"""Offline teaching-annotation batch CLI.

Commands mirror the reviewed workflow:
  export    read-only snapshot of questions awaiting annotation
  prepare   compute and persist revision guards (dry-run by default)
  validate  check a proposal against course, codes, quotes and facet enums
  review    bind an independent reviewer identity to a proposal digest
  apply     apply reviewed proposals through the service (dry-run by default)
  assemble  assemble raw annotator output plus a review manifest, then apply
  verify    read persisted state and relations back

Mutating commands never commit on failure; use --write to commit a successful
batch. Every --write command first holds the server's runtime lock, creates a
full backup and verifies it before opening a session. Close the server before
offline writes. Missing assets or lock/backup failures block all writes. Safety
backups use the standard snapshot directory and are retained without pruning.
Dry-runs acquire no runtime lock and create no backup. Every command prints
UTF-8 JSON to stdout.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import sys

from qsmith.storage.database import SessionLocal
from qsmith.storage.backup import (
    acquire_runtime_lock, create_full_backup, verify_full_backup,
)
from qsmith.questions.question_annotations import DECISION_ALIASES, proposal_digest
from qsmith.questions.question_annotation_batch import (
    apply_proposals, assemble_proposals, bind_review, bind_reviews, build_review,
    export_pending, load_checkpoint, load_json_file, load_proposal_reviews,
    prepare_questions, save_checkpoint, validate_proposal, verify_questions,
)


def _emit(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))


def _error(message: str) -> dict:
    return {"status": "error", "error": {"type": "ValueError", "message": message}}


@contextmanager
def _write_safety(args):
    """Hold the shared lock through backup, transaction and checkpoint writes."""
    if not getattr(args, "write", False):
        yield
        return
    with acquire_runtime_lock():
        archive = create_full_backup(retention=None)
        verify_full_backup(archive)
        yield


def _as_list(value):
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        return [value]
    raise ValueError("顶层必须是 JSON 对象或数组")


def _collect_ids(db, args) -> list[int]:
    if getattr(args, "ids", None):
        return [int(part) for part in args.ids.split(",") if part.strip()]
    if getattr(args, "batch", None):
        data = load_json_file(args.batch)
        if not isinstance(data, dict) or "items" not in data:
            raise ValueError("batch 文件缺少 items 数组")
        return [int(item["question_id"]) for item in data["items"]]
    if getattr(args, "course", None):
        return [item["question_id"] for item in export_pending(
            db, course_id=args.course, limit=args.limit,
        )["items"]]
    return []


def _run_export(args):
    db = SessionLocal()
    try:
        payload = export_pending(
            db, course_id=args.course, limit=args.limit, batch_id=args.batch_id,
        )
    finally:
        db.close()
    if args.out:
        Path(args.out).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8",
        )
        _emit({"status": "ok", "out": args.out, "total": payload["total"]})
    else:
        _emit(payload)
    return 0


def _run_prepare(args):
    db = SessionLocal()
    try:
        ids = _collect_ids(db, args)
        if not ids:
            return _emit(_error("未找到待标注题目")), 2
        results, all_ok = prepare_questions(db, ids, batch_id=args.batch_id)
        committed = False
        if args.write and all_ok:
            db.commit()
            committed = True
        else:
            db.rollback()
        _emit({
            "dry_run": not args.write, "committed": committed,
            "all_ok": all_ok, "batch_id": args.batch_id or "",
            "results": results,
        })
        return 0 if all_ok else 2
    finally:
        db.close()


def _run_validate(args):
    proposals = _as_list(load_json_file(args.proposal))
    db = SessionLocal()
    try:
        results = [validate_proposal(db, proposal) for proposal in proposals]
    finally:
        db.close()
    all_ok = all(result["ok"] for result in results)
    _emit({"all_ok": all_ok, "results": results})
    return 0 if all_ok else 2


def _run_review(args):
    raw = load_json_file(args.proposal)
    single = not isinstance(raw, list)
    proposals = _as_list(raw)
    reviews = []
    for proposal in proposals:
        if not isinstance(proposal, dict):
            raise ValueError("proposal 必须是 JSON 对象")
        if args.reviewer_id.strip() == str(proposal.get("annotator_id", "")).strip():
            raise ValueError("reviewer_id 不能与 annotator_id 相同")
        decision = DECISION_ALIASES.get(args.status.strip().lower())
        if decision is None:
            raise ValueError("无法识别的审核决策值，仅接受 approved/pass/rejected/needs_fix/needs_evidence")
        reviews.append(build_review(
            proposal, reviewer_id=args.reviewer_id, note=args.note, status=decision,
        ))
    payload = reviews[0] if single else reviews
    if args.out:
        Path(args.out).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8",
        )
        _emit({"status": "ok", "out": args.out, "count": len(reviews)})
    else:
        _emit(payload)
    return 0


def _run_apply(args):
    pairs = load_proposal_reviews(args.proposal, args.review)
    checkpoint = load_checkpoint(args.checkpoint) if args.checkpoint else {}
    to_process = []
    skipped = []
    for proposal, review in pairs:
        key = str(proposal.get("question_id"))
        done = checkpoint.get(key)
        if done and done.get("proposal_digest") == proposal_digest(proposal) and done.get("done"):
            skipped.append({"question_id": proposal.get("question_id"), "ok": True, "skipped": True})
            continue
        to_process.append((proposal, review))

    db = SessionLocal()
    try:
        results, all_ok = apply_proposals(db, to_process)
        committed = False
        if args.write and all_ok:
            db.commit()
            committed = True
            if args.checkpoint:
                for result in results:
                    if result.get("ok"):
                        checkpoint[str(result["question_id"])] = {
                            "proposal_digest": result["proposal_digest"],
                            "state": result["state"],
                            "done": True,
                        }
                save_checkpoint(args.checkpoint, checkpoint)
        else:
            db.rollback()
        _emit({
            "dry_run": not args.write, "committed": committed,
            "all_ok": all_ok, "results": [*skipped, *results],
        })
        return 0 if all_ok else 2
    finally:
        db.close()


def _run_assemble(args):
    raw_rows = _as_list(load_json_file(args.raw))
    manifest = _as_list(load_json_file(args.manifest)) if args.manifest else None
    db = SessionLocal()
    try:
        proposals = assemble_proposals(db, raw_rows, batch_id=args.batch_id)
        if manifest is None:
            reviews = [
                bind_review(proposal, reviewer_id=args.reviewer_id, note=args.note, status=args.status)
                for proposal in proposals
            ]
        else:
            reviews = bind_reviews(proposals, manifest)
        results, all_ok = apply_proposals(db, list(zip(proposals, reviews)))
        committed = False
        if args.write and all_ok:
            db.commit()
            committed = True
        else:
            db.rollback()
        _emit({
            "dry_run": not args.write, "committed": committed,
            "all_ok": all_ok, "results": results,
        })
        return 0 if all_ok else 2
    finally:
        db.close()


def _run_verify(args):
    db = SessionLocal()
    try:
        ids = _collect_ids(db, args)
        if not ids:
            return _emit(_error("未找到待核验题目")), 2
        items = verify_questions(db, ids)
    finally:
        db.close()
    _emit({"items": items})
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="python -m scripts.annotation_batches",
        description="离线教学标注批处理。--write 须先关闭服务，并通过运行锁、完整备份及复验。",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    export = sub.add_parser("export", help="导出待标注题快照")
    export.add_argument("--course")
    export.add_argument("--batch-id", default="")
    export.add_argument("--limit", type=int)
    export.add_argument("--out")

    prepare = sub.add_parser("prepare", help="准备 generation/fingerprint/digest")
    selection = prepare.add_mutually_exclusive_group()
    selection.add_argument("--ids")
    selection.add_argument("--batch")
    selection.add_argument("--course")
    prepare.add_argument("--batch-id", default="")
    prepare.add_argument("--limit", type=int)
    prepare.add_argument("--write", action="store_true", help="实际写入并提交，默认 dry-run")

    validate = sub.add_parser("validate", help="校验提案")
    validate.add_argument("--proposal", required=True)

    review = sub.add_parser("review", help="独立 reviewer 输出 review")
    review.add_argument("--proposal", required=True)
    review.add_argument("--reviewer-id", required=True)
    review.add_argument("--note", default="")
    review.add_argument(
        "--status",
        choices=("approved", "pass", "rejected", "needs_fix", "needs_evidence"),
        default="approved",
    )
    review.add_argument("--out")

    apply_parser = sub.add_parser("apply", help="应用已审核提案")
    apply_parser.add_argument("--proposal", required=True)
    apply_parser.add_argument("--review", required=True)
    apply_parser.add_argument("--write", action="store_true", help="实际写入并提交，默认 dry-run")
    apply_parser.add_argument("--checkpoint")

    assemble_parser = sub.add_parser("assemble", help="从 raw 输出与 review manifest 组装并应用")
    assemble_parser.add_argument("--raw", required=True)
    assemble_group = assemble_parser.add_mutually_exclusive_group(required=True)
    assemble_group.add_argument("--manifest")
    assemble_group.add_argument("--reviewer-id")
    assemble_parser.add_argument("--note", default="")
    assemble_parser.add_argument(
        "--status",
        choices=("approved", "pass", "rejected", "needs_fix", "needs_evidence"),
        default="approved",
    )
    assemble_parser.add_argument("--batch-id", default="")
    assemble_parser.add_argument("--write", action="store_true", help="实际写入并提交，默认 dry-run")

    verify = sub.add_parser("verify", help="回读验证")
    verify_selection = verify.add_mutually_exclusive_group()
    verify_selection.add_argument("--ids")
    verify_selection.add_argument("--batch")
    verify.add_argument("--course")
    verify.add_argument("--limit", type=int)
    return parser


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="strict")
    parser = build_parser()
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    try:
        handlers = {
            "export": _run_export,
            "prepare": _run_prepare,
            "validate": _run_validate,
            "review": _run_review,
            "apply": _run_apply,
            "assemble": _run_assemble,
            "verify": _run_verify,
        }
        with _write_safety(args):
            result = handlers[args.command](args)
        if isinstance(result, tuple):
            payload, code = result
            if payload is not None:
                _emit(payload)
            return code
        return result
    except (ValueError, OSError, RuntimeError) as exc:
        payload = {"type": type(exc).__name__, "message": str(exc)}
        if hasattr(exc, "code"):
            payload["code"] = exc.code
        _emit({"status": "error", "error": payload})
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
