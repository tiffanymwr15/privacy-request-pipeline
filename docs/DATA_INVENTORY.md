# Fabledesk data inventory

Fabledesk is a fictional B2B help-desk product. Every person in `data/synthetic/` is invented. Email addresses use the reserved `fabledesk.example` domain. Names are marked `(synthetic)`.

The machine-readable inventory is [`config/inventory.yaml`](../config/inventory.yaml). This page is the version a reviewer can read in a few minutes. The four files stand in for systems. They are not production connectors.

## How a request finds records

Discovery matches on email and, when the request has one, the account number `FD-#####`.

Access and deletion use a deterministic identity check: the email must match one account-directory row, and the submitted account number must match that same row. That detail is the account number, not a created-month or a ticket id.

Opt-out of sale/sharing does not use that check. 11 CCR § 7026(d) says a verifiable consumer request is not required. Fabledesk asks for the email, which is enough to find the sale and share flags, and does not block the request on the account-number match.

Region values (`US-CA`, `DE`, `CA-ON`, and so on) are hints. They do not pick the legal clock by themselves. An operator confirms the jurisdiction at intake. That workflow is the next milestone.

## The four stores

| Store | File | Sensitivity | What it stands in for |
| --- | --- | --- | --- |
| Account directory | `data/synthetic/users.csv` | account | The Fabledesk account database |
| Product analytics | `data/synthetic/analytics_events.json` | usage | The product event stream |
| Support tickets | `data/synthetic/support_tickets.csv` | support_content | The ticket desk |
| Marketing list | `data/synthetic/marketing_list.csv` | marketing | The mailing and advertising list |

Alex Rivera (synthetic), `alex.rivera@fabledesk.example`, account `FD-10042`, is in all four stores. Riley Chen is only in the account directory. Lane Prospect is only on the marketing list and has no account number. Morgan Ellis has an open ticket (`TCK-5002`) whose service request is not finished. Avery Shah has `fraud_signal` set, which a later exemption rule can evaluate. Those rows are fixtures for the fulfillment milestone. Nothing is deleted or suppressed by this inventory.

## Categories, purposes, and recipients

| Store | Categories | Why Fabledesk has it | Who else receives it |
| --- | --- | --- | --- |
| Account directory | Identifiers, commercial information (plan), fraud-signal flag | Run the service and challenge a suspicious login | Parchment Mail (transactional email) |
| Product analytics | Internet or product activity (event name, time, page) | See which inbox features are used | Lantern Metrics |
| Support tickets | Customer support content | Finish the support request | Quill Archive, Parchment Mail |
| Marketing list | Identifiers and marketing preferences | Send mail the person asked for, and share with an ad partner when the flags allow it | Parchment Mail, Cedar Ads |

Parchment Mail, Lantern Metrics, Quill Archive, and Cedar Ads are fictional. Cedar Ads is the only one marked as a sale or share recipient. The others are processors.

## Retention

These windows are Fabledesk policy for the fiction. They are not statutory retention periods.

| Store | Policy |
| --- | --- |
| Account directory | Life of the subscription, then 30 days, unless an exemption keeps a field |
| Product analytics | 14 months from the event |
| Support tickets | Until the request is done, then 24 months after close. An open ticket stays while that service request is open |
| Marketing list | Until the row is suppressed, or 3 years after signup, whichever comes first |

## What this inventory is not

It is not a live record of processing, and it is not synced to a production system. Access packages in a later milestone should quote these purposes, categories, recipients, and retention lines instead of free-typed disclosures.
