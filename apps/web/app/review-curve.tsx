import { ArrowRight } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { type CSSProperties, useEffect, useState } from "react";
import { type DataQualitySummary, number, percent } from "../lib/data";

const ticks = [0, 25, 50, 75, 100];

export function ReviewCurve({ quality }: { quality: DataQualitySummary }) {
  const urlDepth = Number(useSearchParams().get("depth"));
  const [requested, setRequested] = useState(urlDepth);
  useEffect(() => setRequested(urlDepth), [urlDepth]);
  const points = quality.review_curve;
  const chosen =
    points.find((point) => point.top_pct === requested) ??
    points.find((point) => point.top_pct === 10);
  if (!chosen) return null;
  const { reviewed, captured, top_pct: depth } = chosen;
  function changeDepth(value: number) {
    // A controlled range needs its new value before the router commits the URL change.
    setRequested(value);
    const url = new URL(window.location.href);
    url.searchParams.set("depth", String(value));
    url.hash = "";
    window.history.replaceState(null, "", url);
  }
  const total = quality.test_cohort_rows;
  const churned = quality.test_churned;
  // X uses the actual rounded queue size, not the requested percentage.
  const x = (count: number) => (100 * count) / total;
  const y = (count: number) => 100 - (100 * count) / churned;
  const path = `M0 100 ${points.map((p) => `L${x(p.reviewed)} ${y(p.captured)}`).join(" ")}`;
  const position = { left: `${x(reviewed)}%`, top: `${y(captured)}%` };
  const query = new URLSearchParams({
    top_pct: String(depth),
    model_version: quality.model_version,
  });
  return (
    <section className="capture" aria-labelledby="capture-title">
      <div className="curve">
        <div className="section-heading">
          <h2 id="capture-title">Churn capture</h2>
          <div className="legend">
            <span>Risk ranking</span>
            <span>Random selection: {percent(reviewed / total)}</span>
          </div>
        </div>
        <p className="caption">Share of churners found by reviewing the highest scores first.</p>
        <div
          className="plot"
          role="img"
          aria-label={`At ${number(reviewed)} of ${number(total)} subscribers, the ranking captured ${percent(captured / churned)} of historical churners. Random selection would average ${percent(reviewed / total)}.`}
        >
          <div aria-hidden="true">
            {ticks.map((tick) => (
              <span className="grid-line" key={tick} style={{ bottom: `${tick}%` }}>
                <span>{tick}%</span>
              </span>
            ))}
            {ticks.map((tick) => (
              <span className="axis-tick" key={tick} style={{ left: `${tick}%` }}>
                {tick}%
              </span>
            ))}
            <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
              <path className="area" d={`${path} L100 100 Z`} />
              <path className="random-line" d="M0 100 L100 0" />
              <path className="ranking-line" d={path} />
            </svg>
            <span className="guide" style={{ left: position.left }} />
            <span className="marker" style={position} />
            <span
              className={`point-label ${y(captured) < 22 ? "below" : ""} ${x(reviewed) > 78 ? "end" : ""}`}
              style={position}
            >
              {percent(captured / churned)}
            </span>
          </div>
        </div>
        <p className="axis-caption">Share of {number(total)} subscribers reviewed</p>
      </div>
      <div className="capacity">
        <label htmlFor="depth">
          Review capacity <strong>Top {depth}%</strong>
        </label>
        <input
          id="depth"
          type="range"
          min={5}
          max={100}
          step={5}
          value={depth}
          aria-valuetext={`Top ${depth}%, ${number(reviewed)} subscribers`}
          style={{ "--progress": `${((depth - 5) / 95) * 100}%` } as CSSProperties}
          onChange={(e) => changeDepth(e.target.valueAsNumber)}
        />
        <div aria-live="polite" aria-atomic="true" className="capture-counts">
          <p>
            <strong>{number(captured)}</strong> <span>of {number(churned)}</span>
          </p>
          <p>churners among {number(reviewed)} reviewed</p>
          <dl>
            <div>
              <dt>Recall</dt>
              <dd>{percent(captured / churned)}</dd>
            </div>
            <div>
              <dt>Precision</dt>
              <dd>{percent(captured / reviewed)}</dd>
            </div>
          </dl>
        </div>
        <Link className="button primary" href={`/risk?${query}`}>
          Review {number(reviewed)} subscribers <ArrowRight size={16} aria-hidden="true" />
        </Link>
      </div>
    </section>
  );
}
