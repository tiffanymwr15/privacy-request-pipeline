# Fabledesk deletion exemptions

This is Fabledesk's written policy for keeping records after a deletion request. Fabledesk is fictional, and so are its record types. The cited sources are real. The wording of each rule is Fabledesk's summary, not statutory text, and this page is not legal advice.

The rules the code applies are in [`config/exemptions.yaml`](../config/exemptions.yaml). This page explains them.

## How a deletion is decided

1. Discovery finds the requester's records in the four stores.
2. Each record is checked against the rules below, in order. The first rule that matches decides it. A record no rule matches is deleted.
3. A rule marked **automatic** keeps the record without asking anyone.
4. A rule marked **privacy lead** keeps nothing on its own. The request is flagged as escalated, nothing is deleted, and it waits until a named person rules on each of those records: retain or delete.
5. Every kept record gets a rule id, a store, a rationale with the cited basis, and the name of who decided (`system` for an automatic rule). Those go in `exemptions_applied` and `fulfillment_actions`.
6. The result is one of three:
   - **Fulfilled:** nothing was kept.
   - **Partially fulfilled:** some records were deleted, and some were kept.
   - **Denied:** every record was kept. The request then needs an approved denial letter with the reasons before it can close.

The letter to the requester lists what was deleted and, for each rule, what was kept, why, the basis, and until when.

Deletion never edits the files in `data/synthetic/`. The pipeline records each deletion and minimization in the `store_changes` table, and every later read of a store applies them. A deleted account cannot pass a later identity check, and a later search does not find deleted records.

## The rules

### EX-SERVICE: Open service request (automatic)

**Applies to:** a support ticket that is still open, and the account it belongs to.

**Why:** Fabledesk needs the ticket and the account to finish the service request the person asked for.

**Kept:** the whole record, until the ticket closes. A new deletion request can then remove it.

| Jurisdiction | Basis |
| --- | --- |
| CCPA/CPRA | [Cal. Civ. Code § 1798.105(d)(1)](https://leginfo.legislature.ca.gov/faces/codes_displaySection.xhtml?lawCode=CIV&sectionNum=1798.105.): keep what is needed to provide a good or service the consumer requested. |
| GDPR | [Art. 17(1)(a)](https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX%3A32016R0679) applies once the data are no longer necessary for their purpose. They are still necessary while the service request is open. |
| PIPEDA | [Schedule 1, Principle 4.5.3](https://laws-lois.justice.gc.ca/eng/acts/P-8.6/FullText.html): destroy personal information once it is no longer required for the identified purpose. |

### EX-SECURITY: Fraud signal on the account (privacy lead)

**Applies to:** an account with the fraud-signal flag set.

**Why:** keeping the account number and the flag lets security challenge the account if it is used again.

**Kept, if the privacy lead rules retain:** only `account_number` and `fraud_signal`. The name, email, and the rest of the row are cleared. The window is 12 months after the decision. That window is Fabledesk policy, not a statute. Expiry is not automated in this demo.

**Why a person decides:** each basis turns on a judgment. The CCPA asks whether keeping the data is reasonably necessary and proportionate. The GDPR has no security exception in Art. 17(3), so keeping the flag depends on legitimate grounds weighed against the request. PIPEDA asks how long the data is still needed. Keeping security data against a deletion request is the contested call, so this rule never keeps a record without a named person deciding.

| Jurisdiction | Basis |
| --- | --- |
| CCPA/CPRA | [Cal. Civ. Code § 1798.105(d)(2)](https://leginfo.legislature.ca.gov/faces/codes_displaySection.xhtml?lawCode=CIV&sectionNum=1798.105.): keep what is reasonably necessary and proportionate to help ensure security and integrity. |
| GDPR | No security exception in Art. 17(3). A privacy lead weighs legitimate grounds against the request. |
| PIPEDA | Schedule 1, Principle 4.5: keep personal information only as long as needed for the identified purpose. |

## Worked examples

All four people are synthetic. Their records are in `data/synthetic/`.

| Person | Records found | Result |
| --- | --- | --- |
| Alex Rivera | Account, 3 product events, 1 closed ticket, 1 marketing row | **Fulfilled.** All 6 deleted. No rule matches. |
| Morgan Ellis | Account, 1 product event, open ticket `TCK-5002`, 1 marketing row | **Partially fulfilled.** The event and the marketing row are deleted. The account and the open ticket are kept under EX-SERVICE. |
| Casey Moreno | Account, open ticket `TCK-5006` | **Denied.** Both records are kept under EX-SERVICE. A denial letter explains why and when to ask again. |
| Avery Shah | Flagged account, 1 product event, 1 closed ticket, 1 marketing row | **Escalated.** Nothing is deleted until a privacy lead rules on the account. If the lead rules retain, the request is partially fulfilled and only the account number and flag remain. If the lead rules delete, all four records go. |

The same Avery example can be run from the request page: record the deletion, search, apply the deletion rules, save the privacy-lead ruling, draft the fulfillment letter, have a second person approve it, then close. From the command line:

```text
.venv\Scripts\python -m dsr_pipeline.cli intake --type deletion --jurisdiction ccpa_cpra --email avery.shah@fabledesk.example --name "Avery Shah (synthetic)" --account-number FD-10047 --owner privacy-ops --operator sam
.venv\Scripts\python -m dsr_pipeline.cli discover DSR-2026-0001 --operator sam
.venv\Scripts\python -m dsr_pipeline.cli fulfill DSR-2026-0001 --operator sam
.venv\Scripts\python -m dsr_pipeline.cli fulfill DSR-2026-0001 --operator lead --decide users:avery.shah@fabledesk.example=retain
```

## What this policy does not cover

- **Other exemptions.** The other § 1798.105(d) grounds and the other Art. 17(3) grounds are not encoded. A legal-obligation rule, such as invoice retention, would need a real retention requirement to cite, so this demo does not invent one.
- **Expiry.** A kept record stays until another request removes it. Nothing expires on its own.
- **Backups, warehouses, and processors.** Deletion applies only to the four in-repo stores.
- **Patient details in tickets.** An Acme Health ticket can quote intake details. The rules treat that text like any other ticket text. A real deployment would also need the terms in Fabledesk's agreement with Acme Health.
- **Legal review.** A privacy lead's ruling is recorded. It is not checked by counsel.
