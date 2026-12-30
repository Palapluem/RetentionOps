"""Run the synthetic demo explicitly; no training occurs when the API starts."""

import argparse
import json
import re
import sqlite3
import sys
from datetime import date
from pathlib import Path

from .data import DEFAULT_AS_OF, SEED, sha256_file
from .events import (
    check_activity_delivery,
    check_source_delivery,
    generate_events,
    ingest_event_source,
    inspect_inputs,
    producer_receipt,
)
from .recovery import list_releases, restore_release
from .runs import complete_source_stage, tracked_run


class _LineageParser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's default errors include rejected values and unrecognized tokens.
        self.exit(
            2,
            "Usage: check-lineage --model-version VERSION [--root ROOT] "
            "[--source-receipt FILE | --activity-receipt FILE]. Use each option once.\n",
        )


class _ScopeValue(argparse.Action):
    """Detect ambiguous scopes without changing other commands' defaults."""

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            namespace.repeated_scope = True
        setattr(namespace, self.dest, values)


def _iso_date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError("Use a valid YYYY-MM-DD date") from None


def _day(text: str) -> date:
    day = _iso_date(text)
    if day.isoformat() != text:
        raise argparse.ArgumentTypeError("Use YYYY-MM-DD")
    return day


def _record_quality(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    from .quality_log import append_review
    from .record_quality import observe_quality

    if args.no_delivery:
        if args.as_of is not None or args.source_receipt is not None:
            parser.error("Absence cannot include --source-receipt or --as-of")
    elif not args.source_receipt or not args.as_of:
        parser.error("record-quality requires --source-receipt and --as-of for a delivery")
    try:
        observation = observe_quality(
            args.root,
            args.source_id,
            args.expected_through,
            args.due_on,
            args.observed_on,
            source_release=args.source_release,
            feed_status=args.feed_status,
            no_delivery=bool(args.no_delivery),
            source_receipt=args.source_receipt,
            freeze=args.as_of,
        )
    except (OSError, ValueError, RuntimeError, TypeError, KeyError):
        parser.exit(1, "Cannot verify quality inputs. No observation recorded.\n")
    try:
        result = append_review(args.root, observation)
    except (OSError, ValueError, RuntimeError, TypeError, sqlite3.Error):
        parser.exit(1, "Quality record failed. Check conflicting evidence or local storage.\n")
    print(result.model_dump_json(indent=2))
    if result.review.action != "checks_met":
        parser.exit({"wait": 3, "hold": 4, "investigate": 5, "reject": 6}[result.review.action])


def _freshness(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    from .freshness import check_freshness

    if args.repeated_scope or args.no_delivery > 1:
        parser.error("Provide each freshness option only once")
    if not all((args.source_id, args.expected_through, args.due_on, args.observed_on)):
        parser.error(
            f"{args.command} requires --source-id, --expected-through, --due-on and --observed-on"
        )
    if args.no_delivery:
        if args.source_release is not None or args.feed_status is not None:
            parser.error("--no-delivery cannot include --source-release or --feed-status")
    elif args.source_release is None or args.feed_status is None:
        parser.error("Provide --source-release and --feed-status, or --no-delivery")
    if any(
        value is not None
        for value in (
            args.as_of if args.command == "check-freshness" else None,
            args.complete_through,
            args.customers,
            args.seed,
            args.input,
            args.output,
            args.model_version,
            args.expected_active,
            args.bucket,
            args.table,
            args.location,
            args.max_upload_bytes,
            args.max_query_bytes,
        )
    ):
        parser.error(f"{args.command} accepts only the schedule, delivery evidence and --root")
    if args.command == "record-quality":
        return _record_quality(parser, args)
    try:
        result = check_freshness(
            args.root,
            args.source_id,
            args.expected_through,
            args.due_on,
            args.observed_on,
            source_release=args.source_release,
            feed_status=args.feed_status,
            no_delivery=bool(args.no_delivery),
        )
    except ValueError as exc:
        parser.exit(1, f"Freshness check failed: {exc}\n")
    print(result.model_dump_json(indent=2))
    if result.state != "covered":
        parser.exit(3 if result.state == "pending" else 4)


def _check_lineage(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    from .integrity import MODEL_PATTERN
    from .lineage_check import LineageError, check_lineage

    allowed = {"command", "root", "model_version", "source_receipt", "activity_receipt"}
    if (
        not re.fullmatch(MODEL_PATTERN, args.model_version or "")
        or args.repeated_scope
        or args.no_delivery
        or args.by_cutoff
        or any(
            v is not None
            for k, v in vars(args).items()
            if k not in allowed | {"repeated_scope", "no_delivery", "by_cutoff"}
        )
    ):
        parser.error(
            "check-lineage requires one --model-version, optional --root and the published receipt scope only"
        )
    try:
        check = check_lineage(
            args.root,
            args.model_version,
            source_receipt=args.source_receipt,
            activity_receipt=args.activity_receipt,
        )
    except LineageError as exc:
        parser.exit(1, f"{exc}\n")
    print(check.model_dump_json(indent=2))


class _IncrementParser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Invalid increment options. See retentionops increment --help.\n")


def _increment_path(value: str) -> Path:
    # Path("") otherwise redirects an unset shell variable to the current directory.
    if not value.strip():
        raise argparse.ArgumentTypeError("Expected a nonempty path")
    return Path(value)


def _increment(argv: list[str]) -> None:
    from .batches import batch_receipt, decode_receipt, read_proof
    from .delivery import SOURCE_ID
    from .increments import IncrementError, apply_batch, seal_chain, verify_chain
    from .source_delivery import SourceDeliveryMismatch

    parser = _IncrementParser(prog="retentionops increment", allow_abbrev=False)
    actions = parser.add_subparsers(dest="action", required=True)
    receipt = actions.add_parser(
        "receipt", allow_abbrev=False, help="Fingerprint one original batch before transfer"
    )
    apply = actions.add_parser("apply", allow_abbrev=False, help="Append one batch atomically")
    verify = actions.add_parser(
        "verify", allow_abbrev=False, help="Audit the entire pinned chain read-only"
    )
    seal = actions.add_parser(
        "seal", allow_abbrev=False, help="Verify and assemble a full event release"
    )
    for sub in (receipt, apply, verify, seal):
        sub.add_argument("--source-id", required=True, action=_ScopeValue)
    for sub in (receipt, apply):
        sub.add_argument("--input", type=_increment_path, required=True, action=_ScopeValue)
    for sub in (apply, verify, seal):
        sub.add_argument("--root", type=_increment_path, required=True, action=_ScopeValue)
    for sub in (verify, seal):
        sub.add_argument("--checkpoint", required=True, action=_ScopeValue)
    seal.add_argument("--source-receipt", type=_increment_path, required=True, action=_ScopeValue)
    seal.add_argument("--as-of", type=_day, required=True, action=_ScopeValue)
    apply.add_argument("--batch-receipt", type=_increment_path, required=True, action=_ScopeValue)
    receipt.add_argument("--complete-through", type=_day, required=True, action=_ScopeValue)
    start = receipt.add_mutually_exclusive_group(required=True)
    start.add_argument("--first", action="count", default=0)
    start.add_argument("--previous-receipt", type=_increment_path, action=_ScopeValue)
    args = parser.parse_args(argv)
    if (
        getattr(args, "repeated_scope", False)
        or getattr(args, "first", 0) > 1
        or not SOURCE_ID.fullmatch(args.source_id)
        or (hasattr(args, "checkpoint") and not re.fullmatch("[a-f0-9]{64}", args.checkpoint))
    ):
        parser.error("Invalid or repeated scope")
    try:
        if args.action == "seal":
            report = seal_chain(
                args.root, args.source_id, args.checkpoint, args.as_of, args.source_receipt
            )
        elif args.action == "verify":
            report = verify_chain(args.root, args.source_id, args.checkpoint)
        elif args.action == "apply":
            report = apply_batch(args.root, args.source_id, args.input, args.batch_receipt)
        else:
            previous = (
                decode_receipt(read_proof(args.previous_receipt)) if args.previous_receipt else None
            )
            report = batch_receipt(args.input, args.source_id, args.complete_through, previous)
    except IncrementError as exc:
        parser.exit(1, f"{exc}\n")
    except SourceDeliveryMismatch:
        parser.exit(1, "Cannot match the full producer receipt. Check the export and freeze.\n")
    except sqlite3.IntegrityError:
        parser.exit(1, "Cannot append revision. Check duplicate keys and stored history.\n")
    except (ValueError, OSError, RuntimeError, TypeError, KeyError, OverflowError, sqlite3.Error):
        parser.exit(1, f"Increment {args.action} failed. Check inputs and local storage.\n")
    print(report.model_dump_json(indent=2))


def main() -> None:
    if sys.argv[1:2] == ["increment"]:
        return _increment(sys.argv[2:])
    parser = (
        _LineageParser(allow_abbrev=False)
        if "check-lineage" in sys.argv[1:]
        else argparse.ArgumentParser(
            description="RetentionOps synthetic local pipeline",
            epilog="For availability batches see: retentionops increment --help",
        )
    )
    parser.add_argument(
        "command",
        choices=[
            "all",
            "events",
            "generate-events",
            "ingest-events",
            "run-events",
            "activity-receipt",
            "check-activity",
            "source-receipt",
            "check-source",
            "check-freshness",
            "record-quality",
            "inspect-inputs",
            "check-lineage",
            "releases",
            "restore-release",
            "publish-gcp",
        ],
    )
    parser.set_defaults(repeated_scope=False)
    parser.add_argument("--root", type=Path, action=_ScopeValue)
    parser.add_argument("--customers", type=int)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--as-of", type=_iso_date, action=_ScopeValue)
    schedule = parser.add_argument_group("check-freshness and record-quality (end-of-day dates)")
    schedule.add_argument(
        "--expected-through",
        type=_day,
        action=_ScopeValue,
        help="Coverage target, not a source claim",
    )
    schedule.add_argument(
        "--due-on", type=_day, action=_ScopeValue, help="Inclusive receipt deadline"
    )
    schedule.add_argument(
        "--observed-on",
        type=_day,
        action=_ScopeValue,
        help="Explicit observation day, not the model freeze",
    )
    schedule.add_argument(
        "--feed-status",
        type=Path,
        action=_ScopeValue,
        help="Independent controls for the selected release",
    )
    schedule.add_argument(
        "--no-delivery",
        action="count",
        default=0,
        help="Explicit absence; never infer from a missing file",
    )
    parser.add_argument("--input", type=Path, help="Synthetic event JSONL file to ingest")
    parser.add_argument("--output", type=Path, help="Output path for generate-events")
    parser.add_argument(
        "--source-id", action=_ScopeValue, help="Stable source identity for an ingested event file"
    )
    parser.add_argument("--complete-through", type=date.fromisoformat)
    parser.add_argument(
        "--source-release", action=_ScopeValue, help="Previously ingested event release ID"
    )
    receipts = parser.add_mutually_exclusive_group()
    receipts.add_argument(
        "--activity-receipt",
        type=Path,
        action=_ScopeValue,
        help="Activity proof for check-activity, check-lineage or run-events",
    )
    receipts.add_argument(
        "--source-receipt",
        type=Path,
        action=_ScopeValue,
        help="Full producer receipt for check-source, check-lineage, inspect-inputs, record-quality or run-events",
    )
    parser.add_argument(
        "--by-cutoff",
        action="store_true",
        help="Produce a v2 activity receipt with cutoff diagnostics",
    )
    parser.add_argument(
        "--model-version", action=_ScopeValue, help="Exact model version to check or restore"
    )
    parser.add_argument("--expected-active", help="Current model version from releases")
    parser.add_argument("--bucket", help="Existing private GCS bucket")
    parser.add_argument("--table", help="Existing BigQuery project.dataset.table target")
    parser.add_argument("--location", help="Explicit co-located GCS and BigQuery location")
    parser.add_argument("--max-upload-bytes", type=int, help="Maximum total bytes uploaded to GCS")
    parser.add_argument(
        "--max-query-bytes", type=int, help="Maximum bytes billed per reconciliation query"
    )
    args = parser.parse_args()
    args.root = args.root or Path(".")
    if args.command == "check-lineage":
        return _check_lineage(parser, args)
    if args.by_cutoff and args.command != "activity-receipt":
        parser.error("--by-cutoff requires activity-receipt")
    if args.activity_receipt is not None and args.command not in ("run-events", "check-activity"):
        parser.error("--activity-receipt requires run-events or check-activity")
    if args.source_receipt is not None and args.command not in (
        "run-events",
        "check-source",
        "inspect-inputs",
        "record-quality",
    ):
        parser.error(
            "--source-receipt requires run-events or check-source or inspect-inputs or record-quality"
        )
    if args.command != "restore-release" and (args.model_version or args.expected_active):
        parser.error("--model-version and --expected-active require restore-release")
    if args.command in ("check-freshness", "record-quality"):
        return _freshness(parser, args)
    if any(
        (args.expected_through, args.due_on, args.observed_on, args.feed_status, args.no_delivery)
    ):
        parser.error("Freshness options require check-freshness or record-quality")
    root = args.root.resolve()
    args.as_of = args.as_of or DEFAULT_AS_OF
    args.customers = 650 if args.customers is None else args.customers
    args.seed = SEED if args.seed is None else args.seed
    try:
        if args.command == "releases":
            result = list_releases(root)
        elif args.command == "restore-release":
            if not args.model_version or not args.expected_active:
                parser.error("restore-release requires --model-version and --expected-active")
            result = restore_release(root, args.model_version, args.expected_active)
        elif args.command == "publish-gcp":
            required = {
                "--source-release": args.source_release,
                "--bucket": args.bucket,
                "--table": args.table,
                "--location": args.location,
                "--max-upload-bytes": args.max_upload_bytes,
                "--max-query-bytes": args.max_query_bytes,
            }
            missing = [name for name, value in required.items() if value is None]
            if missing:
                parser.error(f"publish-gcp requires {', '.join(missing)}")
            if args.max_upload_bytes < 1 or args.max_query_bytes < 1:
                parser.error("publish-gcp byte limits must be positive integers")
            from .cloud import create_google_clients, publish_event_release_to_gcp

            storage_client, bigquery_client, bigquery = create_google_clients(args.table)
            result = publish_event_release_to_gcp(
                root,
                args.source_release,
                storage_client=storage_client,
                bigquery_client=bigquery_client,
                bigquery=bigquery,
                bucket_name=args.bucket,
                destination=args.table,
                location=args.location,
                max_upload_bytes=args.max_upload_bytes,
                max_query_bytes=args.max_query_bytes,
            )
        elif args.command == "generate-events":
            if args.output is None:
                parser.error("generate-events requires --output")
            with tracked_run(root, "source-generation") as run_id:
                output = args.output.expanduser()
                destination = output.resolve()
                reserved = [
                    root / "artifacts",
                    *(
                        root / "data" / name
                        for name in ("events", "features", "raw", "staging", "increments")
                    ),
                ]
                if any(destination.is_relative_to(directory.resolve()) for directory in reserved):
                    raise ValueError(
                        "Output cannot be placed in managed artifacts or data releases"
                    )
                rows = generate_events(output, args.customers, args.seed)
                result = {
                    "output": str(output),
                    "rows": rows,
                    "sha256": sha256_file(output),
                }
                complete_source_stage(root, run_id, rows)
        elif args.command == "ingest-events":
            if args.input is None or args.source_id is None or args.complete_through is None:
                parser.error("ingest-events requires --input, --source-id, and --complete-through")
            with tracked_run(root, "source-intake") as run_id:
                result = ingest_event_source(
                    args.input, root, args.source_id, args.complete_through
                )
                complete_source_stage(root, run_id, result["rows"])
        elif args.command in ("activity-receipt", "source-receipt"):
            if args.input is None or args.source_id is None or args.complete_through is None:
                parser.error(
                    f"{args.command} requires --input, --source-id, and --complete-through"
                )
            result = producer_receipt(
                args.input,
                args.source_id,
                args.complete_through,
                args.as_of,
                by_cutoff=args.by_cutoff,
                full_source=args.command == "source-receipt",
            )
        elif args.command == "inspect-inputs":
            if args.source_release is None:
                parser.error("inspect-inputs requires --source-release")
            result = inspect_inputs(
                root, args.source_release, args.as_of, source_receipt=args.source_receipt
            )
        elif args.command == "check-source":
            if args.source_release is None or args.source_receipt is None:
                parser.error("check-source requires --source-release and --source-receipt")
            result = check_source_delivery(
                root, args.source_release, args.as_of, args.source_receipt
            )
        elif args.command == "check-activity":
            if args.source_release is None or args.activity_receipt is None:
                parser.error("check-activity requires --source-release and --activity-receipt")
            result = check_activity_delivery(
                root, args.source_release, args.as_of, args.activity_receipt
            )
        elif args.command == "run-events":
            from .pipeline import run_event_source_pipeline

            if args.source_release is None:
                parser.error("run-events requires --source-release")
            result = run_event_source_pipeline(
                root,
                args.source_release,
                args.seed,
                args.as_of,
                activity_receipt=args.activity_receipt,
                source_receipt=args.source_receipt,
            )
        else:
            from .pipeline import run_event_pipeline, run_pipeline

            run = run_event_pipeline if args.command == "events" else run_pipeline
            result = run(root, args.customers, args.seed, args.as_of)
    except (ValueError, OSError, sqlite3.Error, RuntimeError) as exc:
        if args.command == "publish-gcp":
            parser.exit(
                1,
                "Cloud publication may be partial; inspect GCS objects and BigQuery job state "
                f"before retrying: {exc}\n",
            )
        parser.exit(1, f"RetentionOps command failed; active publication unchanged: {exc}\n")
    except Exception as exc:
        if args.command != "publish-gcp":
            raise
        parser.exit(
            1,
            "Cloud publication outcome may be partial; reconcile GCS objects and BigQuery jobs "
            f"before retrying: {exc}\n",
        )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
