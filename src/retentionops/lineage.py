"""Aggregate event lineage from the verified publication, without accessing local artifacts."""

from datetime import date
from typing import Annotated, Literal

from pydantic import Field, TypeAdapter, model_validator

from .data import CUTOFFS, canonical_hash, check_label_deadline, label_deadline
from .delivery import Digest, Evidence, ReleaseId
from .integrity import MODEL_PATTERN, PARTITIONS, Partition, ReleaseFacts
from .source_delivery import EVENT_SCHEMA, Count

_DIGEST = TypeAdapter(Digest)
_COUNT = TypeAdapter(Count)


class CutoffLineage(Evidence):
    cutoff: date
    partition: Partition
    eligible: Count
    excluded: Count
    last_label_available_at: date
    deadline: date
    slack_days: Count


class ReleaseLineage(Evidence):
    schema_version: Literal["release-lineage-v1"]
    model_version: Annotated[str, Field(pattern=MODEL_PATTERN)]
    publication_sha256: Digest
    event_release_id: ReleaseId
    feature_release_id: Digest
    dataset_sha256: Digest
    evaluation_freeze: date
    transport: Literal["full", "activity_only", "not_checked"]
    receipt_sha256: Digest | None
    source_revisions: Count
    source_customers: Annotated[int, Field(ge=1, le=11_100_000)]
    feature_rows: Count
    excluded_rows: Count
    scored_rows: Count
    cutoffs: Annotated[list[CutoffLineage], Field(min_length=len(CUTOFFS), max_length=len(CUTOFFS))]

    @model_validator(mode="after")
    def reconcile(self):
        if (
            (self.transport == "not_checked") != (self.receipt_sha256 is None)
            or self.source_revisions < max(self.source_customers, self.feature_rows)
            or self.feature_rows != sum(row.eligible for row in self.cutoffs)
            or self.excluded_rows != sum(row.excluded for row in self.cutoffs)
            or self.scored_rows != self.cutoffs[-1].eligible
        ):
            raise ValueError("Inconsistent release lineage")
        for row, cutoff in zip(self.cutoffs, CUTOFFS, strict=True):
            check_label_deadline(cutoff, row.last_label_available_at, self.evaluation_freeze)
            if (
                row.cutoff != cutoff
                or cutoff not in PARTITIONS[row.partition]
                or not row.eligible
                or row.eligible + row.excluded != self.source_customers
                or row.deadline != label_deadline(cutoff, self.evaluation_freeze)
                or row.slack_days != (row.deadline - row.last_label_available_at).days
            ):
                raise ValueError("Inconsistent cutoff lineage")
        return self


def published_lineage(manifest: dict, facts: ReleaseFacts) -> ReleaseLineage | None:
    source = manifest["source"]
    # Snapshot and pre-revision-monitoring publications lack this evidence contract.
    if "input_revisions" not in source or "publication_sha256" not in manifest["identity"]:
        return None
    events = source["events"]
    identity = {
        k: events[k]
        for k in ("source_id", "sha256", "source_type", "schema_version", "complete_through")
    }
    quality = source["quality"]
    customers = quality["customers"]
    for value in (
        events["sha256"],
        source["feature_parquet_sha256"],
        source["activity_parquet_sha256"],
    ):
        _DIGEST.validate_python(value, strict=True)
    for field in (
        "input_event_revisions",
        "logical_events",
        "candidate_opportunities",
        "eligible_rows",
    ):
        _COUNT.validate_python(quality[field], strict=True)
    if (
        events["schema_version"] != EVENT_SCHEMA
        or identity != events["identity"]
        or events["source_release_id"] != f"{events['source_id']}-{canonical_hash(identity)}"
        or source["source_release_id"] != f"synthetic-{source['dataset_sha256']}"
        or any(
            type(events["quality"][k]) is not int or events["quality"][k] != v
            for k, v in (
                ("rows", events["rows"]),
                ("customers", customers),
                ("logical_events", quality["logical_events"]),
            )
        )
        or not customers <= quality["logical_events"] <= events["rows"]
    ):
        raise ValueError("Inconsistent publication source identity or population")
    freeze = date.fromisoformat(manifest["evaluation_freeze"])
    months = []
    for row in facts.cohorts:
        deadline = label_deadline(row.cutoff, freeze)
        months.append(
            CutoffLineage(
                cutoff=row.cutoff,
                partition=row.partition,
                eligible=row.eligible,
                excluded=customers - row.eligible,
                last_label_available_at=row.last_label,
                deadline=deadline,
                slack_days=(deadline - row.last_label).days,
            )
        )
    delivery = source.get("source_delivery")
    receipt = (delivery or source["activity"])["receipt_sha256"]
    return ReleaseLineage(
        schema_version="release-lineage-v1",
        model_version=manifest["model_version"],
        publication_sha256=manifest["identity"]["publication_sha256"],
        event_release_id=events["source_release_id"],
        feature_release_id=source["feature_release_id"],
        dataset_sha256=source["dataset_sha256"],
        evaluation_freeze=freeze,
        transport="full" if delivery else "activity_only" if receipt else "not_checked",
        receipt_sha256=receipt,
        source_revisions=events["rows"],
        source_customers=customers,
        feature_rows=source["rows"],
        excluded_rows=quality["excluded_no_known_subscription"],
        scored_rows=facts.metrics["rows"],
        cutoffs=months,
    )
