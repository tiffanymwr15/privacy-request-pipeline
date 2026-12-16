# Privacy Request Pipeline

A local request pipeline for **Fabledesk**, a fictional B2B help-desk vendor. One customer is **Acme Health**, a fictional telehealth company. Requests here are about data Fabledesk holds to run the product.

Synthetic data only. This project does not use real personal data, and it does not cover Acme's patient intake system.

![Demo: an access request fails its identity check, passes on the second try, and a search finds six records across four data stores.](docs/demo/preview.gif)

## Status

Milestone 2: a request can be recorded, identity-checked, and searched for across four data stores, from the command line or a local web page. Every step goes in an append-only audit log. Fulfillment, deletion exemptions, letters, and the reporting dashboard are not built yet.

Counting rules and the internal SLO numbers are in [docs/SLO_POLICY.md](docs/SLO_POLICY.md). The four synthetic stores are described in [docs/DATA_INVENTORY.md](docs/DATA_INVENTORY.md).

## What happens to a request

1. **Intake.** Records the request, its legal and internal deadlines, its owner, and the first audit event. The region can suggest a jurisdiction, but a person has to confirm it.
2. **Identity check.** Access and deletion need the email and account number to match one account. The account number is compared and then dropped. Only pass or fail is saved. An opt-out skips this step.
3. **Discovery.** Searches all four stores. If one store cannot be searched, nothing is saved, so a partial search never looks finished.

Verification never moves a legal deadline, and a denied request cannot be closed without an approved letter.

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

Open the web pages at http://127.0.0.1:5000:

```text
.venv\Scripts\python -m dsr_pipeline.app
```

Or use the command line. Alex Rivera is a synthetic person who is in all four stores:

```text
.venv\Scripts\python -m dsr_pipeline.cli intake --type access --jurisdiction ccpa_cpra --email alex.rivera@fabledesk.example --name "Alex Rivera (synthetic)" --account-number FD-10042 --owner privacy-ops --operator demo
.venv\Scripts\python -m dsr_pipeline.cli list
.venv\Scripts\python -m dsr_pipeline.cli discover DSR-2026-0001 --operator demo
.venv\Scripts\python -m dsr_pipeline.cli show DSR-2026-0001
```

Use the reference that `intake` prints if yours is different. Requests are saved in `dsr.db`, which is not committed. Delete that file to start over.

The web pages have no sign-in and only listen on your own computer. The operator name is typed, not proven. A production version would need real accounts and roles.
