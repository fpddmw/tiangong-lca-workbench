import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import type { DatabaseSync } from 'node:sqlite';
import { checkProcessBalanceWarnings } from './content-hygiene.ts';
import { keyOf, readCandidates } from './references.ts';
import { openStore } from './store-cli.ts';
import { array, at, isObj, jsonOut, lower, options, str } from './types.ts';
import type { Candidate } from './types.ts';

type FlowMeta = { name_en: string; name_zh: string };
type Exchange = FlowMeta & { internal_id: string; is_qref: boolean; direction: string; amount: number; unit: string;
  flow_uuid: string; flow_version: string; flow_key: string; short_description: string };
const massUnits: Readonly<Record<string, number>> = { kg: 1, kilogram: 1, kilograms: 1, g: 1e-3, gram: 1e-3, grams: 1e-3,
  mg: 1e-6, ug: 1e-9, 'µg': 1e-9, t: 1e3, ton: 1e3, tons: 1e3, tonne: 1e3, tonnes: 1e3, mt: 1e3, lb: 0.45359237 };

export function parseProcessExchanges(record: Candidate, flows: Map<string, FlowMeta>) {
  const process = record.payload.processDataSet;
  const qref_ids = array(at(process, 'processInformation', 'quantitativeReference', 'referenceToReferenceFlow')).filter(value => value != null).map(str);
  const exchanges: Exchange[] = array(at(process, 'exchanges', 'exchange')).filter(isObj).map(exchange => {
    const id = str(exchange['@dataSetInternalID']);
    const ref = exchange.referenceToFlowDataSet;
    const flow_uuid = lower(at(ref, '@refObjectId')), flow_version = str(at(ref, '@version'));
    const flow_key = flow_uuid && flow_version ? keyOf('flow', flow_uuid, flow_version) : '';
    const amount = Number(exchange.meanAmount ?? exchange.resultingAmount);
    const meta = flows.get(flow_key);
    return { internal_id: id, is_qref: qref_ids.includes(id), direction: lower(exchange.exchangeDirection),
      amount: Number.isFinite(amount) ? amount : 0, unit: str(exchange.unit).trim(), flow_uuid, flow_version, flow_key,
      name_en: meta?.name_en ?? '', name_zh: meta?.name_zh ?? '',
      short_description: array(at(ref, 'common:shortDescription')).filter(isObj).map(entry => str(entry['#text'])).join(' ') };
  });
  return { key: record.key, uuid: record.uuid, version: record.version, name_en: record.name_en, name_zh: record.name_zh,
    qref_ids, qref_exchanges: exchanges.filter(row => row.is_qref), exchanges };
}

type Process = ReturnType<typeof parseProcessExchanges>;

export function projectDeliverable(target: string, processes: Map<string, Process>) {
  const main = processes.get(target);
  if (!main) throw new Error('A staged process is required for projection');
  const producers = new Map<string, Map<string, number>>();
  for (const process of processes.values()) for (const exchange of process.qref_exchanges) {
    if (exchange.direction !== 'output' || !exchange.flow_key) continue;
    const byFlow = producers.get(exchange.flow_key) ?? new Map<string, number>();
    byFlow.set(process.key, exchange.amount);
    producers.set(exchange.flow_key, byFlow);
  }
  const internal = new Set([target]);
  const queue = [target];
  for (const key of queue) {
    for (const exchange of processes.get(key)!.exchanges) {
      if (exchange.direction !== 'input') continue;
      for (const supplier of producers.get(exchange.flow_key)?.keys() ?? []) {
        if (!internal.has(supplier)) { internal.add(supplier); queue.push(supplier); }
      }
    }
  }
  const common = { diagnostic_scope: 'bounded_acyclic_chain_approximation', processes: queue.map(key => processes.get(key)), main_process: main,
    is_decomposed: internal.size > 1, qref_amount: main.qref_exchanges.reduce((sum, row) => sum + Math.max(0, row.amount), 0) || 1,
    sink_candidates: main.qref_exchanges.some(q => main.exchanges.some(ex => ex.direction === 'input' && ex.flow_key && ex.flow_key === q.flow_key)) ? [] : [target],
    ambiguous_sink_warning: false };
  if (internal.size === 1) return { ...common, projected_exchanges: main.exchanges, multiple_internal_suppliers_flows: [],
    converged: true, iterations_used: 0, max_unconverged_scale: 0, projection_reliable: true, limitations: [] };
  const supplierFor = new Map<string, [string, number]>();
  const ambiguous: string[] = [];
  const mainFlows = new Set(main.qref_exchanges.map(row => row.flow_key));
  for (const [flow, providers] of [...producers.entries()].sort(([a], [b]) => a.localeCompare(b))) {
    if (mainFlows.has(flow)) continue;
    const available = [...providers].filter(([provider, amount]) => provider !== target && internal.has(provider) && amount > 0);
    if (available.length === 1) supplierFor.set(flow, available[0]);
    else if (available.length > 1) ambiguous.push(flow);
  }
  const totals = new Map([[target, 1]]);
  let pending = new Map([[target, 1]]);
  let iterations = 0;
  while (iterations < 32 && pending.size) {
    iterations++;
    const next = new Map<string, number>();
    for (const [key, scale] of pending) for (const exchange of processes.get(key)!.exchanges) {
      const supplier = exchange.direction === 'input' ? supplierFor.get(exchange.flow_key) : undefined;
      if (!supplier) continue;
      const [provider, basis] = supplier;
      const amount = scale * exchange.amount / basis;
      if (amount > 1e-15) {
        totals.set(provider, (totals.get(provider) ?? 0) + amount);
        next.set(provider, (next.get(provider) ?? 0) + amount);
      }
    }
    pending = next;
  }
  const aggregate = new Map<string, Exchange>();
  for (const [key, scale] of totals) for (const exchange of processes.get(key)!.exchanges) {
    if (supplierFor.has(exchange.flow_key)) continue;
    const index = JSON.stringify([exchange.direction, exchange.flow_key || `${exchange.name_en}|${exchange.short_description}`, lower(exchange.unit)]);
    const previous = aggregate.get(index);
    if (previous) previous.amount += exchange.amount * scale;
    else aggregate.set(index, { ...exchange, amount: exchange.amount * scale });
  }
  const limitations: string[] = [];
  if (ambiguous.length) limitations.push('multiple_internal_suppliers_left_uneliminated');
  if (pending.size) limitations.push('unconverged_after_32_iterations');
  return { ...common, projected_exchanges: [...aggregate.values()], multiple_internal_suppliers_flows: ambiguous,
    converged: !pending.size, iterations_used: iterations, max_unconverged_scale: Math.max(0, ...pending.values()),
    projection_reliable: !pending.size && !ambiguous.length, limitations };
}

function climateMethod(root: string, db: DatabaseSync) {
  const methodsDir = join(root, 'db/lciamethods');
  const methods: [string, unknown][] = [];
  if (existsSync(methodsDir)) for (const filename of readdirSync(methodsDir).filter(name => name.endsWith('.json')).sort()) {
    try { methods.push([filename, JSON.parse(readFileSync(join(methodsDir, filename), 'utf8'))]); }
    catch (error) { if (!(error instanceof SyntaxError)) throw error; }
  }
  if (!methods.length) for (const row of db.prepare("SELECT key,payload_json FROM payloads WHERE kind='lciamethod' ORDER BY key").iterate()) {
    methods.push([str(row.key), JSON.parse(str(row.payload_json))]);
  }
  let best = -1, method_name: string | null = null;
  let selected = new Map<string, number>();
  for (const [label, doc] of methods) {
    const body = at(doc, 'LCIAMethodDataSet');
    const name = JSON.stringify(at(body, 'LCIAMethodInformation', 'dataSetInformation', 'name') || label)
      .replace(/"(?:\\.|[^"\\])*"|[:,]/g, token => token.length === 1 ? `${token} ` : token);
    const low = name.toLowerCase();
    if (!/climate change|global warming/.test(low)) continue;
    const priority = (/ef|3\.1/.test(low) ? 2 : 1) + (/biogenic|fossil|land use|land transformation/.test(low) ? 0 : 2);
    if (priority <= best) continue;
    const factors = new Map<string, number>();
    for (const row of array(at(body, 'characterisationFactors', 'factor')).filter(isObj)) {
      const uuid = lower(at(row, 'referenceToFlowDataSet', '@refObjectId')), value = Number(row.meanValue);
      if (uuid && row.meanValue != null && Number.isFinite(value)) factors.set(uuid, value);
    }
    if (factors.size) { selected = factors; method_name = name; best = priority; }
  }
  return { method_name, factors: selected };
}

export function estimateClimate(exchanges: Exchange[], method: ReturnType<typeof climateMethod>) {
  const limitations = ['direct_biosphere_outputs_only_upstream_supply_chain_excluded'];
  const unconverted_unit_exchanges: { flow_uuid: string; unit: string; amount: number }[] = [];
  let total = 0, matched_flow_count = 0, exact_unit_total = 0, exact_unit_matched = 0, assumed = 0;
  if (!method.factors.size) return {
    scope: 'direct_elementary_outputs_only_not_full_lcia_matrix', method_name: null,
    kg_co2e: null, exact_unit_only_kg_co2e: null, has_unitless_assumption: false,
    not_full_product_system_lcia: true, matched_flow_count: 0, unconverted_unit_exchanges,
    limitations: ['no_climate_lcia_method_found_in_db'],
  };
  for (const { direction, flow_uuid, unit, amount } of exchanges) {
    const cf = method.factors.get(flow_uuid);
    if (direction !== 'output' || cf === undefined) continue;
    const isUnitless = !unit;
    const factor = isUnitless ? 1 : massUnits[lower(unit)];
    if (factor === undefined) { unconverted_unit_exchanges.push({ flow_uuid, unit, amount }); continue; }
    if (isUnitless) assumed++;
    const contrib = amount * factor * cf;
    total += contrib;
    matched_flow_count++;
    if (!isUnitless) { exact_unit_total += contrib; exact_unit_matched++; }
  }
  if (assumed) limitations.push(`assumed_kg_for_${assumed}_unitless_exchanges`);
  if (unconverted_unit_exchanges.length) limitations.push('skipped_matched_flows_with_unrecognized_or_non_mass_unit');
  return {
    scope: 'direct_elementary_outputs_only_not_full_lcia_matrix', method_name: method.method_name,
    kg_co2e: matched_flow_count ? total : null,
    exact_unit_only_kg_co2e: exact_unit_matched ? exact_unit_total : null,
    has_unitless_assumption: Boolean(assumed),
    not_full_product_system_lcia: true,
    matched_flow_count, unconverted_unit_exchanges, limitations,
  };
}

export function projectionCommand(root: string, args: string[]): number {
  const { positionals: [staging = join(root, 'staging'), ...extra] } = options(args, [], ['json']);
  if (extra.length) throw new Error('Projection takes one staging directory');
  const { records, issues } = readCandidates(root, staging);
  if (issues.length) throw new Error(`Invalid staged candidate: ${issues[0].detail || issues[0].code}`);
  const db = openStore(root);
  try {
    const flows = new Map<string, FlowMeta>();
    for (const row of db.prepare("SELECT key,name_en,name_zh FROM entities WHERE kind='flow'").iterate()) {
      flows.set(str(row.key), { name_en: str(row.name_en), name_zh: str(row.name_zh) });
    }
    for (const record of records.values()) if (record.kind === 'flow') flows.set(record.key, record);
    const processes = new Map([...records.values()].filter(record => record.kind === 'process').map(record => [record.key, parseProcessExchanges(record, flows)]));
    const method = climateMethod(root, db);
    const projections = Object.fromEntries([...processes].map(([key, process]) => {
      const boundary_projection = projectDeliverable(key, processes);
      const mass = { input: 0, output: 0, excluded_exchange_count: 0 };
      for (const exchange of process.exchanges) {
        const factor = massUnits[lower(exchange.unit)];
        if (factor !== undefined && (exchange.direction === 'input' || exchange.direction === 'output')) mass[exchange.direction] += exchange.amount * factor;
        else mass.excluded_exchange_count++;
      }
      return [key, { exchanges: process.exchanges, qref_exchanges: process.qref_exchanges, explicit_mass_units_kg: mass,
        balance_warnings: checkProcessBalanceWarnings(records.get(key)!.payload, key), boundary_projection,
        direct_biosphere_climate_estimate: estimateClimate(boundary_projection.projected_exchanges, method) }];
    }));
    const warnings = ['mass_totals_cover_explicit_mass_units_only', 'projection_follows_staged_suppliers_only'];
    if (!processes.size) warnings.push('no_staged_processes');
    jsonOut({ schema: 'lci-bench.public-science-check.v1', ok: true, command: 'projection', staged_entity_keys: [...records.keys()].sort(),
      processes: projections, applicability_warnings: warnings });
    return 0;
  } finally { db.close(); }
}
