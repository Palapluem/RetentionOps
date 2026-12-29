"""Independent answers to the synthetic exercise, not business-owner adjudication."""

import json
import re
import subprocess
import sys
from datetime import date, timedelta
from itertools import product
from pathlib import Path

import pytest

from retentionops.data import CUTOFFS, DEFAULT_AS_OF, LABEL_HORIZON_DAYS, check_label_deadline
from retentionops.events import Event, build_features
from scripts.rehearse_renewals import EXAMPLES, Answer, Example, Revision, answer

SCRIPT = Path(__file__).parents[1] / "scripts/rehearse_renewals.py"


def run_sheet(cwd, *args):
    return subprocess.run(
        [sys.executable, "-I", "-S", str(SCRIPT), *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
        input="not a data source",
        timeout=10,
    )


@pytest.fixture(scope="module")
def sheet(tmp_path_factory):
    root = tmp_path_factory.mktemp("no-inputs")
    run = run_sheet(root)
    assert run.returncode == 0, run.stderr
    assert run.stderr == ""
    assert run.stdout == run_sheet(root).stdout
    assert not list(root.iterdir())
    report = json.loads(run.stdout)
    assert report["mode"] == "SYNTHETIC_EXERCISE_ONLY"
    return report


def test_cannot_supply_a_source_or_an_approval(tmp_path):
    result = run_sheet(tmp_path, "--input", "private-sentinel", "--approved")
    assert result.returncode == 2 and result.stdout == ""
    assert result.stderr == "Fixed synthetic exercise; no arguments accepted.\n"
    assert not list(tmp_path.iterdir())


def test_calendar_tests_the_next_prediction_not_the_next_expiry(sheet):
    assert LABEL_HORIZON_DAYS == 30
    assert DEFAULT_AS_OF == date(2026, 11, 3)
    assert CUTOFFS == tuple(
        date(2026, month, day) for month, day in [(6, 30), (7, 31), (8, 31), (9, 30)]
    )
    for lead, slack in [(0, [1, 1, 0, 4]), (7, [-6, -6, -7, 4])]:
        rows = sheet["calendar"][str(lead)]
        assert [row["slack_days"] for row in rows] == slack
        for i, expiry in enumerate(CUTOFFS):
            cutoff = expiry - timedelta(days=lead)
            mature = expiry + timedelta(days=30)
            deadline = CUTOFFS[i + 1] - timedelta(days=lead) if i < 3 else DEFAULT_AS_OF
            assert rows[i] == {
                "expiry": str(expiry),
                "prediction": str(cutoff),
                "earliest": str(mature),
                "deadline": str(deadline),
                "slack_days": (deadline - mature).days,
            }
            if not lead:
                check_label_deadline(expiry, deadline, DEFAULT_AS_OF)
                with pytest.raises(ValueError, match="embargo"):
                    check_label_deadline(expiry, deadline + timedelta(days=1), DEFAULT_AS_OF)


# Grouped by expected result, independent of how the examples encode their histories.
ANSWERS = [
    (True, "churn", 30, "P1 P7 R1 R4 R5 R7 R8"),
    (True, "churn", 32, "V1 T4"),
    (True, "churn", 34, "V5"),
    (True, "renewed", 30, "R2 R3 R6 V3 T9"),
    (True, "renewed", 32, "V2"),
    (True, "renewed", 33, "V4"),
    (True, "renewed", 34, "V6 T8"),
    (False, "excluded", None, "P2 P3 P4 P5"),
    (None, "ambiguous", None, "P6 P8"),
    (None, "blocked", None, "P9"),
    (True, "ambiguous", None, "R9 V7 V8"),
    (True, "blocked", None, "V9"),
    (True, "pending", None, "T1 T2 T3 T5 T6 T7"),
]


@pytest.mark.parametrize("eligible,result,day,examples", ANSWERS)
def test_worksheet_answers(sheet, eligible, result, day, examples):
    for example in examples.split():
        answer = sheet["answers"][example]
        assert answer["eligible"] is eligible, example
        assert answer["result"] == result, example
        assert answer["label_day"] == day, example


def test_human_worksheet_and_printed_answer_key_match_the_calculation(sheet):
    docs = SCRIPT.parents[1] / "docs"

    def cases(path):
        rows = []
        for line in path.read_text(encoding="utf-8").splitlines():
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if re.fullmatch(r"[PRVT][0-9]+", cells[0]):
                rows.append(cells)
        ids = [row[0] for row in rows]
        assert len(ids) == len(set(ids)) and set(ids) == sheet["answers"].keys()
        return rows

    for _, prompt in cases(docs / "RENEWAL_REVIEW.md"):
        assert prompt
    for key, eligible, result, day, reason in cases(docs / "evidence/ROP-040_2026-12-29.md"):
        assert reason
        assert sheet["answers"][key] == {
            "eligible": {"yes": True, "no": False, "unresolved": None}[eligible],
            "result": result,
            "label_day": None if day == "—" else int(day),
        }, key


def test_only_determinate_eligible_examples_get_a_label_date(sheet):
    examples = [key for *_, group in ANSWERS for key in group.split()]
    answers = sheet["answers"]
    assert len(examples) == len(set(examples)) == len(answers) == 36
    assert set(answers) == set(examples)
    assert sum(row["eligible"] is True for row in answers.values()) == 29
    for row in answers.values():
        mature = row["result"] in ("renewed", "churn")
        assert (row["label_day"] is not None) == mature
        if mature:
            assert row["eligible"] is True and 30 <= row["label_day"] <= 34


@pytest.mark.parametrize(
    "example",
    [
        Example(coverage=(30, 29)),
        Example(((Revision("settled", 4, 3),),)),
        Example(((Revision("settled", 4, 7), Revision("reversed", 4, 6)),)),
        Example(((Revision("unknown", 4, 4),),)),
        Example(((),)),
    ],
)
def test_contradictory_evidence_is_blocked_not_silent_nonrenewal(example):
    assert answer(example) == Answer(True, "blocked")


def test_both_confirmation_and_reversal_must_be_known_before_using_a_label():
    reversal = EXAMPLES["V1"]  # On day +32.
    assert answer(reversal._replace(coverage=(30, 31))) == Answer(True, "churn", 32)
    assert answer(reversal._replace(coverage=(30, 33))) == Answer(True, "churn", 33)
    assert answer(reversal._replace(coverage=(30, 33), freeze=32)) == Answer(True, "pending")
    assert answer(reversal._replace(history_through=None)) == Answer(True, "pending")


def test_stale_controls_and_new_freeze_cannot_change_original_answer():
    original = EXAMPLES["V3"]
    assert answer(original) == Answer(True, "renewed", 30)
    assert answer(original._replace(freeze=35)) == Answer(True, "pending")
    assert answer(original._replace(freeze=35, history_through=35)) == Answer(True, "churn", 35)
    assert answer(original) == Answer(True, "renewed", 30)


def test_unpaired_reversal_is_not_proof_of_nonrenewal():
    reversal = Revision("reversed", 6, 12)
    assert answer(Example(((reversal,),))) == Answer(True, "ambiguous")
    # A settlement on another logical chain cannot supply the missing link.
    other = (Revision("settled", 6, 6),)
    assert answer(Example((other, (reversal,)))) == Answer(True, "ambiguous")


def test_resolved_link_advances_the_date_even_if_no_payment_qualifies():
    unclear = Revision("unlinked", 3, 3)
    other = Revision("other_opportunity", 3, 32)
    assert answer(Example(((unclear, other),))) == Answer(True, "churn", 32)


def test_failed_attempt_and_cancellation_do_not_override_a_distinct_settlement():
    paid = EXAMPLES["R2"].outcomes
    context = EXAMPLES["R5"].outcomes + EXAMPLES["R7"].outcomes
    for outcomes in (paid + context, context + paid):
        assert answer(Example(outcomes)) == Answer(True, "renewed", 30)


@pytest.fixture
def plan():
    return Event(
        event_id="SYN-plan",
        customer_id="SYN-00001",
        kind="subscription",
        started_at=date(2026, 9, 10),
        occurred_at=date(2026, 9, 10),
        available_at=date(2026, 9, 10),
        expiry_date=date(2026, 9, 30),
        monthly_fee=100,
        auto_renew=1,
    )


def test_example_is_not_a_new_cutoff_or_coverage_rule_in_the_simulator(sheet, plan):
    # The expiry-day simulator can see the plan that P2 could not see a week earlier.
    expiry = date(2026, 9, 30)
    late_plan = plan.model_copy(update={"available_at": date(2026, 9, 24)})
    rows, _ = build_features([late_plan], DEFAULT_AS_OF, DEFAULT_AS_OF, (expiry,))
    assert len(rows) == 1 and rows[0].as_of_date == expiry
    assert sheet["answers"]["P2"]["eligible"] is False
    # Its single supplied completeness watermark cannot express T4's later attestation.
    rows, _ = build_features([plan], DEFAULT_AS_OF, DEFAULT_AS_OF, (expiry,))
    assert rows[0].churn_30d == 1 and rows[0].label_available_at == date(2026, 10, 30)
    assert sheet["answers"]["T4"]["label_day"] == 32


def test_common_renewal_cases_agree_with_expiry_simulator_and_calendar(plan):
    # Only compare the intersection: known plan, one linked renewal, full timely controls.
    expiry = date(2026, 9, 30)
    last = date(2026, 10, 30)
    freeze = date(2026, 11, 3)
    complete = date(2026, 11, 4)

    def renewal(day, known, revision, deleted=False):
        return Event(
            event_id="SYN-renew",
            customer_id=plan.customer_id,
            kind="renewal",
            expiry_date=expiry,
            revision=revision,
            occurred_at=expiry + timedelta(days=day),
            available_at=expiry + timedelta(days=known),
            deleted=deleted,
        )

    for original, moved, known in product((0, 15, 30, 31), (0, 7, 30, 31, None), range(31, 36)):
        before = renewal(original, original, 1)
        after = renewal(original if moved is None else moved, known, 2, moved is None)
        final = after if after.available_at <= freeze else before
        churn = final.deleted or final.occurred_at > last
        relevant = min(before.occurred_at, final.occurred_at) <= last
        available = max(last, final.available_at) if relevant else last
        expected = (int(churn), available)
        for events in ([plan, before, after], [after, before, plan]):
            rows, _ = build_features(events, freeze, complete, (expiry,))
            assert [(row.churn_30d, row.label_available_at) for row in rows] == [expected]
        history = (
            Revision("settled", original, original),
            Revision("reversed", original, known)
            if moved is None
            else Revision("settled", moved, known),
        )
        assert answer(Example((history,))) == Answer(
            True, "churn" if churn else "renewed", (available - expiry).days
        )
