# Deadline and SLO policy

This note records the counting choices for the Fabledesk deadline engine. It is an operating policy for a fictional company. It is not legal advice, and it is not a claim that Fabledesk is compliant with GDPR, CCPA/CPRA, or PIPEDA.

The numbers live in [`config/jurisdictions.yaml`](../config/jurisdictions.yaml) and [`config/slo.yaml`](../config/slo.yaml). `deadlines.py` reads those files. Citations are on each rule.

## Clocks the engine implements

| Clock | When it starts | Acknowledgment | Legal due | Extension |
| --- | --- | --- | --- | --- |
| GDPR access, deletion, and the Art. 21 opt-out path | Receipt date | No separate 10-day statute. Internal SLO still applies | One calendar month (corresponding date) | Two further months. Extended due is three calendar months from the receipt date. Notice is due within the first month |
| CCPA/CPRA know, delete, correct | Receipt date. Verification does not move it | 10 business days (11 CCR § 7021(a)) | 45 calendar days | One extra 45 calendar days, 90 from receipt, if notice goes out within the first 45 |
| CCPA/CPRA opt-out of sale/sharing | Receipt date | Not the § 7021(a) 10-day rule | 15 business days (11 CCR § 7026(f)(1)) | No 45-day-style extension |
| PIPEDA access | Receipt date | No 10-day analogue in s. 8 | 30 calendar days | Up to 30 more days. Notice, with the new limit, the reasons, and the right to complain, is due within 30 days. A miss is a deemed refusal (s. 8(5)) |
| PIPEDA deletion or opt-out | Receipt date | Internal SLO only | Same 30-day counts, as an operating choice | Same notice shape. A miss is overdue. It is not labeled a s. 8(5) deemed refusal |

Display dates use `America/New_York`. The database stores UTC. The receipt date is the New York calendar date of `received_at`, so 23:00 UTC on 1 December stays 1 December, and 04:00 UTC on 2 December is still 1 December in New York.

## Counting rules

The receipt date is day 0. A 45-day deadline is 45 calendar days later. A response that day is on time. The next day is late. Weekends count on calendar-day clocks, and those dates are not moved because they fall on a weekend or a holiday.

11 CCR § 7021(b) says the 45-day period begins on the day the request is received, regardless of how long verification takes. It does not say the receipt day is day 1 of the 45. Fabledesk reads that sentence as "start at receipt, not at verification," and counts 45 days after the receipt date. That also matches the usual exclude-the-first-day reading in Cal. Civ. Proc. Code § 12, which is a general civil rule, not a CCPA section.

Business days are Monday through Friday, excluding [`config/holidays.yaml`](../config/holidays.yaml). The receipt date is not day 1 of a business-day count either. When a holiday falls on a weekend, legal clocks follow Cal. Gov. Code § 6701: the listed holidays move from Sunday to Monday, and only Veterans Day moves from Saturday to Friday. Company closures are marked `company_closure: true`. They are the Friday after Thanksgiving and the Friday before any other Saturday holiday. Only the internal SLO clocks and escalation skip them. A legal deadline never moves because Fabledesk took a day off. The holiday list is documented in that file, including the weekend-observance rule and the lunar dates the file does not auto-calculate.

GDPR "one month" uses the corresponding calendar date. 1 January is due 1 February. 31 January is due 28 February, or 29 February in a leap year. 31 March is due 30 April. An extension is three calendar months from the same receipt date. 7 August has an extension notice due 7 September and an extended due date of 7 November.

That month method is the UK ICO's operational reading. It is guidance, not the text of Article 12. Article 12 also does not say to move a due date that falls on a weekend or holiday. The ICO does. `adjust_to_next_working_day` is **false** for GDPR. Set it true on a single calculation only when you want to show the ICO practice. It is not the default, and it is not applied to CCPA or PIPEDA calendar-day clocks.

An ICO-style pause until identity documents arrive is not implemented. The GDPR path clocks from receipt, which keeps it from being looser than Article 12(3) and keeps it consistent with the CCPA rule that verification does not extend the deadline.

## Internal SLOs

Legal due dates are the ceiling. The program targets are tighter.

- Acknowledge every request within **3 business days**.
- Finish access and deletion at least **5 calendar days** before the effective legal due date. The program target is **90 percent** of those requests inside that buffer.
- Finish opt-out of sale/sharing within **5 business days**.
- Escalate access and deletion when **7 calendar days** or fewer remain on the effective legal due date.
- Escalate opt-out when **3 business days** or fewer remain.
- Do not treat an extension as healthy unless the notice went out on or before the notice deadline.

If an extension is applied, the effective legal due date moves, and the 5-day buffer is measured from that later date. Until the extension is applied, the buffer is measured from the original legal due date.

The dashboard should keep legal due, SLO due, and days remaining as three different fields. A request can miss the internal SLO and still be inside the legal deadline. The seed set, when it lands, should show that on purpose.

## Deemed refusal

Only a PIPEDA **access** request that is still open after its effective limit is a deemed refusal under s. 8(5). On the due date itself the request is not yet deemed refused. The next day it is. With a valid extension, the limit is day 60 (receipt plus 60 calendar days), not day 30.

PIPEDA deletion and opt-out use the same day counts so they are not left without a due date. Section 8 is an access rule, so those misses stay "overdue" and do not flip the deemed-refusal flag.
