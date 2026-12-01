import type { CostRow } from './types';

// An amount edit changes the costing quantity, never the agreed rate or the
// physical drawing weight. All quantities are totals in the row's own unit.
export function editCostLine(row: CostRow, field: string, value: unknown): CostRow | null {
  if (['cost','rate','costingQty'].includes(field)) {
    if (value == null || String(value).trim() === '') return null;
    const n = Number(value);
    if (!Number.isFinite(n) || n < 0) return null;
    const next = {...row};
    if (field === 'cost') {
      if (!Number.isFinite(row.rate) || row.rate <= 0) return null;
      next.costingQty = n / row.rate;
      if (!Number.isFinite(next.costingQty)) return null;
      next.manualQuantity = true;
    } else if (field === 'rate') {
      next.rate = n;
      next.rateSource = 'Manual Override';
      next.criticalScore = 100;
    } else {
      next.costingQty = n;
      next.manualQuantity = true;
    }
    next.cost = next.costingQty * next.rate;
    return Number.isFinite(next.cost) ? next : null;
  }
  if (['category','item','drawingQty','unit','rateSource'].includes(field)) return {...row,[field]:String(value ?? '')};
  return null;
}
