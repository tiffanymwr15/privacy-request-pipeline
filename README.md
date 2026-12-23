# Privacy Request Pipeline

A local request pipeline for **Fabledesk**, a fictional B2B help-desk vendor. One customer is **Acme Health**, a fictional telehealth company. Requests here are about data Fabledesk holds to run the product.

Synthetic data only. This project does not use real personal data, and it does not cover Acme's patient intake system.

![Demo: an access request fails its identity check, passes on the second try, and a search finds six records across four data stores.](docs/demo/preview.gif)

![Dashboard of 30 seeded requests, with acknowledgment and completion SLO breaches, the escalated deletion, and 24 days left on the hand-check request.](docs/demo/dashboard.png)

## Status

Milestone 4: a request can go from intake to close, and the queue can be seeded, counted, and exported. Access builds a package. Deletion applies written exemption rules. Opt-out turns off sale and sharing. Every letter needs a second person's approval before it is sent. Every step goes in an append-only audit log. The local web pages cover intake through close, flag records that may contain PHI, and show a dashboard of legal due dates, internal due dates, and days remaining as three separate fields.

Counting rules and the internal SLO numbers are in [docs/SLO_POLICY.md](docs/SLO_POLICY.md). The four synthetic stores are described in [docs/DATA_INVENTORY.md](docs/DATA_INVENTORY.md). The rules for keeping records after a deletion request are in [docs/DELETION_EXEMPTIONS.md](docs/DELETION_EXEMPTIONS.md).

## What happens to a request

1. **Intake.** Records the request, its legal and internal deadlines, its owner, and the first audit event. The region can suggest a jurisdiction, but a person has to confirm it.
2. **Identity check.** Access and deletion need the email and account number to match one account. The account number is compared and then dropped. Only pass or fail is saved. An opt-out skips this step.
3. **Discovery.** Searches all four stores. If one store cannot be searched, nothing is saved, so a partial search never looks finished. A support ticket hit is marked "May contain PHI", because an Acme Health ticket can quote patient intake details.
4. **Fulfillment.**
   - Access writes a package to `outbox/`, as JSON plus a readable summary. For each store, it quotes the inventory's purposes, sources, recipients, and retention.
   - Deletion deletes what no rule covers. An automatic rule keeps the rest and records why. A fraud signal is never kept automatically. The request is escalated, and nothing is deleted until a privacy lead decides.
   - Opt-out sets the sale and share flags and logs which partner would be told. Nothing is sent.
5. **Letters.** Acknowledgment, extension, fulfillment, and denial letters come from templates. The person who drafts a letter cannot approve it. Approval writes it to `outbox/` and marks it sent.
6. **Close.** A request closes as fulfilled or partially fulfilled after its fulfillment letter is sent, or as denied after a denial letter with reasons is sent.

Verification never moves a legal deadline. An extension moves it only when the extension notice is approved by the notice deadline, and only for request types that allow one. The committed files in `data/synthetic/` are never edited. Deletions and opt-outs are recorded in the database and applied when a store is read.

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

Seed 30 synthetic requests, then open the dashboard at http://127.0.0.1:5000/dashboard:

```text
.venv\Scripts\python -m dsr_pipeline.cli seed --as-of 2026-12-22
.venv\Scripts\python -m dsr_pipeline.app
.venv\Scripts\python -m dsr_pipeline.cli report --as-of 2026-12-22
.venv\Scripts\python -m dsr_pipeline.cli export-audit
```

The sample report from that seed is in [docs/sample-report.txt](docs/sample-report.txt). `DSR-2026-0001` is a CCPA/CPRA access request received on 1 December 2026. Receipt is day 0, so 45 calendar days later is 15 January 2027. On 22 December 2026 that is 24 days left. The same figures are at `/api/dashboard`. The audit log download is at `/audit.json`.

Open the other web pages at http://127.0.0.1:5000:

```text
.venv\Scripts\python -m dsr_pipeline.app
```

The request page is enough to fulfill, rule on an escalated deletion, draft and approve letters, and close or deny. The same rules as the command line apply: a second person approves each letter, and a request cannot close or be denied without that sent letter.

Or use the command line. Alex Rivera is a synthetic person who is in all four stores:

```text
.venv\Scripts\python -m dsr_pipeline.cli intake --type access --jurisdiction ccpa_cpra --email alex.rivera@fabledesk.example --name "Alex Rivera (synthetic)" --account-number FD-10042 --owner privacy-ops --operator demo
.venv\Scripts\python -m dsr_pipeline.cli list
.venv\Scripts\python -m dsr_pipeline.cli discover DSR-2026-0001 --operator demo
.venv\Scripts\python -m dsr_pipeline.cli fulfill DSR-2026-0001 --operator demo
.venv\Scripts\python -m dsr_pipeline.cli draft-letter DSR-2026-0001 --type fulfillment --operator demo
.venv\Scripts\python -m dsr_pipeline.cli approve-letter 1 --operator reviewer
.venv\Scripts\python -m dsr_pipeline.cli close DSR-2026-0001 --operator demo
.venv\Scripts\python -m dsr_pipeline.cli show DSR-2026-0001
```

Use the reference and letter number that the commands print if yours are different. Requests are saved in `dsr.db`, and packages and letters go to `outbox/`. Neither is committed. Delete both to start over. The escalated-deletion example is in [docs/DELETION_EXEMPTIONS.md](docs/DELETION_EXEMPTIONS.md).

The web pages have no sign-in and only listen on your own computer. The operator name is typed, not proven. A production version would need real accounts and roles.
