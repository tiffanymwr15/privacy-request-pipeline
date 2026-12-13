"""Print three hand-checked receipts, one per jurisdiction.

The dates below were checked against the citations in config/jurisdictions.yaml
before this script was committed. It exits non-zero if the engine drifts.
"""

from datetime import datetime, timezone

from dsr_pipeline.deadlines import compute_deadlines

SAMPLES = (
    {
        "title": "GDPR access",
        "why": (
            "Art. 12(3): 1 January corresponds to 1 February. "
            "Three months from 1 January is 1 April. "
            "The internal ack SLO is 3 business days: 2 January, 5 January, 6 January. "
            "The completion SLO is 5 calendar days before 1 February."
        ),
        "received": "2026-01-01T15:00:00Z",
        "jurisdiction": "gdpr",
        "request_type": "access",
        "expect": {
            "receipt_date": "2026-01-01",
            "legal_due_on": "2026-02-01",
            "statutory_ack_due_on": None,
            "extension_notice_due_on": "2026-02-01",
            "extended_legal_due_on": "2026-04-01",
            "slo_due_on": "2026-01-27",
            "slo_ack_due_on": "2026-01-06",
        },
    },
    {
        "title": "CCPA/CPRA deletion",
        "why": (
            "2 March 2026 plus 45 calendar days is 16 April. "
            "Plus 90 calendar days is 31 May. "
            "Ten business days after 2 March, skipping weekends, is 16 March. "
            "No holiday in config/holidays.yaml falls inside that ack window."
        ),
        "received": "2026-03-02T15:00:00Z",
        "jurisdiction": "ccpa_cpra",
        "request_type": "deletion",
        "expect": {
            "receipt_date": "2026-03-02",
            "legal_due_on": "2026-04-16",
            "statutory_ack_due_on": "2026-03-16",
            "extension_notice_due_on": "2026-04-16",
            "extended_legal_due_on": "2026-05-31",
            "slo_due_on": "2026-04-11",
            "slo_ack_due_on": "2026-03-05",
        },
    },
    {
        "title": "CCPA/CPRA opt-out, same receipt",
        "why": (
            "15 business days after 2 March 2026 is 23 March, not 15 calendar days. "
            "The opt-out SLO is 5 business days, 9 March. "
            "Section 7026(f)(1) does not add a 45-day extension."
        ),
        "received": "2026-03-02T15:00:00Z",
        "jurisdiction": "ccpa_cpra",
        "request_type": "opt_out",
        "expect": {
            "receipt_date": "2026-03-02",
            "legal_due_on": "2026-03-23",
            "statutory_ack_due_on": None,
            "extension_notice_due_on": None,
            "extended_legal_due_on": None,
            "slo_due_on": "2026-03-09",
            "slo_ack_due_on": "2026-03-05",
        },
    },
    {
        "title": "PIPEDA access",
        "why": (
            "1 June 2026 plus 30 calendar days is 1 July. "
            "Plus 60 calendar days is 31 July. "
            "A response on 1 July is still inside s. 8(3). 2 July is a deemed refusal "
            "unless a valid extension moved the limit to 31 July."
        ),
        "received": "2026-06-01T15:00:00Z",
        "jurisdiction": "pipeda",
        "request_type": "access",
        "expect": {
            "receipt_date": "2026-06-01",
            "legal_due_on": "2026-07-01",
            "statutory_ack_due_on": None,
            "extension_notice_due_on": "2026-07-01",
            "extended_legal_due_on": "2026-07-31",
            "slo_due_on": "2026-06-26",
            "slo_ack_due_on": "2026-06-04",
        },
    },
)


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def _show(value: object) -> str:
    if value is None:
        return "none"
    iso = getattr(value, "isoformat", None)
    if callable(iso):
        return iso()
    return str(value)


def main() -> None:
    print("Fabledesk deadline samples")
    print("Display zone: America/New_York. Stored instants are UTC, end of the local due date.")
    print("Receipt date is day 0. Calendar deadlines are that many days later.")
    print()
    failures: list[str] = []
    for sample in SAMPLES:
        result = compute_deadlines(
            _parse(sample["received"]),
            sample["jurisdiction"],
            sample["request_type"],
        )
        print(sample["title"])
        print(f"  received_at (UTC):        {sample['received']}")
        print(f"  receipt_date:             {result.receipt_date.isoformat()}")
        print(f"  legal_due_on:             {result.legal_due_on.isoformat()}")
        print(f"  legal_due_at (UTC):       {result.legal_due_at.strftime('%Y-%m-%dT%H:%M:%SZ')}")
        print(f"  statutory_ack_due_on:     {_show(result.statutory_ack_due_on)}")
        print(f"  extension_notice_due_on:  {_show(result.extension_notice_due_on)}")
        print(f"  extended_legal_due_on:    {_show(result.extended_legal_due_on)}")
        print(f"  slo_due_on:               {result.slo_due_on.isoformat()}")
        print(f"  slo_ack_due_on:           {result.slo_ack_due_on.isoformat()}")
        print(f"  basis:                    {result.basis}")
        print(f"  hand check:               {sample['why']}")
        print()
        for field, expected in sample["expect"].items():
            actual = _show(getattr(result, field))
            wanted = "none" if expected is None else expected
            if actual != wanted:
                failures.append(f"{sample['title']} {field}: expected {wanted}, got {actual}")
    if failures:
        print("Hand check failed:")
        for line in failures:
            print(f"  {line}")
        raise SystemExit(1)
    print("Hand check matches the engine.")


if __name__ == "__main__":
    main()
