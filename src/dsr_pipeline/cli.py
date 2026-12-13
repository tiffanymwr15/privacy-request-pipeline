"""Command line for the request pipeline.

    python -m dsr_pipeline.cli intake --help
"""

import argparse
import sqlite3
import sys
from pathlib import Path

from dsr_pipeline.db import default_db_path, open_db
from dsr_pipeline.discovery import DiscoveryError, run_discovery
from dsr_pipeline.display import days_left_text, label, request_dates
from dsr_pipeline.intake import create_request
from dsr_pipeline.jurisdictions import suggest_jurisdiction
from dsr_pipeline.models import JURISDICTIONS, MVP_REQUEST_TYPES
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


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    conn = None
    try:
        conn = open_db(args.db)
        return args.run(conn, args)
    except (ValueError, RequestNotFound, DiscoveryError, RuntimeError) as exc:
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
    for store, count in counts.items():
        print(f"  {store:<10} {count}")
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


def _show(conn: sqlite3.Connection, args: argparse.Namespace) -> int:
    request = find_by_ref(conn, args.ref)
    _print_request(conn, request)
    found = list_discoveries(conn, request["id"])
    if found:
        print("Records found")
        for hit in found:
            print(f"  {hit['store']:<10} {hit['record_key']:<34} {hit['excerpt']}")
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
    print(f"  legal due:        {dates.legal_due_on}")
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

    assign = _command(commands, "assign", _assign, "change the owner")
    assign.add_argument("ref")
    assign.add_argument("--owner", required=True)
    assign.add_argument("--operator", required=True)

    _command(commands, "list", _list, "list every request")
    show = _command(commands, "show", _show, "show one request and its history")
    show.add_argument("ref")
    return parser


def _command(commands, name: str, run, help_text: str) -> argparse.ArgumentParser:
    command = commands.add_parser(name, help=help_text)
    command.set_defaults(run=run)
    return command


if __name__ == "__main__":
    raise SystemExit(main())
