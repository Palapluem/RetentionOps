# RetentionOps delivery monitoring

A batch can arrive on time and match its export while an upstream feed is still incomplete.

## Language

**Coverage target**: The last calendar day a scheduled delivery must cover, set independently of what arrives.

**Delivery deadline**: The last calendar day on which the recipient expects to receive the delivery for a **coverage target**. The check runs at the close of the **observation day**.

**Observation day**: The calendar day for which an operator assesses delivery. It is distinct from the prediction cutoff and the label evaluation freeze.

**Export watermark**: The producer's declared last complete day for the selected export. It does not establish that each upstream feed was captured.

**Feed watermark**: The last day an upstream control independently reports as covered for one feed in the delivery. An idle feed can have a current watermark, while a busy one can be behind.
_Avoid_: Last event date, last update, last successful training run

**Receipt match**: Agreement between a producer export and the copy received, under the selected receipt contract. It establishes neither timeliness nor upstream completeness.

**Delivery observation**: Evidence for one expected source and **coverage target** on an **observation day**. A confirmed absence is an observation. An unperformed check is not.

**Quality action**: The recommended response to the findings in one **delivery observation**. Meeting all recorded checks does not authorize a new publication.

**Quarantine reference**: The identity of a held or rejected delivery, retained with its reasons. It does not refer to the currently published scores or to a copy of the affected rows.

**First alert**: The first recorded occurrence of a finding for a source and **coverage target** under one policy. It is not proof that a person received a notification.
