"""Local web pages for operators. Run with: python -m dsr_pipeline.app

This has no sign-in, so it listens on this computer only. The operator name is
typed in, not proven. The service modules do the work. Nothing here computes a
deadline or changes a status itself.
"""

import secrets
import sqlite3
from datetime import datetime
from pathlib import Path

from flask import (
    Flask,
    abort,
    current_app,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from dsr_pipeline.audit_export import export_audit
from dsr_pipeline.db import default_db_path, open_db
from dsr_pipeline.discovery import DiscoveryError, run_discovery
from dsr_pipeline.metrics import dashboard_payload, parse_as_of
from dsr_pipeline.display import (
    day_text,
    days_left_phrase,
    days_left_text,
    display_zone,
    label,
    moment_text,
    request_dates,
)
from dsr_pipeline.exemptions import load_rules, propose
from dsr_pipeline.fulfillment import (
    complete_request,
    deny_request,
    fulfill_access,
    fulfill_deletion,
    fulfill_opt_out,
    person_records,
)
from dsr_pipeline.intake import create_request
from dsr_pipeline.inventory import load_inventory
from dsr_pipeline.jurisdictions import suggest_jurisdiction
from dsr_pipeline.letters import (
    LetterNotFound,
    approve_letter,
    draft_letter,
    get_letter,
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
from dsr_pipeline.timeutil import utc_now
from dsr_pipeline.verification import check_identity


def create_app(db_path: str | Path | None = None, outbox: str | Path | None = None) -> Flask:
    app = Flask(
        __name__,
        template_folder=str(repo_root() / "templates"),
        static_folder=str(repo_root() / "static"),
    )
    app.config.update(
        DB_PATH=str(db_path or default_db_path()),
        OUTBOX=str(outbox or repo_root() / "outbox"),
        SECRET_KEY=secrets.token_hex(32),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
        MAX_CONTENT_LENGTH=64 * 1024,
    )
    app.jinja_env.filters["label"] = label
    app.jinja_env.filters["days_left"] = days_left_text
    app.jinja_env.filters["days_left_phrase"] = days_left_phrase
    app.jinja_env.filters["day"] = day_text
    app.jinja_env.filters["moment"] = moment_text
    app.jinja_env.globals["csrf_token"] = _csrf_token

    @app.before_request
    def check_csrf() -> None:
        if request.method == "POST":
            sent = request.form.get("csrf_token", "")
            expected = session.get("csrf_token", "")
            if not expected or not secrets.compare_digest(sent.encode(), expected.encode()):
                abort(400, "This form expired. Go back, reload the page, and try again.")

    @app.teardown_appcontext
    def close_db(_error: BaseException | None) -> None:
        conn = g.pop("db", None)
        if conn is not None:
            conn.close()

    @app.errorhandler(RequestNotFound)
    def not_found(_error: RequestNotFound):
        return render_template("not_found.html"), 404

    @app.get("/")
    def index():
        now = utc_now()
        rows = [(row, request_dates(row, now=now)) for row in list_requests(_db())]
        return render_template("index.html", rows=rows)

    @app.get("/dashboard")
    def dashboard():
        payload = dashboard_payload(_db(), as_of=_as_of_from_request())
        return render_template("dashboard.html", dash=payload)

    @app.get("/api/dashboard")
    def api_dashboard():
        return jsonify(dashboard_payload(_db(), as_of=_as_of_from_request()))

    @app.get("/api/audit")
    def api_audit():
        return jsonify(export_audit(_db()))

    @app.get("/audit.json")
    def audit_download():
        payload = export_audit(_db())
        response = jsonify(payload)
        response.headers["Content-Disposition"] = "attachment; filename=audit-export.json"
        return response

    @app.get("/intake")
    def intake_form():
        return _intake_page({})

    @app.post("/intake")
    def intake():
        form = {key: value.strip() for key, value in request.form.items()}
        if not form.get("jurisdiction"):
            suggested = suggest_jurisdiction(form.get("region_hint"))
            if suggested:
                form["jurisdiction"] = suggested
                message = (
                    f"The region suggests {label(suggested)}, and it is now selected. "
                    "Confirm it, then save again."
                )
            else:
                message = "Choose the jurisdiction. The region does not suggest one."
            return _intake_page(form, message), 400
        try:
            request_id = create_request(
                _db(),
                request_type=form.get("request_type", ""),
                jurisdiction=form["jurisdiction"],
                email=form.get("email", ""),
                name=form.get("name", ""),
                owner=form.get("owner", ""),
                actor=form.get("operator", ""),
                account_number=form.get("account_number"),
                region_hint=form.get("region_hint"),
                received_at=_local_time(form.get("received_at", "")),
            )
        except ValueError as exc:
            return _intake_page(form, _sentence(exc)), 400
        return _to_detail(get_request(_db(), request_id))

    @app.get("/requests/<ref>")
    def detail(ref: str):
        row = find_by_ref(_db(), ref)
        return render_template("detail.html", **_detail_page(_db(), row))

    @app.post("/requests/<ref>/verify")
    def verify(ref: str):
        row = find_by_ref(_db(), ref)
        return _act(
            row,
            lambda actor: check_identity(
                _db(),
                row["id"],
                request.form.get("account_number", ""),
                actor=actor,
                at=utc_now(),
            ),
        )

    @app.post("/requests/<ref>/discover")
    def discover(ref: str):
        row = find_by_ref(_db(), ref)
        return _act(
            row, lambda actor: run_discovery(_db(), row["id"], actor=actor, at=utc_now())
        )

    @app.post("/requests/<ref>/assign")
    def assign(ref: str):
        row = find_by_ref(_db(), ref)
        return _act(
            row,
            lambda actor: change_owner(
                _db(), row["id"], request.form.get("owner", ""), actor=actor, at=utc_now()
            ),
        )

    @app.post("/requests/<ref>/fulfill")
    def fulfill(ref: str):
        row = find_by_ref(_db(), ref)
        return _act(row, lambda actor: _fulfill(_db(), row, actor, _rulings_from_form()))

    @app.post("/requests/<ref>/draft-letter")
    def draft(ref: str):
        row = find_by_ref(_db(), ref)
        return _act(
            row,
            lambda actor: draft_letter(
                _db(),
                row["id"],
                request.form.get("letter_type", ""),
                actor=actor,
                at=utc_now(),
                reason=request.form.get("reason"),
            ),
        )

    @app.post("/requests/<ref>/letters/<int:letter_id>/approve")
    def approve(ref: str, letter_id: int):
        row = find_by_ref(_db(), ref)
        return _act(row, lambda actor: _approve_on_request(_db(), row, letter_id, actor))

    @app.post("/requests/<ref>/letters/<int:letter_id>/reject")
    def reject(ref: str, letter_id: int):
        row = find_by_ref(_db(), ref)
        return _act(
            row,
            lambda actor: _reject_on_request(
                _db(), row, letter_id, actor, request.form.get("reason", "")
            ),
        )

    @app.post("/requests/<ref>/close")
    def close(ref: str):
        row = find_by_ref(_db(), ref)
        return _act(
            row,
            lambda actor: complete_request(_db(), row["id"], actor=actor, at=utc_now()),
        )

    @app.post("/requests/<ref>/deny")
    def deny(ref: str):
        row = find_by_ref(_db(), ref)
        return _act(
            row, lambda actor: deny_request(_db(), row["id"], actor=actor, at=utc_now())
        )

    return app


def _db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = open_db(current_app.config["DB_PATH"])
    return g.db


def _outbox() -> Path:
    return Path(current_app.config["OUTBOX"])


def _csrf_token() -> str:
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return session["csrf_token"]


def _act(row: sqlite3.Row, action):
    actor = request.form.get("operator", "").strip()
    try:
        if not actor:
            raise ValueError("operator is required")
        action(actor)
    except (ValueError, DiscoveryError, LetterNotFound) as exc:
        flash(_sentence(exc))
    return _to_detail(row)


def _to_detail(row: sqlite3.Row):
    return redirect(url_for("detail", ref=row["external_ref"]), code=303)


def _intake_page(form: dict[str, str], error: str | None = None) -> str:
    # The account number is never sent back to the page.
    kept = {key: value for key, value in form.items() if key != "account_number"}
    if error and form.get("account_number"):
        error += " Enter the account number again, because it is never kept."
    return render_template(
        "intake.html",
        form=kept,
        error=error,
        request_types=MVP_REQUEST_TYPES,
        jurisdictions=JURISDICTIONS,
        zone=display_zone().key,
    )


def _local_time(value: str) -> datetime | None:
    """A browser date-time field has no zone, so read it in the display zone."""

    if not value:
        return None
    return datetime.fromisoformat(value).replace(tzinfo=display_zone())


def _sentence(exc: Exception) -> str:
    text = str(exc)
    return text[:1].upper() + text[1:].rstrip(".") + "."


def _as_of_from_request():
    try:
        return parse_as_of(request.args.get("as_of"))
    except ValueError:
        abort(400, "as_of must be a date like 2026-12-22.")


def _detail_page(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    events = list_events(conn, row["id"])
    discoveries = list_discoveries(conn, row["id"])
    inventory = load_inventory()
    phi_stores = {
        store_id: inventory.store(store_id)
        for store_id in inventory.phi_store_ids()
        if any(hit["store"] == store_id for hit in discoveries)
    }
    actions = _fulfillment_actions(conn, row["id"])
    exemptions = _exemptions_applied(conn, row["id"])
    letters = list_letters(conn, row["id"])
    waiting = _waiting_for_lead(conn, row, actions)
    pending = next(
        (letter for letter in letters if letter["approval_status"] == "pending_approval"), None
    )
    waiting_phi = {
        store_id: store
        for store_id, store in phi_stores.items()
        if any(proposal.store == store_id for proposal in waiting)
    }
    return {
        "row": row,
        "dates": request_dates(row, now=utc_now()),
        "events": events,
        "discoveries": discoveries,
        "phi_stores": phi_stores,
        "searched": any(event["event_type"] == "discovery_completed" for event in events),
        "actions": actions,
        "exemptions": exemptions,
        "letters": letters,
        "waiting": waiting,
        "waiting_phi": waiting_phi,
        "pending_letter": pending,
        "letter_types": LETTER_TYPES,
        "step": _next_step(row, actions, waiting, letters, pending),
    }


def _next_step(
    row: sqlite3.Row,
    actions: list[sqlite3.Row],
    waiting: list,
    letters: list[sqlite3.Row],
    pending: sqlite3.Row | None,
) -> dict | None:
    """The one primary action for this request, chosen from saved state."""

    status = row["status"]
    if status in ("identity_pending", "identity_failed") and not _letter_sent(letters, "denial"):
        pending_denial = _pending_of_type(letters, "denial")
        if status == "identity_failed" and pending_denial:
            return {"kind": "approve", "letter": pending_denial}
        return {"kind": "verify"}
    if status == "identity_verified" or (
        row["identity_status"] == "not_required" and status in ("received", "acknowledged")
    ):
        return {"kind": "discover"}
    if status == "closed":
        return {"kind": "closed"}
    if pending is not None:
        return {"kind": "approve", "letter": pending}
    if status == "pending_review" and waiting:
        return {"kind": "decide"}
    if status == "pending_review" and not actions:
        return {"kind": "fulfill"}
    if status == "pending_review" and actions:
        if _letter_sent(letters, "denial"):
            return {"kind": "deny"}
        return {"kind": "draft", "letter_type": "denial"}
    if status == "fulfilling":
        if _letter_sent(letters, "fulfillment"):
            return {"kind": "close"}
        return {"kind": "draft", "letter_type": "fulfillment"}
    if status == "identity_failed" and _letter_sent(letters, "denial"):
        return {"kind": "deny"}
    return None


def _waiting_for_lead(
    conn: sqlite3.Connection, row: sqlite3.Row, actions: list[sqlite3.Row]
) -> list:
    if row["request_type"] != "deletion" or row["status"] != "pending_review" or actions:
        return []
    if not row["escalated"]:
        return []
    return [
        proposal
        for proposal in propose(person_records(conn, row["id"]), load_rules())
        if proposal.needs_decision
    ]


def _fulfillment_actions(conn: sqlite3.Connection, request_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM fulfillment_actions WHERE request_id = ? ORDER BY id", (request_id,)
    ).fetchall()


def _exemptions_applied(conn: sqlite3.Connection, request_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM exemptions_applied WHERE request_id = ? ORDER BY id", (request_id,)
    ).fetchall()


def _letter_sent(letters: list[sqlite3.Row], letter_type: str) -> bool:
    return any(
        letter["type"] == letter_type
        and letter["approval_status"] == "approved"
        and letter["sent_at"]
        for letter in letters
    )


def _pending_of_type(letters: list[sqlite3.Row], letter_type: str) -> sqlite3.Row | None:
    return next(
        (
            letter
            for letter in letters
            if letter["type"] == letter_type and letter["approval_status"] == "pending_approval"
        ),
        None,
    )


def _fulfill(
    conn: sqlite3.Connection,
    row: sqlite3.Row,
    actor: str,
    rulings: dict[tuple[str, str], str],
) -> None:
    kind = row["request_type"]
    if rulings and kind != "deletion":
        raise ValueError("a privacy-lead ruling applies only to a deletion")
    if kind == "access":
        fulfill_access(conn, row["id"], actor=actor, at=utc_now(), outbox=_outbox())
    elif kind == "opt_out":
        fulfill_opt_out(conn, row["id"], actor=actor, at=utc_now())
    else:
        fulfill_deletion(conn, row["id"], actor=actor, at=utc_now(), rulings=rulings)


def _rulings_from_form() -> dict[tuple[str, str], str]:
    stores = request.form.getlist("store")
    keys = request.form.getlist("record_key")
    if not stores and not keys:
        return {}
    if len(stores) != len(keys):
        raise ValueError("each waiting record needs a ruling")
    decided: dict[tuple[str, str], str] = {}
    for index, (store, key) in enumerate(zip(stores, keys, strict=True)):
        store, key = store.strip(), key.strip()
        ruling = request.form.get(f"ruling_{index}", "").strip()
        if not store or not key or not ruling:
            raise ValueError("each waiting record needs a ruling")
        decided[(store, key)] = ruling
    return decided


def _letter_on_request(conn: sqlite3.Connection, row: sqlite3.Row, letter_id: int) -> sqlite3.Row:
    letter = get_letter(conn, letter_id)
    if letter["request_id"] != row["id"]:
        raise LetterNotFound(f"no letter {letter_id}")
    return letter


def _approve_on_request(
    conn: sqlite3.Connection, row: sqlite3.Row, letter_id: int, actor: str
) -> None:
    _letter_on_request(conn, row, letter_id)
    approve_letter(conn, letter_id, actor=actor, at=utc_now(), outbox=_outbox())


def _reject_on_request(
    conn: sqlite3.Connection, row: sqlite3.Row, letter_id: int, actor: str, reason: str
) -> None:
    _letter_on_request(conn, row, letter_id)
    reject_letter(conn, letter_id, actor=actor, at=utc_now(), reason=reason)


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=5000, debug=False)
