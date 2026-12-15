/** Visible, user-supplied attributional accounts for one facility and period.
 * A reproducible arithmetic diagnostic. Evidence quality still needs inspection.
 */
import { array, isObj, obj, str } from './types.ts';
import type { Obj } from './types.ts';

type Quantity = { amount: number; unit: string };
const text = (v: unknown): v is string => typeof v === 'string' && Boolean(v.trim());
function quantity(v: unknown, label: string, positive = false): Quantity {
  const spec = obj(v);
  if (typeof spec.amount !== 'number' || !Number.isFinite(spec.amount) || spec.amount < 0
      || (positive && spec.amount === 0) || !text(spec.unit)) {
    throw new Error('Missing finite amount or unit at ' + label);
  }
  return { amount: spec.amount, unit: spec.unit };
}
function amount(v: unknown, unit: string, name: string, positive = false): number {
  const q = quantity(v, name, positive);
  if (q.unit !== unit) throw new Error('Convert to the same unit at ' + name);
  return q.amount;
}

const agrees = (a: number, b: number) => Math.abs(a - b) <= 1e-6 * Math.max(Math.abs(a), Math.abs(b));
function finite(x: number): number {
  if (!Number.isFinite(x)) throw new Error('Arithmetic overflow');
  return x;
}

export function reconcileAccount(input: unknown) {
  const a = obj(input);
  if (![a.facility, a.period, a.boundary].every(text)) throw new Error('Specify one facility, period and boundary');
  if (a.method !== 'attributional') throw new Error('Do not balance a substitution credit as a shared burden');
  if (!Array.isArray(a.products) || a.products.length < 2 || !isObj(a.shared) || !Object.keys(a.shared).length)
    throw new Error('Supply a joint batch with its products and shared totals');
  const findings: Obj[] = [];
  function source(item: Obj, id: string) {
    if (!text(item.evidence)) findings.push({ id, code: 'missing_source_locator' });
    for (const key of ['facility','period','boundary']) {
      if (Object.hasOwn(item, key) && item[key] !== a[key]) findings.push({ id, code: 'mixed_' + key });
    }
  }
  const totals = new Map<string, Quantity>();
  const assigned = new Map<string, number>();
  for (const [key, spec] of Object.entries(a.shared)) {
    if (!text(key)) throw new Error('Name each burden');
    totals.set(key, quantity(spec, key, true));
    assigned.set(key, 0);
    source(obj(spec), key);
  }
  const unique = new Set<string>();
  const products = a.products.map(raw => {
    const p = obj(raw);
    const id = str(p.product);
    if (!text(p.product) || unique.has(id)) throw new Error('Supply distinct product names');
    unique.add(id);
    source(p,id);
    if (!text(p.basis)) findings.push({ id, code: 'missing_allocation_basis' });
    const gross = quantity(p.gross, id + '.gross', true);
    const internal = amount(p.internal, gross.unit, id + '.internal');
    const discarded = amount(p.discarded, gross.unit, id + '.discarded');
    const net = amount(p.net, gross.unit, id + '.net');
    const ref = amount(p.reference, gross.unit, id + '.reference', true);
    if (!agrees(gross.amount, finite(internal + discarded + net))) findings.push({ id, code: 'output_balance' });
    if (!net) findings.push({ id, code: 'no_external_quantity' });
    if (!text(p.disposition)) findings.push({ id, code: 'verify_disposition' });
    const allocations = obj(p.allocated_shared);
    if (Object.keys(allocations).length !== totals.size || [...totals.keys()].some(k => !Object.hasOwn(allocations, k)))
      throw new Error('Account for every shared burden once per product, including explicit zeroes');
    const dedicated = obj(p.dedicated);
    const rows = [...totals].map(([key, shared]) => {
      const part = amount(allocations[key], shared.unit, id + '.' + key);
      assigned.set(key, finite(assigned.get(key)! + part));
      const own = Object.hasOwn(dedicated,key) ? amount(dedicated[key], shared.unit, id + '.' + key) : 0;
      if (Object.hasOwn(dedicated,key)) source(obj(dedicated[key]),id + '.' + key);
      return { key, unit: shared.unit, shared: part, dedicated: own,
        per_reference: net > 0 ? finite((part + own) * ref / net) : null };
    });
    for (const [key, spec] of Object.entries(dedicated)) {
      if (totals.has(key)) continue;
      source(obj(spec),id + '.' + key);
      const own = quantity(spec, id + '.' + key);
      rows.push({ key, unit: own.unit, shared: 0, dedicated: own.amount,
        per_reference: net > 0 ? finite(own.amount * ref / net) : null });
    }
    return { product: id, gross, internal, discarded, net, reference: p.reference, basis: p.basis,
             evidence: p.evidence, disposition: p.disposition, burdens: rows };
  });
  const balances = [...totals].map(([key, q]) => {
    const used = assigned.get(key)!;
    if (!agrees(q.amount, used)) findings.push({ id: key, code: 'shared_burden_imbalance' });
    return { key, unit: q.unit, batch: q.amount, allocated: used, residual: used - q.amount };
  });
  const treatment = array(a.treatment).map(raw => {
    const t = obj(raw), id = str(t.item);
    source(t,id);
    const generated = quantity(t.generated, id);
    const captured = amount(t.captured, generated.unit, id);
    const released = amount(t.released, generated.unit, id);
    if (!agrees(generated.amount, finite(captured + released))) findings.push({ id, code: 'abatement_balance' });
    if (captured && !text(t.destination)) findings.push({ id, code: 'unresolved_capture_destination' });
    return { ...t, released, captured, unit: generated.unit };
  });
  for (const raw of array(a.conflicts)) {
    const x = obj(raw);
    if (!Array.isArray(x.options) || x.options.length < 2 || !x.options.every(v => text(obj(v).evidence))
        || !Number.isInteger(x.selected) || !Object.hasOwn(x.options,str(x.selected)) || !text(x.reason))
      findings.push({ id: x.item, code: 'unresolved_source_conflict' });
  }
  return { schema: 'lci-bench.joint-account.v1', ok: !findings.length, facility: a.facility,
    period: a.period, boundary: a.boundary, products, balances, treatment, conflicts: a.conflicts ?? [], findings,
    limitations: ['declared_quantities_only', 'verify_actual_disposition_and_basis', 'no_automatic_supplier_creation'] };
}
