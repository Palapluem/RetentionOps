import type { components } from "./schema";

type Exposure = components["schemas"]["ExposurePoint"];
export const defaults = { prevention: "15", margin: "70", contact: "4", fixed: "25" };
type Assumptions = typeof defaults;

export const inputs = [
  { key: "prevention", label: "Churn prevented (%)", max: 100 },
  { key: "margin", label: "Gross margin (%)", max: 100 },
  { key: "contact", label: "Cost per contact", max: 10000 },
  { key: "fixed", label: "Fixed cost", max: 1000000 },
] as const;

export function invalid(value: string, max: number) {
  return !/^(?:\d+|\d*\.\d{1,2})$/.test(value) || Number(value) > max;
}

// One billing month. Neither the response assumptions nor historical outcomes are model inputs.
export function scenario(row: Exposure, values: Assumptions) {
  const rate = Number(values.prevention) / 100;
  const cost = row.reviewed * Number(values.contact) + Number(values.fixed);
  const available = (row.risk_weighted_fees * Number(values.margin)) / 100;
  const benefit = available * rate;
  const net = benefit - cost;
  return {
    ...row,
    cost,
    benefit,
    net,
    roi: cost === 0 ? null : net / cost,
    breakEven: cost === 0 ? 0 : available === 0 ? null : cost / available,
    retained: row.expected_churners * rate,
  };
}

export function validExposure({
  fee_exposure: points,
  customers,
  review_capacity,
  mean_predicted_risk,
}: components["schemas"]["Overview"]) {
  return (
    Number.isSafeInteger(customers) &&
    customers > 0 &&
    Array.isArray(points) &&
    points.length === 20 &&
    points[1]?.reviewed === review_capacity &&
    Math.abs(points[19]?.expected_churners / customers - mean_predicted_risk) < 1e-10 &&
    points.every(
      (p, i) =>
        p != null &&
        p.top_pct === (i + 1) * 5 &&
        p.reviewed === Math.ceil((customers * p.top_pct) / 100) &&
        Number.isFinite(p.monthly_fees) &&
        p.monthly_fees > 0 &&
        p.monthly_fees <= p.reviewed * 10000 &&
        Number.isFinite(p.risk_weighted_fees) &&
        p.risk_weighted_fees >= 0 &&
        p.risk_weighted_fees <= p.monthly_fees &&
        Number.isFinite(p.expected_churners) &&
        p.expected_churners >= 0 &&
        p.expected_churners <= p.reviewed &&
        (i === 0 ||
          (p.monthly_fees >= points[i - 1].monthly_fees &&
            p.risk_weighted_fees >= points[i - 1].risk_weighted_fees &&
            p.expected_churners >= points[i - 1].expected_churners)),
    )
  );
}
