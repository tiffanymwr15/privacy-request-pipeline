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
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from dsr_pipeline.db import default_db_path, open_db
from dsr_pipeline.discovery import DiscoveryError, run_discovery
from dsr_pipeline.display import (
    day_text,
    days_left_phrase,
    days_left_text,
    display_zone,
    label,
    moment_text,
    request_dates,
)
from dsr_pipeline.intake import create_request
from dsr_pipeline.inventory import load_inventory
from dsr_pipeline.jurisdictions import suggest_jurisdiction
from dsr_pipeline.models import JURISDICTIONS, MVP_REQUEST_TYPES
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


def create_app(db_path: str | Path | None = None) -> Flask:
    app = Flask(
        __name__,
        template_folder=str(repo_root() / "templates"),
        static_folder=str(repo_root() / "static"),
    )
    app.config.update(
        DB_PATH=str(db_path or default_db_path()),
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
        events = list_events(_db(), row["id"])
        discoveries = list_discoveries(_db(), row["id"])
        inventory = load_inventory()
        phi_stores = {
            store_id: inventory.store(store_id)
            for store_id in inventory.phi_store_ids()
            if any(hit["store"] == store_id for hit in discoveries)
        }
        return render_template(
            "detail.html",
            row=row,
            dates=request_dates(row, now=utc_now()),
            events=events,
            discoveries=discoveries,
            phi_stores=phi_stores,
            searched=any(event["event_type"] == "discovery_completed" for event in events),
        )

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

    return app


def _db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = open_db(current_app.config["DB_PATH"])
    return g.db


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
    except (ValueError, DiscoveryError) as exc:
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


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=5000, debug=False)
