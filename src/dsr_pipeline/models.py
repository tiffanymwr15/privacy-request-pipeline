"""Shared values for the request schema.

The SQLite checks in db.py are built from these tuples. Add a value here
before using it in application code.
"""

REQUEST_TYPES = ("access", "deletion", "opt_out", "correction", "portability")
MVP_REQUEST_TYPES = ("access", "deletion", "opt_out")
JURISDICTIONS = ("gdpr", "ccpa_cpra", "pipeda")

# Side conditions (extension, escalation, SLO breach, deemed refusal) are
# columns or derived flags, not extra statuses.
STATUSES = (
    "received",
    "acknowledged",
    "identity_pending",
    "identity_verified",
    "identity_failed",
    "discovery",
    "pending_review",
    "fulfilling",
    "closed",
)

IDENTITY_STATUSES = ("not_required", "pending", "verified", "failed")
EXTENSION_STATUSES = ("none", "notified")
OUTCOMES = ("fulfilled", "partially_fulfilled", "denied", "withdrawn")
FULFILLMENT_ACTIONS = ("export", "delete", "retain_exempt", "opt_out")
APPROVAL_STATUSES = ("pending_approval", "approved", "rejected")
IDENTITY_RESULTS = ("pass", "fail")
# How a fulfilled request changed a record. The synthetic files are never edited.
STORE_CHANGES = ("deleted", "minimized", "opted_out")

LETTER_TYPES = ("acknowledgment", "extension", "fulfillment", "denial")
# Letters that can end a request. An acknowledgment or an extension notice cannot.
CLOSING_LETTER_TYPES = ("fulfillment", "denial")
