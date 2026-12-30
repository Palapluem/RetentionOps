# RetentionOps delivery and renewal review

A batch can arrive on time and match its export while an upstream feed is still incomplete.
A missing renewal in such a batch does not establish churn.

## Language

### Renewal review

**Renewal opportunity**: One expiring entitlement for which a subscriber could renew. A payment for a different term does not settle this opportunity.

**Prediction cutoff**: The instant that fixes who is at risk and what can be known about them for a prediction. It need not coincide with expiry.

**Grace end**: The last instant when a settlement can qualify for a **renewal opportunity** under the agreed business rule.

**Evaluation freeze**: The last instant of knowledge used to adjudicate outcomes for a particular evaluation. It does not move the **prediction cutoff**.

**Label availability**: When the evidence required for a particular outcome version was available, including the **grace end**, confirmation of coverage and relevant corrections.

**Label deadline**: The last day on which an outcome may become available for a particular cohort to be used. A label first available on that day is on time.

### Queue review

**Published queue**: The highest-ranked part of the currently published scored population at a chosen review capacity. Filtering narrows this group without admitting lower-ranked people.

**Queue handoff**: A reference to a **published queue** and, optionally, the latest **delivery observation**. It identifies the evidence to review, not permission to act on it.

### Incremental delivery

**Availability batch**: All revisions the producer says first became usable after the previous **export watermark** and through the new one. The first batch covers the entire history through its watermark. A later batch can be empty.

**Intake checkpoint**: The identity of an ordered chain of accepted **availability batches** for one source. It is not a model version or a **feed watermark**.

**Sealed export**: The complete revision history assembled from an **intake checkpoint** and matched to the producer's full export for a particular **evaluation freeze**. It is not a decision to publish scores.

### Delivery monitoring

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
