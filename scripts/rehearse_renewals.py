"""Work the fixed ROP-040 synthetic examples without accepting data or granting access."""

import json
import sys
from datetime import date, timedelta
from typing import NamedTuple

EXPIRIES = (date(2026, 6, 30), date(2026, 7, 31), date(2026, 8, 31), date(2026, 9, 30))
FREEZE = date(2026, 11, 3)
LEAD = 7
GRACE = 30


def calendar(lead: int) -> list[dict]:
    predictions = [expiry - timedelta(days=lead) for expiry in EXPIRIES]
    deadlines = [*predictions[1:], FREEZE]
    rows = []
    for expiry, prediction, deadline in zip(EXPIRIES, predictions, deadlines, strict=True):
        earliest = expiry + timedelta(days=GRACE)
        rows.append(
            {
                "expiry": str(expiry),
                "prediction": str(prediction),
                "earliest": str(earliest),
                "deadline": str(deadline),
                "slack_days": (deadline - earliest).days,
            }
        )
    return rows


class Revision(NamedTuple):
    # Calendar days relative to the same scheduled expiry, not the prediction.
    state: str
    effective: int
    known: int | None


# Each inner tuple is one fact in revision order. Separate tuples are distinct facts.
History = tuple[Revision, ...]
PLAN_STATES = {"paid", "trial", "prepaid_next_term", "void"}
PAID = {"settled", "reinstated_paid"}
UNCLEAR = {"unlinked", "disputed"}
OUTCOME_STATES = PAID | UNCLEAR | {"reversed", "other_opportunity", "failed", "stop_auto_renew"}
PLAN = (Revision("paid", -20, -20),)
PAYMENT = (Revision("settled", 5, 5),)
VOIDED = (*PAYMENT, Revision("reversed", 5, 32))
CANCEL = (Revision("stop_auto_renew", -2, -2),)


class Example(NamedTuple):
    outcomes: tuple[History, ...] = ()
    plans: tuple[History, ...] = (PLAN,)
    coverage: tuple[int, int] | None = (30, 30)  # through, first confirmed on
    history_through: int | None = 34
    freeze: int = 34


EXAMPLES = {
    "P1": Example(plans=((Revision("paid", -20, -7),),)),
    "P2": Example(plans=((Revision("paid", -20, -6),),)),
    "P3": Example(plans=((Revision("paid", -7, -7),),)),
    "P4": Example(plans=((Revision("trial", -20, -20),),)),
    "P5": Example(plans=((Revision("prepaid_next_term", -20, -20),),)),
    "P6": Example(plans=(PLAN, PLAN)),
    "P7": Example(plans=(PLAN, (*PLAN, Revision("void", -20, -7)))),
    "P8": Example(plans=(PLAN, (*PLAN, Revision("void", -20, -6)))),
    "P9": Example(plans=((Revision("paid", -20, None),),)),
    "R1": Example(),
    "R2": Example(((Revision("settled", 0, 0),),)),
    "R3": Example(((Revision("settled", 30, 30),),)),
    "R4": Example(((Revision("settled", 31, 31),),)),
    "R5": Example((CANCEL,)),
    "R6": Example((CANCEL, (Revision("reinstated_paid", 7, 7),))),
    "R7": Example(((Revision("failed", 3, 3),),)),
    "R8": Example(((Revision("other_opportunity", 3, 3),),)),
    "R9": Example(((Revision("settled", -1, -1),),)),
    "V1": Example((VOIDED,)),
    "V2": Example((VOIDED, (Revision("settled", 12, 12),))),
    "V3": Example(((*PAYMENT, Revision("reversed", 5, 35)),)),
    "V4": Example(((Revision("settled", 30, 33),),)),
    "V5": Example(((*PAYMENT, Revision("settled", 31, 34)),)),
    "V6": Example(((Revision("settled", 31, 31), Revision("settled", 30, 34)),)),
    "V7": Example(((Revision("unlinked", 3, 3),),)),
    "V8": Example(((*PAYMENT, Revision("disputed", 5, 32)),)),
    "V9": Example(((Revision("settled", 5, None),),)),
    "T1": Example(freeze=29),
    "T2": Example(coverage=None),
    "T3": Example(coverage=(29, 29)),
    "T4": Example(coverage=(30, 32)),
    "T5": Example(coverage=(30, 35)),
    "T6": Example(history_through=33),
    "T7": Example((PAYMENT,), coverage=None),
    "T8": Example(((Revision("settled", 30, 34),),), coverage=(30, 34)),
    "T9": Example(((Revision("settled", 30, 30),),), history_through=30, freeze=30),
}


class Answer(NamedTuple):
    eligible: bool | None
    result: str
    label_day: int | None = None


def _visible(histories: tuple[History, ...], limit: int, states: set[str]) -> list[History] | None:
    visible = []
    for history in histories:
        if not history:
            return None
        previous = None
        seen = []
        for revision in history:
            known = revision.known
            if (
                known is None
                or known < revision.effective
                or (previous is not None and known < previous)
            ):
                return None
            previous = known
            if known <= limit:
                if revision.state not in states:
                    return None
                seen.append(revision)
        if seen:
            visible.append(tuple(seen))
    return visible


def answer(example: Example) -> Answer:
    plans = _visible(example.plans, -LEAD, PLAN_STATES)
    if plans is None:
        return Answer(None, "blocked")
    active = [p[-1] for p in plans if p[-1].state != "void" and p[-1].effective < -LEAD]
    if len(active) > 1:
        return Answer(None, "ambiguous")
    if not active or active[0].state != "paid":
        return Answer(False, "excluded")

    outcomes = _visible(example.outcomes, example.freeze, OUTCOME_STATES)
    if outcomes is None:
        return Answer(True, "blocked")
    if example.coverage is None or example.history_through is None:
        return Answer(True, "pending")
    through, confirmed = example.coverage
    if through > confirmed:
        return Answer(True, "blocked")
    if through < GRACE or not confirmed <= example.freeze <= example.history_through:
        return Answer(True, "pending")

    label_day = confirmed
    renewed = False
    for history in outcomes:
        last = history[-1]
        if last.state in UNCLEAR or (last.state in PAID and last.effective < 0):
            return Answer(True, "ambiguous")
        if last.state == "reversed" and not any(r.state in PAID for r in history[:-1]):
            return Answer(True, "ambiguous")
        # Removing a payment or resolving an uncertain link also takes evidence.
        if any(r.state in UNCLEAR or (r.state in PAID and r.effective <= GRACE) for r in history):
            label_day = max(label_day, last.known)
        if last.state in PAID and 0 <= last.effective <= GRACE:
            renewed = True
    return Answer(True, "renewed" if renewed else "churn", label_day)


def exercise() -> dict:
    return {
        "mode": "SYNTHETIC_EXERCISE_ONLY",
        "calendar": {str(lead): calendar(lead) for lead in (0, LEAD)},
        "answers": {key: answer(example)._asdict() for key, example in EXAMPLES.items()},
    }


if __name__ == "__main__":
    if len(sys.argv) != 1:
        print("Fixed synthetic exercise; no arguments accepted.", file=sys.stderr)
        sys.exit(2)
    print(json.dumps(exercise(), indent=2))
