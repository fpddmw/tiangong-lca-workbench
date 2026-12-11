import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { checkCandidateVersion, checkNativeDatasetHygiene, checkProcessBalanceWarnings } from './content-hygiene.ts';
import { decimalText } from './evidence-table.ts';
import { candidateRedlines, flowRedline, loadGuardrails } from './guardrails.ts';
import { KINDS, keyOf, readCandidates, referenceStatus, resolveUnitChain, summarize } from './references.ts';
import { openCorpus, openStore } from './store-cli.ts';
import { array, at, isObj, jsonOut, lower, obj, options, str, UUID, VERSION, workspacePath } from './types.ts';
import type { Candidate, Finding, Obj } from './types.ts';

const dimensionFamilies = [
  'kg g mg ug µg t ton tons tonne tonnes mt lb oz', 'm3 m^3 l liter litre ml dm3 cm3 nm3 sm3',
  'mj gj kj j kwh mwh wh kcal btu', 'm2 m^2 cm2 mm2 km2 ha', 'm2*a m2*yr m2*year m2a',
  'm km cm mm um µm', 'item(s) items item unit units piece pieces pcs p ea', 't*km tkm kg*km tonne*km', 'kbq bq mbq gbq',
].map(units => new Set(units.split(' ')));
const dimension = (unit: string) => dimensionFamilies.findIndex(family => family.has(lower(unit)));
const categories = Object.values(KINDS).map(([kind]) => kind === 'flowproperty' ? 'flowproperties' : `${kind}s`);
const nativeTypes = new Set(Object.values(KINDS).map(([kind]) => kind));
const flowType = (payload: unknown) => lower(at(payload, 'flowDataSet', 'modellingAndValidation', 'LCIMethod', 'typeOfDataSet'));

const decimalPattern = /^([+-]?)(?:(\d+)(?:\.(\d*))?|\.(\d+))(?:[eE]([+-]?\d+))?$/;

type Exact = { coefficient: bigint; exponent: number; text: string };
function exact(value: unknown): Exact | undefined {
  const match = str(value).trim().match(decimalPattern);
  if (!match) return;
  const [, sign, integer = '0', fraction1, fraction2, power = '0'] = match;
  const fraction = fraction1 ?? fraction2;
  const raw = sign + integer + (fraction === undefined || !fraction ? '' : '.' + fraction) + (match[5] ? 'e' + power : '');
  const exponent = Number(power) - (fraction?.length ?? 0);
  if (!Number.isSafeInteger(exponent) || Math.abs(exponent) > 10_000) throw new Error('Exchange decimal exponent exceeds the supported range');
  return { coefficient: BigInt(sign + integer + (fraction ?? '')), exponent,
    text: decimalText(raw.replace(/^\+/, '').replace(/^(-?)0+(?=\d)/, '$1')) };
}

class DecimalSum {
  coefficient = 0n;
  exponent = 0;
  add(amount: Exact | DecimalSum, sign = 1n) {
    const common = Math.min(this.exponent, amount.exponent);
    this.coefficient = this.coefficient * (10n ** BigInt(this.exponent - common)) + sign * amount.coefficient * (10n ** BigInt(amount.exponent - common));
    this.exponent = common;
  }
  toString() { return this.exponent ? decimalText(`${this.coefficient}e${this.exponent}`) : this.coefficient.toString(); }
}

function validManifest(manifest: Obj): string[] {
  const errors: string[] = [];
  const text = (value: unknown): value is string => typeof value === 'string' && !!value.trim();
  if (manifest.schema != null && manifest.schema !== 'lci-bench.submission-manifest.v1') errors.push("Manifest schema must be 'lci-bench.submission-manifest.v1' when declared.");
  if (!Array.isArray(manifest.abstentions ?? [])) errors.push("Manifest 'abstentions' must be a list.");
  else {
    const seen = new Set<string>();
    for (const item of array(manifest.abstentions)) {
      const id = at(item, 'target_id');
      if (!text(id) || seen.has(id)) errors.push('Each abstention needs a unique nonempty target_id.');
      else seen.add(id);
    }
  }
  if (manifest.targets == null) return errors;
  if (!Array.isArray(manifest.targets)) return [...errors, "Manifest 'targets' must be a list when provided."];
  const seen = new Set<string>();
  for (const [idx, row] of manifest.targets.entries()) {
    if (!isObj(row)) { errors.push(`Target[${idx}] must be an object.`); continue; }
    const id = str(row.target_id);
    const prefix = `Target '${id}'`;
    if (!text(row.target_id)) errors.push(`Target[${idx}].target_id must be a non-empty string.`);
    else if (seen.has(id)) errors.push(`Duplicate target_id '${id}' in manifest.`);
    else seen.add(id);
    if (!['built', 'updated', 'abstained_unidentifiable', 'unresolved_gate_blocked', 'budget_exhausted'].includes(str(row.status))) errors.push(`${prefix}: invalid status '${str(row.status)}'.`);
    if (row.derivation_mode != null && !['direct_reported', 'derived', 'disclosed_estimate', 'unknown_or_cutoff'].includes(str(row.derivation_mode))) errors.push(`${prefix}: invalid derivation_mode '${str(row.derivation_mode)}'.`);
    if (!Array.isArray(row.artifacts ?? [])) errors.push(`${prefix}: 'artifacts' must be a list.`);
    else for (const [i, art] of array(row.artifacts).entries()) {
      const pointer = `Target '${id}'.artifacts[${i}]`;
      if (!isObj(art)) { errors.push(`${pointer} must be an object.`); continue; }
      if (!nativeTypes.has(lower(art.kind))) errors.push(`${pointer}: unknown kind '${lower(art.kind)}'.`);
      if (!UUID.test(str(art.uuid))) errors.push(`${pointer}: invalid UUID '${str(art.uuid)}'.`);
      if (!VERSION.test(str(art.version))) errors.push(`${pointer}: invalid version '${str(art.version)}'.`);
    }
    if (!Array.isArray(row.evidence_anchors ?? [])) errors.push(`${prefix}: 'evidence_anchors' must be a list.`);
    else for (const [i, anchor] of array(row.evidence_anchors).entries()) {
      const pointer = `Target '${id}'.evidence_anchors[${i}]`;
      if (!isObj(anchor)) { errors.push(`${pointer} must be an object.`); continue; }
      if (anchor.doc_id != null && !text(anchor.doc_id)) errors.push(`${pointer}: invalid doc_id.`);
      if (anchor.page != null && (!Number.isInteger(anchor.page) || Number(anchor.page) < 1)) errors.push(`${pointer}: page must be int >= 1.`);
      if (anchor.locator != null && !text(anchor.locator)) errors.push(`${pointer}: invalid locator.`);
    }
  }
  return errors;
}

export function closureReport(root: string, staging: string, flowOnly = false) {
  const { records, issues } = readCandidates(root, staging);
  const warnings: Finding[] = [];
  const db = openStore(root);
  const corpus = () => openCorpus(root);
  try {
    const guards = loadGuardrails(root);
    const baseKeys = new Set<string>();
    const producers = new Set<string>();
    const localFlows = new Set<string>();
    const revisions = new Map<string, string[]>();
    const knownFamilies = new Set([...records.keys()].map(key => key.split('@')[0]));
    const overlay = new Map<string, Obj>();
    function addBase(key: string, kind: string, qrefs: string[]) {
      baseKeys.add(key);
      const [family, version] = key.split('@');
      if (knownFamilies.has(family)) {
        const versions = revisions.get(family) ?? [];
        versions.push(version);
        revisions.set(family, versions);
      }
      if (kind === 'flow') localFlows.add(key.slice('flow/'.length));
      if (kind === 'process') for (const flow of qrefs) producers.add(flow);
    }
    for (const row of db.prepare('SELECT key,kind,qref_flows FROM entities').iterate()) {
      addBase(str(row.key), str(row.kind), JSON.parse(str(row.qref_flows) || '[]'));
    }
    for (const category of categories) {
      const dir = join(root, 'db', category);
      if (!existsSync(dir)) continue;
      for (const file of readdirSync(dir).filter(name => name.endsWith('.json')).sort()) {
        const record = summarize(JSON.parse(readFileSync(join(dir, file), 'utf8')), file);
        addBase(record.key, record.kind, record.qref_flow_keys);
        overlay.set(record.key, record.payload);
      }
    }
    for (const record of records.values()) {
      if (baseKeys.has(record.key)) issues.push({ code: 'committed-version-overwrite-forbidden', key: record.key, path: record.path,
        detail: 'Existing committed (kind, uuid, version) is immutable; publish a new version.' });
      overlay.set(record.key, record.payload);
      if (record.kind === 'flow') localFlows.add(record.key.slice('flow/'.length));
      if (record.kind === 'process') for (const flow of record.qref_flow_keys) producers.add(flow);
    }
    const has = (key: string) => baseKeys.has(key) || records.has(key);
    const lookup = db.prepare('SELECT payload_json FROM payloads WHERE key=?');
    const get = (key: string): Obj | undefined => {
      if (!overlay.has(key) && baseKeys.has(key)) {
        const row = lookup.get(key);
        if (row) overlay.set(key, obj(JSON.parse(str(row.payload_json))));
      }
      return overlay.get(key);
    };
    const hasContacts = [...baseKeys, ...records.keys()].some(key => key.startsWith('contact/'));
    const cutoff = new Set<string>(), internal = new Set<string>();
    let boundary = '';
    const manifestPath = join(dirname(workspacePath(root, staging, join(root, 'staging'))), 'submission_manifest.json');
    if (existsSync(manifestPath)) {
      let manifest: Obj = {};
      try { manifest = obj(JSON.parse(readFileSync(workspacePath(root, manifestPath), 'utf8'))); }
      catch (error) { issues.push({ code: 'invalid-submission-manifest', detail: error instanceof Error ? error.message : String(error) }); }
      for (const detail of validManifest(manifest)) issues.push({ code: 'invalid-submission-manifest', detail });
      boundary = lower(manifest.boundary_mode);
      for (const target of array(manifest.targets).filter(isObj)) {
        if (lower(target.boundary_mode)) boundary = lower(target.boundary_mode);
        for (const key of array(target.cutoff_flows)) cutoff.add(lower(key));
        for (const key of array(target.internal_bridge_flows)) internal.add(lower(key));
        for (const art of array(target.artifacts).filter(isObj)) if (art.kind && art.uuid && art.version) {
          const key = keyOf(str(art.kind), str(art.uuid), str(art.version));
          if (!has(key)) issues.push({ code: 'manifest-artifact-missing', target_id: target.target_id ?? null, key });
        }
        for (const anchor of array(target.evidence_anchors).filter(isObj)) if (anchor.doc_id && Number.isInteger(anchor.page)) {
          const corpusDb = corpus();
          try {
            if (!corpusDb.prepare('SELECT 1 FROM pages WHERE doc_id=? AND page=?').get(str(anchor.doc_id), Number(anchor.page))) {
              issues.push({ code: 'manifest-anchor-not-found-in-corpus', target_id: target.target_id ?? null, doc_id: anchor.doc_id, page: anchor.page });
            }
          } finally { corpusDb.close(); }
        }
      }
    }
    const usedFlows = new Set<string>();
    const summaries = new Map<string, Obj>();
    for (const record of records.values()) {
      const { key, kind, path, payload } = record;
      issues.push(...candidateRedlines(record, guards), ...checkCandidateVersion(record.version, path, revisions.get(key.split('@')[0])),
        ...checkNativeDatasetHygiene(payload, path, localFlows));
      warnings.push(...checkProcessBalanceWarnings(payload, path));
      for (const { pointer, target_key } of record.outgoing_refs) {
        if (!has(target_key) && (hasContacts || !target_key.startsWith('contact/'))) issues.push({ code: 'unresolved-reference', key, path, pointer, target_key });
      }
      if (kind === 'lifecyclemodel') {
        for (const ref of array(at(payload, 'lifeCycleModelDataSet', 'lifeCycleModelInformation', 'dataSetInformation', 'referenceToResultingProcess')).filter(isObj)) {
          if (referenceStatus(ref, has).status !== 'bound_local_body') issues.push({ code: 'unresolved-resulting-process', key, path });
        }
      }
      if (kind !== 'process') continue;
      const process = payload.processDataSet;
      const ids = new Set(array(at(process, 'processInformation', 'quantitativeReference', 'referenceToReferenceFlow')).filter(value => value != null).map(str));
      const massIn = new DecimalSum(), massOut = new DecimalSum(), qrefTotal = new DecimalSum();
      const exchanges = [];
      for (const exchange of array(at(process, 'exchanges', 'exchange')).filter(isObj)) {
        const exchange_id = str(exchange['@dataSetInternalID']), direction = str(exchange.exchangeDirection).trim();
        const ref = obj(exchange.referenceToFlowDataSet);
        const status = referenceStatus(ref, has);
        const chain = resolveUnitChain(ref, get);
        const amount = exact(exchange.meanAmount ?? exchange.resultingAmount);
        const is_qref = ids.has(exchange_id);
        if (amount && is_qref && amount.coefficient > 0n) qrefTotal.add(amount);
        if (amount && lower(chain.name) === 'kg') {
          if (lower(direction) === 'input') massIn.add(amount);
          else if (lower(direction) === 'output') massOut.add(amount);
        }
        exchanges.push({ internal_id: exchange_id, is_qref, direction, amount: amount?.text ?? null, unit: str(exchange.unit || chain.name),
          ref_unit: chain.name, flow_type: chain.flow_type, flow_handle: chain.flow_handle, chain_status: chain.chain_status });
        if (!isObj(exchange.referenceToFlowDataSet)) {
          issues.push({ code: 'missing-exchange-flow-ref', key, exchange_id });
          continue;
        }
        if (status.status !== 'bound_local_body') {
          issues.push({ code: 'unresolved-exchange-flow', key, exchange_id, detail: status });
          continue;
        }
        const [, uuid, version] = str(status.handle).split('/');
        const flow_key = keyOf('flow', uuid, version);
        usedFlows.add(flow_key);
        const code = flowRedline(uuid, version, guards);
        if (code) issues.push({ code, path, exchange_id, flow_key: `${uuid}@${version}` });
        const fdoc = get(flow_key);
        const cats = array(at(fdoc, 'flowDataSet', 'flowInformation', 'dataSetInformation', 'classificationInformation', 'elementaryFlowCategorization', 'category'));
        if (lower(direction) === 'input' && flowType(fdoc) === 'elementary flow' && cats.some(cat => lower(typeof cat === 'string' ? cat : at(cat, '#text')).includes('emission'))) {
          issues.push({ code: 'elementary-emission-as-input', key, path, exchange_id, flow_key });
        }
        const declared_unit = str(exchange.unit).trim();
        if (chain.chain_status !== 'resolved') issues.push({ code: 'broken-flow-unit-chain', key, path, exchange_id, detail: chain.chain_status });
        else if (declared_unit && !chain.factors.has(declared_unit) && (dimension(declared_unit) < 0 || dimension(declared_unit) !== dimension(chain.name))) {
          issues.push({ code: 'exchange-unit-dimension-mismatch', key, path, exchange_id, declared_unit, reference_unit: chain.name });
        }
      }
      const residual = new DecimalSum();
      residual.add(massIn); residual.add(massOut, -1n);
      summaries.set(key, { key, name_en: record.name_en, name_zh: record.name_zh, location: record.location, qref_total: qrefTotal.toString(),
        mass_kg_ledger: { input: massIn.toString(), output: massOut.toString(), residual_in_minus_out: residual.toString() }, exchanges });
    }
    if (!flowOnly) for (const flow_key of [...records.keys()].filter(key => key.startsWith('flow/')).sort()) {
      if (baseKeys.has(flow_key) || flowType(get(flow_key)) === 'elementary flow' || producers.has(flow_key) || cutoff.has(lower(flow_key))) continue;
      if (!usedFlows.has(flow_key) || internal.has(lower(flow_key)) || boundary === 'closed_internal_chain') issues.push({ code: 'unclosed-new-technosphere-flow', flow_key,
        detail: 'Orphan or declared internal-bridge product/waste Flow has neither a QRef supplier/treatment Process nor a cutoff declaration.' });
      else warnings.push({ code: 'open-boundary-new-technosphere-flow', flow_key,
        detail: 'Newly created product/waste Flow is referenced by a staged Process without a local QRef supplier or cutoff manifest entry; accepted as open unit-process boundary.' });
    }
    const added_or_updated_keys = [...records.keys()].sort();
    return { schema: 'lci-bench.state-closure-report.v1', ok: !issues.length, staged_count: records.size, issues, warnings,
      projection: { schema: 'lci-bench.changeset-projection.v1', added_or_updated_keys,
        net_new_keys: added_or_updated_keys.filter(key => !baseKeys.has(key)), process_projections: [...summaries.keys()].sort().map(key => summaries.get(key)) } };
  } finally { db.close(); }
}

export function closureCommand(root: string, args: string[]): number {
  const { values, positionals: [staging = join(root, 'staging'), ...extra] } = options(args, [], ['flow-only', 'json']);
  if (extra.length) throw new Error('Closure takes one staging directory');
  const report = closureReport(root, staging, values['flow-only'] === true);
  jsonOut(report);
  return report.ok ? 0 : 1;
}
