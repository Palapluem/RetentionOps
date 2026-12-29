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
