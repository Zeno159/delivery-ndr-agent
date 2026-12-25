# Dellivery NDR Rescue

**Pilot discovery note · 23 December 2026 · Last-mile operations**

## Where the desk loses time

About 18% of cash-on-delivery orders fail on the first attempt. A 40-person desk in Gurugram handles non-delivery reports (NDRs). Staff call from a spreadsheet and reach about 35% of customers, often after the courier has marked the parcel for return to origin (RTO). Each return costs the brand ₹150–200 in freight.

The pilot asks whether earlier contact and one correct instruction in the transport management system (TMS) can prevent avoidable returns. Customers need a choice in their own language. Couriers need a reliable instruction before their next run. The desk needs control when automation cannot resolve a case. Operations and brands need evidence of delivery and cost.

## What the pilot covers

Prioritize rescheduling. Of 2,000 reports, 1,027 concern unreachable customers or later delivery requests. The failure reason guides the opening question. Read back the proposed change and obtain an explicit yes before writing it to the TMS.

| Failure | Customer decision and safeguard |
|---|---|
| Unreachable or later delivery requested | Confirm a date from today through three days ahead in India, excluding Sundays, and a morning, afternoon or evening slot. |
| Address issue | Collect the house number, street, landmark, city and PIN. Check serviceability before submitting a correction. |
| Cash unavailable | Offer a switch to prepaid. The TMS sends the link. Never infer payment from a mode change. |
| Refusal or disputed order | Respect the decision. Confirm the return before recording RTO. Close abusive chats politely without changing the shipment. |

Use one WhatsApp-style web chat per shipment in English, Hinglish, Hindi or Tamil. For the 613 reports without a language preference, open in simple English with language controls. Preserve the pending action across language changes. Operators can filter the live queue, inspect the shipment timeline and take over. They can edit approved replies subject to safety checks. Shipment changes use the same validation as the bot. Only an explicit release restores automation.

**Example.** A customer corrects “tomorrow evening” to “tomorrow morning.” Discard the evening proposal. Confirm the exact date and morning slot. If the TMS accepts it but the response disappears, the courier should still see just one morning booking.

**Out of scope** — Real-world messaging, voice calls, payment collection, parcel grouping, automatic opt-in and return reversal. Never promise refunds, discounts or free delivery.

<div style="break-before: page"></div>

## How operations will judge success

Count each eligible shipment once. Include permitted first and second attempts with open NDRs. Exclude pre-existing blocks and terminal shipments at intake. Keep later refusals, silence and handoffs in the denominator.

| Measure | Definition and goal |
|---|---|
| First outreach | Aim to post an opening within 30 minutes of each eligible failed attempt. Track views and replies separately. |
| Resolved | Customer confirms a valid slot, address correction or prepaid switch. Target median time from failure under two hours. Show the age of unresolved cases. |
| Rescued | TMS accepts that recovery. Headline rate is rescued shipments divided by eligible shipments. Also show rates among contacted and responding shipments. |
| Delivered | Require a downstream delivery event. Four-week target is over 70% successful deliveries among completed re-attempts. |
| RTO rate | Final returns divided by shipments with completed follow-up in the agreed pilot cohort. Confirm comparability with the 31% baseline before assessing the four-week target of less than 24%. |
| Cost per rescue | Divide total operating spend, including failed cases, by unique rescued shipments. Explain costs above ₹10. Report credits separately. |

## Risks and operating decisions

- **Duplicate bookings.** Reconcile missed events by polling within 30 requests per minute per key. Persist each confirmed action before sending it. If a response disappears, read the TMS timeline and reuse the same idempotency key only when a retry is safe. Hold conflicting actions for review.
- **Unwanted contact.** STOP blocks outreach immediately across brands. Show a passive status and sync the opt-out. The brief requires silence despite sample labels asking for an acknowledgement. Mask personal data in model inputs and logs.
- **Silence.** Send one reminder at 30 minutes and queue the case at 60 minutes total. Demo timings are 10 and 15 minutes. From 9 PM to 8 AM IST, keep in-chat outreach silent.
- **Conflicting instructions.** Only one operator or bot may act. Corrections invalidate stale confirmations. Escalate uncertain returns and unsupported changes.

**Week one.** Retain a small manual group and compare matched cohorts over equal periods. Review wrong bookings, opt-outs, queue age and language gaps daily. Pause affected automation after a duplicate booking or consent breach. Report replay results for the 300 examples separately from live delivery outcomes.

*Evidence comes from the client brief, kickoff transcript, pilot records and sandbox API description. Targets and proposed operating rules await live validation.*
