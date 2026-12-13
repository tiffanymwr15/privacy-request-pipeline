# Privacy Request Pipeline

A local request pipeline for **Fabledesk**, a fictional B2B help-desk product.

Synthetic data only. This project does not use real personal data.

## Status

Milestone 1: data inventory, SQLite schema, and the deadline engine. Intake and fulfillment are not built yet.

Counting rules and the internal SLO numbers are in [docs/SLO_POLICY.md](docs/SLO_POLICY.md). The four synthetic stores are described in [docs/DATA_INVENTORY.md](docs/DATA_INVENTORY.md).

## Time to fix problems is built in

The law sets the latest a response can go out. Fabledesk sets its own earlier targets on purpose, so a problem shows up while there is still time to fix it.

| Internal target | Why it is set there |
| --- | --- |
| Acknowledge every request within 3 business days | Shows the request was not lost. Leaves 7 business days before California's 10-business-day limit. |
| Finish access and deletion 5 calendar days before the legal due date | Leaves room for a final review, letter approval, or a late surprise. |
| Meet that 5-day buffer 90% of the time | Allows for a few hard cases. The 90% applies to the internal target, never to the legal deadline. |
| Finish opt-outs within 5 business days | California says to act as soon as feasibly possible. Its 15 business days are the outer limit. |
| Escalate at 7 calendar days left, or 3 business days for opt-outs | Flags the request for a privacy lead before the legal deadline passes. |

These numbers are a program choice, not a legal requirement. They are starting points, and a real team would adjust them using its own turnaround data. A company day off can move an internal target, but it never moves a legal deadline.

## Quick start

```text
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -c "import dsr_pipeline"
.venv\Scripts\python -m pytest
.venv\Scripts\python scripts\print_sample_deadlines.py
```
