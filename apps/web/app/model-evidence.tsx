import { type Customer, number, percent, type Risk, type WorkspaceData } from "../lib/data";

export const featureNames: Record<string, string> = {
  active_days_30d: "Active days in 30 days",
  payment_failures_90d: "Failed payments in 90 days",
  tenure_months: "Tenure in 30-day months",
  monthly_fee: "Monthly fee (simulated units)",
  auto_renew: "Auto-renew enabled",
};

type Status = WorkspaceData["status"];

const keys = Object.keys(featureNames);

function validValues(values: Record<string, number>, min: number) {
  return (
    values &&
    Object.keys(values).length === keys.length &&
    keys.every((key) => Number.isFinite(values[key]) && values[key] >= min && values[key] <= 1)
  );
}

export function matchesExplanation(customer: Customer, status: Status, row: Risk) {
  const observed = customer.features;
  if (
    !observed ||
    Object.keys(observed).length !== keys.length ||
    !keys.every((key) => observed[key] === row[key as keyof Risk])
  )
    return false;
  const data = customer.explanation;
  if (!data) return status.mean_abs_shap == null;
  const parts = data.contributions;
  if (
    !status.mean_abs_shap ||
    !validValues(status.mean_abs_shap, 0) ||
    data.method !== "interventional-probability-shap-v1" ||
    !parts ||
    !Number.isFinite(data.base_probability) ||
    data.base_probability < 0 ||
    data.base_probability > 1 ||
    !Number.isInteger(data.background_rows) ||
    data.background_rows < 1 ||
    data.background_rows > 8 ||
    !validValues(parts, -1)
  )
    return false;
  const total = Object.values(parts).reduce((sum, v) => sum + v, data.base_probability);
  return Math.abs(customer.churn_probability - total) <= 1e-10;
}

function Contributions({
  values,
  observed,
}: {
  values: Record<string, number>;
  observed?: Customer["features"];
}) {
  const signed = !!observed;
  const rows = Object.entries(values).sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]));
  const max = Math.abs(rows[0]?.[1]) || 1;
  return (
    <dl className={`contributions ${signed ? "signed" : "absolute"}`}>
      {rows.map(([key, v]) => {
        const width = ((signed ? 50 : 100) * Math.abs(v)) / max;
        const left = signed ? (v < 0 ? 50 - width : 50) : 0;
        const display = Math.abs(v) < 0.00005 ? 0 : v * 100;
        return (
          <div key={key}>
            <dt>
              {key === "auto_renew" && observed
                ? `Auto-renew: ${observed[key] ? "on" : "off"}`
                : featureNames[key]}
            </dt>
            <dd>
              <span className="contribution-track" aria-hidden="true">
                <span
                  className={v < 0 ? "decrease" : undefined}
                  style={{ left: `${left}%`, width: `${width}%` }}
                />
              </span>
              {signed && display > 0 ? "+" : ""}
              {display.toFixed(2)} pp
            </dd>
          </div>
        );
      })}
    </dl>
  );
}

export function ScoreEvidence({ customer }: { customer: Customer }) {
  const data = customer.explanation;
  if (!data) return <p className="caption">No SHAP values were recorded for this release.</p>;
  return (
    <section className="score-evidence" aria-labelledby="shap-title">
      <h3 id="shap-title">How the score differs from baseline</h3>
      <p className="caption">
        Baseline {percent(data.base_probability)} from {data.background_rows} training rows. SHAP
        values add or subtract percentage points (pp).
      </p>
      <Contributions values={data.contributions} observed={customer.features} />
      <p className="caption">
        Baseline plus unrounded changes = {percent(customer.churn_probability)}. These are model
        contributions, not causes.
      </p>
    </section>
  );
}

export function ModelEvidence({ status }: { status: Status }) {
  const a = status.event_release_id ? status.activity : null;
  return (
    <div className="two-column">
      <section className="panel activity-check" aria-labelledby="delivery-title">
        <h2 id="delivery-title">Activity delivery</h2>
        {a ? (
          <>
            <p className="caption">
              {a.delivery === "matched"
                ? "Activity dates match the supplied producer receipt."
                : "Not checked against a producer receipt. A watermark alone cannot confirm activity delivery."}
            </p>
            <dl className="lineage">
              <dt>At least 30 days of exposure</dt>
              <dd>
                {number(a.comparable)} of {number(a.scored)}
              </dd>
              <dt>No activity in 30 days</dt>
              <dd>{number(a.silent_30d)}</dd>
              <dt>Activity down ≥30 pp</dt>
              <dd>{number(a.sharp_decline)}</dd>
            </dl>
            <p className="caption">
              Last 7 days vs preceding 23, using active-day shares. Both counts exclude shorter
              plans. A decline alone cannot distinguish missing data from inactivity.
            </p>
            {a.receipt_sha256 && (
              <details>
                <summary>Producer receipt SHA-256</summary>
                <code>{a.receipt_sha256}</code>
              </details>
            )}
          </>
        ) : (
          <p className="caption">
            {status.event_release_id
              ? "Activity evidence was not recorded for this release."
              : "Snapshot inputs have no daily activity feed to check."}
          </p>
        )}
      </section>
      <section className="panel global-shap" aria-labelledby="drivers-title">
        <h2 id="drivers-title">Score contributions</h2>
        {status.mean_abs_shap && validValues(status.mean_abs_shap, 0) ? (
          <>
            <p className="caption">
              Mean absolute SHAP across all scored subscribers, in percentage points. Magnitude
              only, not a causal effect.
            </p>
            <Contributions values={status.mean_abs_shap} />
          </>
        ) : (
          <p className="caption">No SHAP values were recorded for this release.</p>
        )}
      </section>
    </div>
  );
}
