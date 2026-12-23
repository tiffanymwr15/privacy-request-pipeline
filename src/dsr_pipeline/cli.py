"""Command line for the request pipeline.

    python -m dsr_pipeline.cli intake --help
"""

import argparse
import sqlite3
import sys
from pathlib import Path

from dsr_pipeline.audit_export import write_audit_export
from dsr_pipeline.db import default_db_path, open_db
from dsr_pipeline.discovery import DiscoveryError, run_discovery
from dsr_pipeline.display import days_left_text, label, request_dates
from dsr_pipeline.metrics import dashboard_payload, format_report, parse_as_of
from dsr_pipeline.seed import seed_requests
from dsr_pipeline.fulfillment import (
    complete_request,
    deny_request,
    fulfill_access,
    fulfill_deletion,
    fulfill_opt_out,
)
from dsr_pipeline.intake import create_request
from dsr_pipeline.inventory import load_inventory
from dsr_pipeline.jurisdictions import suggest_jurisdiction
from dsr_pipeline.letters import (
    LetterNotFound,
    approve_letter,
    draft_letter,
    list_letters,
    reject_letter,
)
from dsr_pipeline.models import JURISDICTIONS, LETTER_TYPES, MVP_REQUEST_TYPES
from dsr_pipeline.paths import repo_root
from dsr_pipeline.requests import (
    RequestNotFound,
    change_owner,
    find_by_ref,
    get_request,
    list_discoveries,
    list_events,
    list_requests,
)
from dsr_pipeline.timeutil import parse_utc, utc_now
from dsr_pipeline.verification import check_identity

PHI_MARK = "  [may contain PHI]"


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    conn = None
    try:
        conn = open_db(args.db)
        return args.run(conn, args)
    except (ValueError, RequestNotFound, LetterNotFound, DiscoveryError, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        if conn is not None:
            conn.close()


def _intake(conn: sqlite3.Connection, args: argparse.Namespace) -> int:
    if args.jurisdiction is None:
        suggested = suggest_jurisdiction(args.region)
        hint = f" The region suggests {suggested}." if suggested else ""
        raise ValueError(f"confirm the jurisdiction with --jurisdiction.{hint}")
    request_id = create_request(
        conn,
        request_type=args.type,
        jurisdiction=args.jurisdiction,
        email=args.email,
        name=args.name,
        owner=args.owner,
        actor=args.operator,
        account_number=args.account_number,
        region_hint=args.region,
        received_at=parse_utc(args.received_at) if args.received_at else None,
    )
    _print_request(conn, get_request(conn, request_id))
    return 0


def _verify(conn: sqlite3.Connection, args: argparse.Namespace) -> int:
    request = find_by_ref(conn, args.ref)
    passed = check_identity(
        conn, request["id"], args.account_number, actor=args.operator, at=utc_now()
    )
    print(f"{request['external_ref']}: identity {'verified' if passed else 'check failed'}")
    return 0


def _discover(conn: sqlite3.Connection, args: argparse.Namespace) -> int:
    request = find_by_ref(conn, args.ref)
    counts = run_discovery(conn, request["id"], actor=args.operator, at=utc_now())
    print(f"{request['external_ref']}: searched {len(counts)} stores")
    phi = load_inventory().phi_store_ids()
    for store, count in counts.items():
        print(f"  {store:<10} {count}{PHI_MARK if store in phi and count else ''}")
    return 0


def _fulfill(conn: sqlite3.Connection, args: argparse.Namespace) -> int:
    request = find_by_ref(conn, args.ref)
    ref, kind = request["external_ref"], request["request_type"]
    if args.decide and kind != "deletion":
        raise ValueError("--decide applies only to a deletion")
    if kind == "access":
        folder = fulfill_access(
            conn, request["id"], actor=args.operator, at=utc_now(), outbox=args.outbox
        )
        print(f"{ref}: access package written to {folder}")
    elif kind == "opt_out":
        told = fulfill_opt_out(conn, request["id"], actor=args.operator, at=utc_now())
        print(f"{ref}: sale and share flags set")
        print(f"  would notify: {', '.join(told) or 'nobody'} (nothing is sent)")
    else:
        rulings = dict(_ruling(item) for item in args.decide)
        result = fulfill_deletion(
            conn, request["id"], actor=args.operator, at=utc_now(), rulings=rulings
        )
        if result.status == "needs_decision":
            print(f"{ref}: escalated. A privacy lead must decide these records:")
            phi = load_inventory().phi_store_ids()
            for proposal in result.waiting:
                assert proposal.rule is not None
                mark = PHI_MARK if proposal.store in phi else ""
                print(f"  {proposal.store}:{proposal.record_key}  rule {proposal.rule.id}{mark}")
            print("  Run again with --decide STORE:KEY=retain or --decide STORE:KEY=delete")
            return 0
        print(f"{ref}: deleted {result.deleted}, kept {result.retained} under exemptions")
        if result.status == "denied":
            print("  Every record is kept, so draft a denial letter next.")
    return 0


def _ruling(text: str) -> tuple[tuple[str, str], str]:
    target, _, ruling = text.rpartition("=")
    store, _, key = target.partition(":")
    if not (store and key and ruling):
        raise ValueError(f"--decide needs STORE:KEY=retain or STORE:KEY=delete, not {text!r}")
    return (store.strip(), key.strip()), ruling.strip()


def _draft(conn: sqlite3.Connection, args: argparse.Namespace) -> int:
    request = find_by_ref(conn, args.ref)
    letter_id = draft_letter(
        conn, request["id"], args.type, actor=args.operator, at=utc_now(), reason=args.reason
    )
    print(f"{request['external_ref']}: letter {letter_id} drafted. Someone else must approve it.")
    print()
    print(list_letters(conn, request["id"])[-1]["body"])
    return 0


def _approve(conn: sqlite3.Connection, args: argparse.Namespace) -> int:
    path = approve_letter(conn, args.letter, actor=args.operator, at=utc_now(), outbox=args.outbox)
    print(f"Letter {args.letter} approved and written to {path}")
    return 0


def _reject(conn: sqlite3.Connection, args: argparse.Namespace) -> int:
    reject_letter(conn, args.letter, actor=args.operator, at=utc_now(), reason=args.reason)
    print(f"Letter {args.letter} rejected")
    return 0


def _close(conn: sqlite3.Connection, args: argparse.Namespace) -> int:
    request = find_by_ref(conn, args.ref)
    outcome = complete_request(conn, request["id"], actor=args.operator, at=utc_now())
    print(f"{request['external_ref']}: closed as {label(outcome).lower()}")
    return 0


def _deny(conn: sqlite3.Connection, args: argparse.Namespace) -> int:
    request = find_by_ref(conn, args.ref)
    deny_request(conn, request["id"], actor=args.operator, at=utc_now())
    print(f"{request['external_ref']}: closed as denied")
    return 0


def _assign(conn: sqlite3.Connection, args: argparse.Namespace) -> int:
    request = find_by_ref(conn, args.ref)
    change_owner(conn, request["id"], args.owner, actor=args.operator, at=utc_now())
    print(f"{request['external_ref']}: owner is {get_request(conn, request['id'])['owner']}")
    return 0


def _list(conn: sqlite3.Connection, args: argparse.Namespace) -> int:
    rows = list_requests(conn)
    if not rows:
        print("No requests yet.")
        return 0
    layout = "{:<14} {:<10} {:<11} {:<18} {:<14} {:<12} {}"
    print(layout.format("Reference", "Type", "Law", "Status", "Owner", "Legal due", "Days left"))
    for row in rows:
        dates = request_dates(row, now=utc_now())
        print(
            layout.format(
                row["external_ref"],
                row["request_type"],
                label(row["jurisdiction"]),
                row["status"],
                row["owner"],
                dates.legal_due_on.isoformat(),
                "closed" if row["status"] == "closed" else days_left_text(dates.days_left),
            )
        )
    return 0


def _seed(conn: sqlite3.Connection, args: argparse.Namespace) -> int:
    refs = seed_requests(conn, as_of=parse_as_of(args.as_of), outbox=args.outbox)
    print(f"Seeded {len(refs)} synthetic requests.")
    print(f"Hand-check request: {refs[0]}")
    return 0


def _report(conn: sqlite3.Connection, args: argparse.Namespace) -> int:
    text = format_report(dashboard_payload(conn, as_of=parse_as_of(args.as_of)))
    print(text, end="")
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
        print(f"Wrote {args.out}", file=sys.stderr)
    return 0


def _export_audit(conn: sqlite3.Connection, args: argparse.Namespace) -> int:
    path = args.out or (repo_root() / "outbox" / "audit-export.json")
    payload = write_audit_export(conn, path)
    print(f"Wrote {payload['event_count']} audit events to {path}")
    return 0


def _show(conn: sqlite3.Connection, args: argparse.Namespace) -> int:
    request = find_by_ref(conn, args.ref)
    _print_request(conn, request)
    found = list_discoveries(conn, request["id"])
    if found:
        print("Records found")
        inventory = load_inventory()
        for hit in found:
            mark = PHI_MARK if hit["store"] in inventory.phi_store_ids() else ""
            print(f"  {hit['store']:<10} {hit['record_key']:<34} {hit['excerpt']}{mark}")
        for store_id in sorted({hit["store"] for hit in found} & set(inventory.phi_store_ids())):
            store = inventory.store(store_id)
            print(f"  PHI handling, {store.name}: {store.phi_note}")
    done = conn.execute(
        "SELECT * FROM fulfillment_actions WHERE request_id = ? ORDER BY id", (request["id"],)
    ).fetchall()
    if done:
        print("Fulfillment")
        for action in done:
            rule = f" ({action['exemption_code']})" if action["exemption_code"] else ""
            print(f"  {action['store']:<10} {action['action']:<14} {action['result']}{rule}")
    letters = list_letters(conn, request["id"])
    if letters:
        print("Letters")
        for letter in letters:
            who = f"drafted by {letter['drafted_by']}"
            if letter["approved_by"]:
                who += f", approved by {letter['approved_by']}"
            print(f"  {letter['id']:<4} {letter['type']:<15} {letter['approval_status']:<17} {who}")
    return 0


def _print_request(conn: sqlite3.Connection, request: sqlite3.Row) -> None:
    dates = request_dates(request, now=utc_now())
    print(request["external_ref"])
    print(f"  type:             {label(request['request_type'])}")
    print(f"  jurisdiction:     {label(request['jurisdiction'])}")
    print(f"  status:           {request['status']}")
    print(f"  identity:         {request['identity_status']}")
    print(f"  owner:            {request['owner']}")
    print(f"  received:         {dates.received_on}")
    extended = " (extended)" if request["extended_due_at"] else ""
    print(f"  legal due:        {dates.legal_due_on}{extended}")
    print(f"  legal ack due:    {dates.ack_due_on or 'none'}")
    print(f"  internal due:     {dates.slo_due_on}")
    print(f"  internal ack due: {dates.slo_ack_due_on}")
    print("History")
    for event in list_events(conn, request["id"]):
        print(f"  {event['at']}  {event['actor']:<12} {event['summary']}")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dsr_pipeline", description="Fabledesk privacy requests. Synthetic data only."
    )
    parser.add_argument("--db", type=Path, default=default_db_path(), help="SQLite file")
    parser.add_argument(
        "--outbox", type=Path, default=repo_root() / "outbox", help="where packages and letters go"
    )
    commands = parser.add_subparsers(required=True, metavar="command")

    intake = _command(commands, "intake", _intake, "record a new request")
    intake.add_argument("--type", required=True, choices=MVP_REQUEST_TYPES)
    intake.add_argument("--jurisdiction", choices=JURISDICTIONS)
    intake.add_argument("--region", help="for example US-CA, DE, or CA-ON")
    intake.add_argument("--email", required=True)
    intake.add_argument("--name", required=True)
    intake.add_argument("--owner", required=True, help="who is responsible for the request")
    intake.add_argument("--account-number", help="checked, never saved")
    intake.add_argument("--received-at", help="for example 2026-03-02T15:00:00Z, default now")
    intake.add_argument("--operator", required=True, help="who is doing this")

    verify = _command(commands, "verify", _verify, "check or recheck identity")
    verify.add_argument("ref")
    verify.add_argument("--account-number", required=True, help="checked, never saved")
    verify.add_argument("--operator", required=True)

    discover = _command(commands, "discover", _discover, "search the four stores")
    discover.add_argument("ref")
    discover.add_argument("--operator", required=True)

    fulfill = _command(commands, "fulfill", _fulfill, "build the package, delete, or opt out")
    fulfill.add_argument("ref")
    fulfill.add_argument(
        "--decide",
        action="append",
        default=[],
        metavar="STORE:KEY=RULING",
        help="privacy-lead ruling on an escalated record: retain or delete",
    )
    fulfill.add_argument("--operator", required=True)

    draft = _command(commands, "draft-letter", _draft, "draft a letter for approval")
    draft.add_argument("ref")
    draft.add_argument("--type", required=True, choices=LETTER_TYPES)
    draft.add_argument("--reason", help="required for an extension or a denial")
    draft.add_argument("--operator", required=True)

    approve = _command(commands, "approve-letter", _approve, "approve and send a letter")
    approve.add_argument("letter", type=int)
    approve.add_argument("--operator", required=True, help="not the person who drafted it")

    reject = _command(commands, "reject-letter", _reject, "send a draft back")
    reject.add_argument("letter", type=int)
    reject.add_argument("--reason", required=True)
    reject.add_argument("--operator", required=True)

    close = _command(commands, "close", _close, "close a fulfilled request")
    close.add_argument("ref")
    close.add_argument("--operator", required=True)

    deny = _command(commands, "deny", _deny, "close a request as denied")
    deny.add_argument("ref")
    deny.add_argument("--operator", required=True)

    assign = _command(commands, "assign", _assign, "change the owner")
    assign.add_argument("ref")
    assign.add_argument("--owner", required=True)
    assign.add_argument("--operator", required=True)

    _command(commands, "list", _list, "list every request")
    show = _command(commands, "show", _show, "show one request and its history")
    show.add_argument("ref")

    seed = _command(commands, "seed", _seed, "load 30 synthetic requests")
    seed.add_argument("--as-of", help="YYYY-MM-DD, default today")

    report = _command(commands, "report", _report, "print aging and SLO metrics")
    report.add_argument("--as-of", help="YYYY-MM-DD, default today")
    report.add_argument("--out", type=Path, help="also write the report to this file")

    export = _command(commands, "export-audit", _export_audit, "write the audit log to JSON")
    export.add_argument("--out", type=Path, help="JSON file, default outbox/audit-export.json")
    return parser


def _command(commands, name: str, run, help_text: str) -> argparse.ArgumentParser:
    command = commands.add_parser(name, help=help_text)
    command.set_defaults(run=run)
    return command


if __name__ == "__main__":
    raise SystemExit(main())
