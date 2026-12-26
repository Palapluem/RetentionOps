import Link from "next/link";
import { useState } from "react";
import { defaults, inputs, invalid, scenario, validExposure } from "../lib/campaign";
import { number, percent, type WorkspaceData } from "../lib/data";
import { ScrollArea } from "./scroll-area";

const units = new Intl.NumberFormat("en-GB", {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});
const money = (n: number) => units.format(Math.abs(n) < 0.005 ? 0 : n);
type Result = ReturnType<typeof scenario>;

function NetChart({ rows, chosen }: { rows: Result[]; chosen: Result }) {
  const high = Math.max(0, ...rows.map((r) => r.net));
  const low = Math.min(0, ...rows.map((r) => r.net));
  const span = high - low || 1;
  const zero = high === low ? 50 : (100 * high) / span;
  return (
    <div
      className="net-chart"
      role="img"
      aria-label={`Simulated net value from ${money(low)} to ${money(high)} units including zero. At top ${chosen.top_pct}%: ${money(chosen.net)}. All values are in the comparison table.`}
    >
      <div className="net-scale" aria-hidden="true">
        <span style={{ top: `${zero}%` }}>0</span>
        {zero > 18 && high > 0 && <span style={{ top: 0 }}>{number(Math.ceil(high))}</span>}
        {zero < 82 && low < 0 && <span style={{ top: "100%" }}>{number(Math.floor(low))}</span>}
      </div>
      <div className="net-bars" aria-hidden="true">
        <span className="net-zero" style={{ top: `${zero}%` }} />
        {rows.map((r) => (
          <div key={r.top_pct} className={r === chosen ? "net-active" : undefined}>
            <span
              className={r.net < 0 ? "net-loss" : "net-gain"}
              style={{
                top: `${zero - (100 * Math.max(0, r.net)) / span}%`,
                height: `${(100 * Math.abs(r.net)) / span}%`,
              }}
            />
            {(r.top_pct === 5 || r.top_pct % 25 === 0) && <small>{r.top_pct}%</small>}
          </div>
        ))}
      </div>
    </div>
  );
}

export function Campaign({ overview }: { overview: WorkspaceData["overview"] }) {
  const [values, setValues] = useState(defaults);
  const [depth, setDepth] = useState(10);
  if (!validExposure(overview)) {
    return (
      <p className="notice" role="alert">
        Campaign estimates are unavailable. Refresh to check the ranked fee totals.
      </p>
    );
  }
  const error = inputs.find(({ key, max }) => invalid(values[key], max));
  const rows = error ? [] : overview.fee_exposure.map((p) => scenario(p, values));
  const chosen = rows.find((r) => r.top_pct === depth);
  const params = new URLSearchParams({
    top_pct: String(depth),
    model_version: overview.model_version,
  });
  return (
    <section className="panel campaign" aria-labelledby="campaign-title">
      <div className="section-heading">
        <div>
          <h2 id="campaign-title">Campaign simulator</h2>
          <p className="caption">
            One month in simulated fee units. Assumptions are illustrative, not measured uplift.
          </p>
        </div>
        <button
          type="button"
          className="button secondary"
          onClick={() => {
            setValues(defaults);
            setDepth(10);
          }}
        >
          Reset scenario
        </button>
      </div>
      <div className="campaign-layout">
        <div className="assumptions">
          <label htmlFor="queue-share">
            Contact group <strong>Top {depth}%</strong>
          </label>
          <input
            id="queue-share"
            type="range"
            min={5}
            max={100}
            step={5}
            value={depth}
            aria-valuetext={`Top ${depth}%`}
            onChange={(e) => setDepth(e.target.valueAsNumber)}
          />
          <div className="cost-inputs">
            {inputs.map(({ key, label, max }) => (
              <label key={key}>
                {label}
                <input
                  type="text"
                  inputMode="decimal"
                  value={values[key]}
                  aria-invalid={invalid(values[key], max)}
                  aria-describedby={error?.key === key ? "scenario-error" : undefined}
                  onChange={(e) => setValues({ ...values, [key]: e.target.value })}
                />
              </label>
            ))}
          </div>
          <p className="caption">
            Churn prevented is the assumed share of otherwise lost subscribers who stay after
            contact.
          </p>
        </div>
        {error && (
          <p className="notice" role="alert" id="scenario-error">
            {error.label}: enter 0 to {number(error.max)} with up to two decimals.
          </p>
        )}
        {chosen && (
          <div className="economics">
            <dl className="business-totals" aria-live="polite" aria-atomic="true">
              <div>
                <dt>Fees at risk</dt>
                <dd>{money(chosen.risk_weighted_fees)}</dd>
              </div>
              <div>
                <dt>Spend</dt>
                <dd>{money(chosen.cost)}</dd>
              </div>
              <div>
                <dt>Net value</dt>
                <dd className={chosen.net < 0 ? "negative" : "positive"}>{money(chosen.net)}</dd>
              </div>
              <div>
                <dt>ROI</dt>
                <dd>{chosen.roi === null ? "No spend" : percent(chosen.roi)}</dd>
              </div>
            </dl>
            <h3>Net value by share contacted</h3>
            <NetChart rows={rows} chosen={chosen} />
            <p className="caption">
              At top {depth}%, the scenario would retain {chosen.retained.toFixed(1)} of{" "}
              {chosen.expected_churners.toFixed(1)} expected churners for {money(chosen.benefit)} in
              margin.{" "}
              {chosen.breakEven === null || chosen.breakEven > 1
                ? "Break-even is not reachable at this cost."
                : `Break-even: ${percent(chosen.breakEven)} of churn prevented.`}
            </p>
            <Link className="text-link" href={`/risk?${params}`}>
              Open this group ({number(chosen.reviewed)})
            </Link>
          </div>
        )}
      </div>
      {chosen && (
        <details className="scenario-method">
          <summary>Compare all group sizes and check the calculation</summary>
          <p className="caption">
            Fees at risk sum each monthly fee times its churn probability. Multiply by the assumed
            prevention rate and gross margin, then subtract fixed cost and cost per contact for
            everyone in the group. ROI is net value divided by spend. No contacts are sent.
          </p>
          <ScrollArea label="Campaign comparison">
            <table>
              <caption className="visually-hidden">One-month scenarios in simulated units</caption>
              <thead>
                <tr>
                  {[
                    "Top",
                    "Contacts",
                    "Monthly fees",
                    "Fees at risk",
                    "Spend",
                    "Retained margin",
                    "Net value",
                    "ROI",
                  ].map((label) => (
                    <th scope="col" key={label}>
                      {label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.top_pct} aria-current={r === chosen ? "true" : undefined}>
                    <th scope="row">{r.top_pct}%</th>
                    <td>{number(r.reviewed)}</td>
                    <td>{money(r.monthly_fees)}</td>
                    <td>{money(r.risk_weighted_fees)}</td>
                    <td>{money(r.cost)}</td>
                    <td>{money(r.benefit)}</td>
                    <td>{money(r.net)}</td>
                    <td>{r.roi === null ? "No spend" : percent(r.roi)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </ScrollArea>
        </details>
      )}
    </section>
  );
}
