# Fabledesk data inventory

Fabledesk is a fictional B2B help-desk vendor. Acme Health, a fictional telehealth company, is a customer. Requests in this inventory are about data Fabledesk holds to run the product. They do not cover Acme's patient intake system. Every person in `data/synthetic/` is invented. Email addresses use the reserved `fabledesk.example` domain. Names are marked `(synthetic)`.

The machine-readable inventory is [`config/inventory.yaml`](../config/inventory.yaml). This page is the version a reviewer can read in a few minutes. The four files stand in for systems. They are not production connectors.

## How a request finds records

Discovery matches on email. For a verified requester it also uses the account number on file, but only for records that have no email. A record with a different email on the same account belongs to another person, so it is left out.

Access and deletion use a deterministic identity check: the email must match one account-directory row, and the submitted account number must match that same row. That detail is the account number, not a created-month or a ticket id. The submitted number is compared and then dropped. The request database keeps the field names and pass or fail. If the check is repeated, the requester gives the number again.

Opt-out of sale/sharing does not use that check. 11 CCR § 7026(d) says a verifiable consumer request is not required. Fabledesk asks for the email, which is enough to find the sale and share flags, and does not block the request on the account-number match.

Region values (`US-CA`, `DE`, `CA-ON`, and so on) are hints. They do not pick the legal clock by themselves. Intake may suggest a jurisdiction from the region, and an operator has to confirm it. Regions where the answer is unclear, such as Quebec, get no suggestion.

## The four stores

| Store | File | Sensitivity | What it stands in for |
| --- | --- | --- | --- |
| Account directory | `data/synthetic/users.csv` | account | The Fabledesk account database |
| Product analytics | `data/synthetic/analytics_events.json` | usage | The product event stream |
| Support tickets | `data/synthetic/support_tickets.csv` | support_content | The ticket desk |
| Marketing list | `data/synthetic/marketing_list.csv` | marketing | The mailing and advertising list |

Alex Rivera (synthetic), `alex.rivera@fabledesk.example`, account `FD-10042`, is in all four stores. Riley Chen is only in the account directory. Lane Prospect is only on the marketing list and has no account number. Morgan Ellis has an open ticket (`TCK-5002`) whose service request is not finished. Casey Moreno has only an account and an open ticket (`TCK-5006`). Avery Shah has `fraud_signal` set. The [deletion exemptions](DELETION_EXEMPTIONS.md) use these rows as worked examples.

These files are never edited. Deletion and opt-out are recorded in the `store_changes` table of the request database, and every read of a store applies them. Delete `dsr.db` and the stores are back to the files.

## Categories, purposes, and recipients

| Store | Categories | Why Fabledesk has it | Who else receives it |
| --- | --- | --- | --- |
| Account directory | Identifiers, commercial information (plan), fraud-signal flag | Run the service and challenge a suspicious login | Parchment Mail (transactional email) |
| Product analytics | Internet or product activity (event name, time, page) | See which inbox features are used | Lantern Metrics |
| Support tickets | Customer support content. A body can quote Acme Health intake details | Finish the support request, and keep that ticket text | Quill Archive, Parchment Mail |
| Marketing list | Identifiers and marketing preferences | Send mail the person asked for, and share with an ad partner when the flags allow it | Parchment Mail, Cedar Ads |

Acme staff open tickets when they need help with the product. A ticket can quote intake details, such as a patient id or a reason for visit. That quoted text is protected health information stored in Fabledesk's ticket file. The sample tickets in `data/synthetic/support_tickets.csv` do not include it. Access and deletion of a ticket still apply only to that file.

Every store in `config/inventory.yaml` sets `may_contain_phi`. Only support tickets set it to true, and that store also has a `phi_note` saying how to handle the text. When a ticket is found, the request page, `show`, and the privacy-lead list mark it "May contain PHI". The discovery event records which stores were flagged by name, never the ticket text. The access package marks the store and adds a line about health information. The flag is a handling warning. It is not a HIPAA deadline, and it does not change which records are deleted or kept.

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

It is not a live record of processing, and it is not synced to a production system. Access packages quote these purposes, categories, sources, recipients, and retention lines from `config/inventory.yaml`, not free-typed disclosures.
