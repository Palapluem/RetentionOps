"""Export the actual API and source schemas for frontend generation and drift checks."""

import json
from pathlib import Path

from retentionops.api import create_app
from retentionops.batches import BatchReceipt
from retentionops.data import Snapshot
from retentionops.drift import InputInspection, policy
from retentionops.events import Event
from retentionops.freshness import FeedStatus, FreshnessReport
from retentionops.increments import IncrementReport
from retentionops.lineage import ReleaseLineage
from retentionops.lineage_check import LocalLineageCheck
from retentionops.quality import HIGH_FEE, HIGH_PAYMENTS, POLICY, RULES, RecordedReview

# TypeScript expresses shape, not runtime bounds or formats. Anything else must be
# deliberately supported before it can appear beside a recognized shape.
ANNOTATIONS = {"title", "description", "default", "examples"}
CONSTRAINTS = {"format", "minimum", "maximum", "pattern", "minItems", "maxItems"}


def typescript_type(schema):
    """Translate the schema subset emitted by this API; unsupported new constructs fail closed."""
    if not isinstance(schema, dict):
        raise ValueError("Expected a schema object")
    if set(schema) <= ANNOTATIONS:
        return "unknown"  # Unconstrained input, e.g. validation error context.
    shape = set(schema) - ANNOTATIONS - CONSTRAINTS
    if shape == {"$ref"}:
        prefix = "#/components/schemas/"
        if not schema["$ref"].startswith(prefix):
            raise ValueError("Only local OpenAPI schema references are supported")
        name = schema["$ref"][len(prefix) :]
        if not name or "/" in name:
            raise ValueError("Expected a direct component reference")
        return f'components["schemas"][{json.dumps(name)}]'
    if shape - {"type"} == {"enum"} and schema["enum"]:
        return " | ".join(json.dumps(v) for v in schema["enum"])
    if shape - {"type"} == {"const"}:
        return json.dumps(schema["const"])
    if shape == {"anyOf"} and schema["anyOf"]:
        return " | ".join(typescript_type(v) for v in schema["anyOf"])
    kind = schema.get("type")
    if shape == {"type"} and kind in ("string", "integer", "number", "boolean", "null"):
        return {"integer": "number"}.get(kind, kind)
    if kind == "array" and shape == {"type", "items"}:
        return f"Array<{typescript_type(schema['items'])}>"
    if kind == "object" and shape <= {"type", "properties", "required", "additionalProperties"}:
        extra = schema.get("additionalProperties", True)
        required = set(schema.get("required", []))
        if not required <= schema.get("properties", {}).keys():
            raise ValueError("Required field without a declared property")
        if "properties" in schema:
            if isinstance(extra, dict) or not schema["properties"]:
                raise ValueError("Expected named properties or a standalone record")
            fields = [
                f"{json.dumps(name)}{'' if name in required else '?'}: {typescript_type(value)};"
                for name, value in schema["properties"].items()
            ]
            return "{ " + " ".join(fields) + " }"
        if extra is not False:
            return f"Record<string, {typescript_type(extra) if isinstance(extra, dict) else 'unknown'}>"
    raise ValueError(f"Unsupported TypeScript contract construct: {schema}")


def frontend_types(openapi):
    schemas = openapi["components"]["schemas"]
    lines = [
        "// Generated from FastAPI OpenAPI by scripts/export_contracts.py; do not edit.",
        "// Schema types only; unsupported schema constructs fail generation.",
        "export interface components { schemas: {",
    ]
    lines.extend(
        f"{json.dumps(name)}: {typescript_type(schema)};" for name, schema in schemas.items()
    )
    return "\n".join([*lines, "}; }", ""])


def main():
    contracts = Path(__file__).resolve().parents[1] / "contracts"
    openapi = create_app().openapi()
    types = frontend_types(openapi)
    for name, schema in (
        ("openapi.json", openapi),
        ("synthetic_snapshot.schema.json", Snapshot.model_json_schema()),
        ("subscription_event.schema.json", Event.model_json_schema()),
        ("event_batch.schema.json", BatchReceipt.model_json_schema()),
        ("increment_report.schema.json", IncrementReport.model_json_schema()),
        ("input_inspection.schema.json", InputInspection.model_json_schema()),
        ("feed_status.schema.json", FeedStatus.model_json_schema()),
        ("source_freshness.schema.json", FreshnessReport.model_json_schema()),
        ("recorded_quality.schema.json", RecordedReview.model_json_schema()),
        ("release_lineage.schema.json", ReleaseLineage.model_json_schema()),
        ("local_lineage_check.schema.json", LocalLineageCheck.model_json_schema()),
    ):
        (contracts / name).write_text(json.dumps(schema, indent=2) + "\n")
    target = contracts.parent / "apps/web/lib/schema.d.ts"
    target.write_text(types)
    target.with_name("input-drift-policy.json").write_text(json.dumps(policy(), indent=2) + "\n")
    quality = dict(version=POLICY, highFee=HIGH_FEE, highPayments=HIGH_PAYMENTS, rules=RULES)
    target.with_name("quality-policy.json").write_text(json.dumps(quality, indent=2) + "\n")


if __name__ == "__main__":
    main()
