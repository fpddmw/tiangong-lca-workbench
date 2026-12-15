import { createHash } from 'node:crypto';
import { existsSync, lstatSync, readFileSync, readdirSync, realpathSync } from 'node:fs';
import { dirname, isAbsolute, join, relative, resolve } from 'node:path';
import { checkCandidateVersion, checkNativeDatasetHygiene, checkProcessBalanceWarnings } from './content-hygiene.ts';
import { decimalText } from './evidence-table.ts';
import { candidateRedlines, flowRedline, loadGuardrails } from './guardrails.ts';
import { KINDS, keyOf, readCandidates, referenceStatus, resolveUnitChain, summarize } from './references.ts';
import { openCorpus, openStore } from './store-cli.ts';
import { array, at, inside, isObj, jsonOut, lower, obj, options, str, UUID, VERSION, workspacePath } from './types.ts';
import type { Candidate, Finding, Obj } from './types.ts';

const VALID_DISPOSITIONS = new Set([
  'independent_provider',
  'coproduct_only',
  'internal_recycle',
  'waste_treatment',
  'insufficient_evidence',
  'identity_conflict',
]);
const VALID_ALLOCATION_MODES = new Set(['additive', 'subdivision', 'system_expansion']);
const GOVERNANCE_ARTIFACTS = new Set([
  'target-dispositions.json',
  'allocation-ledger.json',
  'evidence-anchors.json',
]);
const DENIED_ANCHOR_PARTS = new Set([
  '.bench_control',
  'private_eval',
  '.review',
  '.secrets',
  '.env',
  'packets',
  'receipts',
]);
const SHA256_RE = /^[0-9a-f]{64}$/;
const MANIFEST_SCHEMA_V2 = 'lci-bench.submission-manifest.v2';
const MANIFEST_SCHEMA_V1 = 'lci-bench.submission-manifest.v1';
const MANIFEST_SCHEMAS = new Set([MANIFEST_SCHEMA_V2, MANIFEST_SCHEMA_V1]);
const TARGET_ACTIONS = new Set(['supply', 'reuse', 'limited', 'decline', 'report']);
const TARGET_STATUSES = new Set([
  'built',
  'updated',
  'abstained_unidentifiable',
  'unresolved_gate_blocked',
  'budget_exhausted',
]);
const DERIVATION_MODES = new Set([
  'direct_reported',
  'derived',
  'disclosed_estimate',
  'unknown_or_cutoff',
]);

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

function strictNum(value: unknown): number | undefined {
  if (typeof value === 'number') return Number.isFinite(value) ? value : undefined;
  if (typeof value === 'string') {
    const trimmed = value.trim();
    if (!trimmed || !decimalPattern.test(trimmed)) return undefined;
    const n = Number(trimmed);
    return Number.isFinite(n) ? n : undefined;
  }
  return undefined;
}

function findNonSymlinkArtifact(paths: string[], code: string, issues: Finding[]): string | null {
  for (const p of paths) {
    let st: ReturnType<typeof lstatSync>;
    try {
      st = lstatSync(p);
    } catch (error) {
      if ((error as NodeJS.ErrnoException)?.code !== 'ENOENT') {
        issues.push({ code, path: p, detail: error instanceof Error ? error.message : String(error) });
        return null;
      }
      continue;
    }
    if (st.isSymbolicLink() || !st.isFile()) {
      issues.push({ code, path: p, detail: 'Governance artifact must be a regular file (no symlinks)' });
      return null;
    }
    return p;
  }
  return null;
}

function outputAliases(row: Obj): string[] {
  const aliases: string[] = [];
  const proc = lower(row.process_uuid);
  if (proc) aliases.push(`proc:${proc}`);
  const flow = lower(row.flow_uuid);
  if (flow) aliases.push(`flow:${flow}`);
  const prod = lower(row.product);
  if (prod) aliases.push(`prod:${prod}`);
  return aliases;
}

function stagedProcessByUuid(records: Map<string, Candidate>, procUuid: string): Candidate | undefined {
  const norm = lower(procUuid);
  for (const rec of records.values()) {
    if (rec.kind === 'process' && rec.uuid === norm) return rec;
  }
  return undefined;
}

function stagedProcessExchangeLoad(
  rec: Candidate,
  flowUuid: string,
  direction?: string,
): { found: boolean; amount: number; qrefAmount: number } {
  const proc = rec.payload.processDataSet;
  const qrefIds = new Set(
    array(at(proc, 'processInformation', 'quantitativeReference', 'referenceToReferenceFlow'))
      .filter(v => v != null)
      .map(str),
  );
  let qrefAmount = 0;
  let total = 0;
  let found = false;
  const wantFlow = lower(flowUuid);
  const wantDir = direction ? lower(direction) : '';
  for (const ex of array(at(proc, 'exchanges', 'exchange')).filter(isObj)) {
    const id = str(ex['@dataSetInternalID']);
    const amt = strictNum(ex.meanAmount) ?? strictNum(ex.resultingAmount);
    if (qrefIds.has(id) && amt !== undefined && amt > 0) qrefAmount += amt;
    const refUid = lower(at(ex, 'referenceToFlowDataSet', '@refObjectId'));
    const exDir = lower(ex.exchangeDirection);
    if (refUid === wantFlow && (!wantDir || exDir === wantDir)) {
      found = true;
      if (amt !== undefined) total += amt;
    }
  }
  return { found, amount: total, qrefAmount: qrefAmount > 0 ? qrefAmount : 1 };
}

function checkAllocationLedger(
  searchDirs: string[],
  records: Map<string, Candidate>,
  issues: Finding[],
): Obj | null {
  const candidates = searchDirs.map(dir => join(dir, 'allocation-ledger.json'));
  const ledgerPath = findNonSymlinkArtifact(candidates, 'allocation-ledger-invalid', issues);
  if (!ledgerPath) return null;
  let ledger: Obj;
  try {
    const parsed: unknown = JSON.parse(readFileSync(ledgerPath, 'utf8'));
    if (!isObj(parsed)) throw new Error('allocation-ledger.json root must be a JSON object');
    ledger = parsed;
  } catch (error) {
    issues.push({
      code: 'allocation-ledger-invalid',
      path: ledgerPath,
      detail: error instanceof Error ? error.message : String(error),
    });
    return null;
  }

  const rawMode = ledger.allocation_mode === undefined ? 'additive' : ledger.allocation_mode;
  const method = typeof rawMode === 'string' ? lower(rawMode) : '';
  if (!VALID_ALLOCATION_MODES.has(method)) {
    issues.push({
      code: 'allocation-mode-invalid',
      path: ledgerPath,
      allocation_mode: rawMode ?? null,
      detail: `allocation_mode must be one of ${[...VALID_ALLOCATION_MODES].join(', ')} (got ${JSON.stringify(rawMode)})`,
    });
  }

  if (!Array.isArray(ledger.outputs) || ledger.outputs.length === 0) {
    issues.push({ code: 'allocation-ledger-empty', path: ledgerPath, detail: 'outputs array must be non-empty' });
    return null;
  }

  type OutputEntry = { id: string; share?: number; qty?: number; process_uuid: string; flow_uuid: string; product: string };
  const outputMeta = new Map<string, OutputEntry>();
  const aliasToOutputs = new Map<string, Set<string>>();
  let shareSum = 0;
  let validShareCount = 0;
  for (const rawOut of ledger.outputs) {
    if (!isObj(rawOut)) {
      issues.push({ code: 'allocation-output-invalid', path: ledgerPath, detail: 'Each output entry must be an object' });
      continue;
    }
    const aliases = outputAliases(rawOut);
    if (!aliases.length) {
      issues.push({ code: 'allocation-output-identity-missing', path: ledgerPath, entry: rawOut });
      continue;
    }
    const id = aliases[0];
    if (outputMeta.has(id)) {
      issues.push({ code: 'allocation-output-duplicate', path: ledgerPath, output: id });
      continue;
    }
    const share = strictNum(rawOut.share);
    const qty = strictNum(rawOut.net_quantity);
    if (method === 'additive' || rawOut.share !== undefined) {
      if (share === undefined || share < 0 || share > 1) {
        issues.push({ code: 'allocation-share-invalid', path: ledgerPath, output: rawOut.product ?? rawOut.process_uuid ?? id });
      } else {
        shareSum += share;
        validShareCount += 1;
      }
    }
    if (qty === undefined || qty <= 0) {
      issues.push({ code: 'allocation-quantity-invalid', path: ledgerPath, output: rawOut.product ?? rawOut.process_uuid ?? id });
    }
    outputMeta.set(id, {
      id,
      share,
      qty,
      process_uuid: lower(rawOut.process_uuid),
      flow_uuid: lower(rawOut.flow_uuid),
      product: str(rawOut.product),
    });
    for (const alias of aliases) {
      if (!aliasToOutputs.has(alias)) aliasToOutputs.set(alias, new Set());
      aliasToOutputs.get(alias)!.add(id);
    }
  }

  const resolveOutputRow = (row: Obj): OutputEntry | null => {
    const aliases = outputAliases(row);
    if (!aliases.length) return null;
    const matched = new Set<string>();
    for (const alias of aliases) {
      const hits = aliasToOutputs.get(alias);
      if (hits) for (const hit of hits) matched.add(hit);
    }
    if (matched.size !== 1) return null;
    const [onlyId] = matched;
    const entry = outputMeta.get(onlyId)!;
    if (lower(row.process_uuid) && entry.process_uuid && lower(row.process_uuid) !== entry.process_uuid) return null;
    if (lower(row.flow_uuid) && entry.flow_uuid && lower(row.flow_uuid) !== entry.flow_uuid) return null;
    if (lower(row.product) && entry.product && lower(row.product) !== lower(entry.product)) return null;
    return entry;
  };

  if (method === 'additive' && (validShareCount !== outputMeta.size || Math.abs(shareSum - 1.0) > 1e-6)) {
    issues.push({
      code: 'allocation-share-sum-mismatch',
      path: ledgerPath,
      share_sum: Number(shareSum.toFixed(9)),
      detail: `Additive allocation shares must sum to 1.0 (got ${shareSum.toFixed(6)})`,
    });
  }

  const rawExchanges = ledger.exchanges;
  if (!Array.isArray(rawExchanges) || rawExchanges.length === 0) {
    if (method === 'additive' || method === 'subdivision') {
      issues.push({
        code: 'allocation-exchanges-empty',
        path: ledgerPath,
        detail: `exchanges array must be non-empty for ${method} allocation verification`,
      });
    }
    return { path: ledgerPath, method, outputs: outputMeta.size, share_sum: Number(shareSum.toFixed(9)), checked_exchanges: 0 };
  }

  let checkedExchanges = 0;
  for (const rawEx of rawExchanges) {
    if (!isObj(rawEx)) {
      issues.push({ code: 'allocation-exchange-invalid', path: ledgerPath, detail: 'Exchange entry must be an object' });
      continue;
    }
    const exLabel = rawEx.name ?? rawEx.flow_uuid ?? 'unnamed';
    const shared = rawEx.shared_total === undefined ? 0 : strictNum(rawEx.shared_total);
    if (shared === undefined || shared < 0) {
      issues.push({
        code: 'allocation-exchange-invalid',
        path: ledgerPath,
        exchange: exLabel,
        detail: 'shared_total must be a finite non-negative number',
      });
      continue;
    }
    if (method === 'subdivision' && Math.abs(shared) > 1e-12) {
      issues.push({
        code: 'allocation-subdivision-shared-nonzero',
        path: ledgerPath,
        exchange: exLabel,
        shared_total: shared,
        detail: `Subdivision ledger must have shared_total=0 (got ${shared}); use additive allocation for shared burdens`,
      });
    }
    if (!Array.isArray(rawEx.allocated_unit_loads) || rawEx.allocated_unit_loads.length === 0) {
      issues.push({
        code: 'allocation-exchange-invalid',
        path: ledgerPath,
        exchange: exLabel,
        detail: 'allocated_unit_loads must be a non-empty array',
      });
      continue;
    }
    let reconstructed = 0;
    let dedicatedTotal = 0;
    let rowInvalid = false;
    const seenOutputs = new Set<string>();
    const exFlowUuid = lower(rawEx.flow_uuid);
    const exDir = str(rawEx.direction).trim();

    for (const rawRow of rawEx.allocated_unit_loads) {
      if (!isObj(rawRow)) {
        issues.push({ code: 'allocation-exchange-invalid', path: ledgerPath, exchange: exLabel, detail: 'Allocated row must be an object' });
        rowInvalid = true;
        continue;
      }
      const meta = resolveOutputRow(rawRow);
      if (!meta) {
        issues.push({ code: 'allocation-output-mismatch', path: ledgerPath, exchange: exLabel, output: rawRow.product ?? rawRow.process_uuid ?? '' });
        rowInvalid = true;
        continue;
      }
      const rowId = meta.id;
      if (seenOutputs.has(rowId)) {
        issues.push({ code: 'allocation-output-duplicate', path: ledgerPath, exchange: exLabel, output: rowId });
        rowInvalid = true;
        continue;
      }
      seenOutputs.add(rowId);

      const q = strictNum(rawRow.net_quantity);
      const b = strictNum(rawRow.unit_load);
      const d = rawRow.dedicated_load === undefined ? 0 : strictNum(rawRow.dedicated_load);
      if (q === undefined || q <= 0 || b === undefined || b < 0 || d === undefined || d < 0) {
        issues.push({
          code: 'allocation-exchange-invalid',
          path: ledgerPath,
          exchange: exLabel,
          output: rowId,
          detail: 'net_quantity must be > 0 and unit_load / dedicated_load must be finite non-negative numbers',
        });
        rowInvalid = true;
        continue;
      }
      if (meta.qty !== undefined && Math.abs(q - meta.qty) > Math.max(1e-9, meta.qty * 1e-6)) {
        issues.push({
          code: 'allocation-quantity-mismatch',
          path: ledgerPath,
          exchange: exLabel,
          output: rowId,
          expected_quantity: meta.qty,
          actual_quantity: q,
        });
      }
      if (method === 'additive' && meta.share !== undefined) {
        const expectedUnitLoad = (meta.share * shared + d) / q;
        const unitTol = Math.max(1e-9, Math.abs(expectedUnitLoad) * 1e-4);
        if (!Number.isFinite(expectedUnitLoad) || Math.abs(b - expectedUnitLoad) > unitTol) {
          issues.push({
            code: 'allocation-unit-load-mismatch',
            path: ledgerPath,
            exchange: exLabel,
            output: rowId,
            expected_unit_load: expectedUnitLoad,
            actual_unit_load: b,
            detail: `Unit load b_i=${b} differs from (w_i*X + D_i)/Q_i=${expectedUnitLoad}`,
          });
        }
      } else if (method === 'subdivision') {
        const expectedUnitLoad = d / q;
        const unitTol = Math.max(1e-9, Math.abs(expectedUnitLoad) * 1e-4);
        if (!Number.isFinite(expectedUnitLoad) || Math.abs(b - expectedUnitLoad) > unitTol) {
          issues.push({
            code: 'allocation-unit-load-mismatch',
            path: ledgerPath,
            exchange: exLabel,
            output: rowId,
            expected_unit_load: expectedUnitLoad,
            actual_unit_load: b,
            detail: `Subdivision unit load b_i=${b} differs from D_i/Q_i=${expectedUnitLoad}`,
          });
        }
      }
      const procUid = lower(rawRow.process_uuid) || meta.process_uuid;
      if (procUid && exFlowUuid) {
        const stagedProc = stagedProcessByUuid(records, procUid);
        if (stagedProc) {
          const staged = stagedProcessExchangeLoad(stagedProc, exFlowUuid, exDir || undefined);
          const expectedStaged = b * staged.qrefAmount;
          const stagedTol = Math.max(1e-9, Math.abs(expectedStaged) * 1e-4);
          const missingNonZero = !staged.found && Math.abs(expectedStaged) > stagedTol;
          const valueDiverged = staged.found && Math.abs(staged.amount - expectedStaged) > stagedTol;
          if (missingNonZero || !Number.isFinite(expectedStaged) || valueDiverged) {
            issues.push({
              code: 'allocation-staged-exchange-mismatch',
              path: ledgerPath,
              exchange: exLabel,
              process_uuid: procUid,
              flow_uuid: exFlowUuid,
              expected_amount: expectedStaged,
              staged_amount: staged.found ? staged.amount : null,
              detail: `Staged Process ${procUid} exchange for flow ${exFlowUuid} differs from allocation-ledger unit_load`,
            });
          }
        }
      }
      reconstructed += q * b;
      dedicatedTotal += d;
    }

    if (seenOutputs.size !== outputMeta.size) {
      issues.push({
        code: 'allocation-output-coverage-incomplete',
        path: ledgerPath,
        exchange: exLabel,
        expected_outputs: outputMeta.size,
        covered_outputs: seenOutputs.size,
      });
    }
    const expected = shared + dedicatedTotal;
    const tol = Math.max(1e-9, Math.abs(expected) * 1e-4);
    checkedExchanges += 1;
    if (!rowInvalid && (method === 'additive' || method === 'subdivision')) {
      if (!Number.isFinite(reconstructed) || !Number.isFinite(expected) || Math.abs(reconstructed - expected) > tol) {
        issues.push({
          code: 'allocation-conservation-mismatch',
          path: ledgerPath,
          exchange: exLabel,
          expected,
          reconstructed,
          detail: `Allocated sum Σ(Q_i * b_i)=${reconstructed} differs from X + ΣD_i=${expected}`,
        });
      }
    }
  }
  return {
    path: ledgerPath,
    method,
    outputs: outputMeta.size,
    share_sum: Number(shareSum.toFixed(9)),
    checked_exchanges: checkedExchanges,
  };
}

function collectStagedExchanges(records: Map<string, Candidate>): { exchanges: Set<string>; qrefs: Set<string> } {
  const exchanges = new Set<string>();
  const qrefs = new Set<string>();
  for (const rec of records.values()) {
    if (rec.kind !== 'process') continue;
    const proc = rec.payload.processDataSet;
    const qrefIds = new Set(
      array(at(proc, 'processInformation', 'quantitativeReference', 'referenceToReferenceFlow'))
        .filter(v => v != null)
        .map(str),
    );
    for (const ex of array(at(proc, 'exchanges', 'exchange')).filter(isObj)) {
      const ref = obj(ex.referenceToFlowDataSet);
      const uid = lower(ref['@refObjectId']);
      const ver = str(ref['@version']).trim();
      const dir = lower(ex.exchangeDirection);
      if (uid && ver && dir) {
        const key = `${uid}@${ver}:${dir}`;
        exchanges.add(key);
        if (qrefIds.has(str(ex['@dataSetInternalID']))) qrefs.add(key);
      }
    }
  }
  return { exchanges, qrefs };
}

function loadTaskTargetKeys(searchDirs: string[]): Set<string> | null {
  for (const dir of searchDirs) {
    const taskPath = join(dir, 'task.json');
    if (!existsSync(taskPath)) continue;
    try {
      if (lstatSync(taskPath).isSymbolicLink()) return null;
      const task = obj(JSON.parse(readFileSync(taskPath, 'utf8')));
      const rawTargets = at(task, 'raw', '目标流明细') ?? task.target_flows;
      if (rawTargets == null) continue;
      const parsed = typeof rawTargets === 'string' ? JSON.parse(rawTargets) : rawTargets;
      if (!Array.isArray(parsed) || !parsed.length) continue;
      const keys = new Set<string>();
      for (const t of parsed) {
        if (!isObj(t)) continue;
        const uid = lower(t.uuid);
        const ver = str(t.version).trim();
        const dirVal = lower(t['方向'] ?? t.direction);
        if (uid && ver && dirVal) keys.add(`${uid}@${ver}:${dirVal}`);
      }
      if (keys.size) return keys;
    } catch {
      return null;
    }
  }
  return null;
}

function checkTargetDispositions(
  searchDirs: string[],
  records: Map<string, Candidate>,
  issues: Finding[],
): Obj | null {
  const candidates = searchDirs.map(dir => join(dir, 'target-dispositions.json'));
  const dispPath = findNonSymlinkArtifact(candidates, 'target-dispositions-invalid', issues);
  if (!dispPath) return null;
  let doc: Obj;
  try {
    const parsed: unknown = JSON.parse(readFileSync(dispPath, 'utf8'));
    if (!isObj(parsed)) throw new Error('target-dispositions.json root must be a JSON object');
    doc = parsed;
  } catch (error) {
    issues.push({
      code: 'target-dispositions-invalid',
      path: dispPath,
      detail: error instanceof Error ? error.message : String(error),
    });
    return null;
  }
  const rawRows = doc.targets ?? doc.dispositions;
  if (!Array.isArray(rawRows) || !rawRows.length) {
    issues.push({ code: 'target-dispositions-empty', path: dispPath, detail: 'targets/dispositions array must be non-empty' });
    return null;
  }
  const seen = new Map<string, string>();
  const hasStagedProcess = [...records.values()].some(r => r.kind === 'process');
  const { exchanges: stagedExchanges, qrefs: stagedQrefs } = collectStagedExchanges(records);
  for (const rawRow of rawRows) {
    if (!isObj(rawRow)) {
      issues.push({ code: 'target-disposition-invalid', path: dispPath, detail: 'Each disposition entry must be an object' });
      continue;
    }
    const uid = lower(rawRow.uuid);
    const ver = str(rawRow.version).trim();
    const dir = lower(rawRow.direction ?? rawRow['方向']);
    const disposition = lower(rawRow.disposition);
    const key = `${uid}@${ver}:${dir}`;
    if (!UUID.test(uid) || !VERSION.test(ver) || (dir !== 'input' && dir !== 'output')) {
      issues.push({ code: 'target-disposition-identity-missing', path: dispPath, entry: rawRow });
      continue;
    }
    if (seen.has(key)) {
      issues.push({ code: 'target-disposition-duplicate', path: dispPath, target: key });
      continue;
    }
    seen.set(key, disposition);
    if (!VALID_DISPOSITIONS.has(disposition)) {
      issues.push({ code: 'target-disposition-invalid-state', path: dispPath, target: key, disposition });
    }
    if (!str(rawRow.rationale ?? rawRow.evidence).trim()) {
      issues.push({ code: 'target-disposition-rationale-missing', path: dispPath, target: key });
    }
    if (disposition === 'internal_recycle' && stagedExchanges.has(key)) {
      issues.push({
        code: 'internal-recycle-exposed',
        path: dispPath,
        target: key,
        detail: `Target disposed as internal_recycle must not appear as an external exchange: ${key}`,
      });
    }
    if ((disposition === 'insufficient_evidence' || disposition === 'identity_conflict') && stagedExchanges.has(key)) {
      issues.push({
        code: 'contradictory-target-disposition',
        path: dispPath,
        target: key,
        disposition,
        detail: `Target disposed as ${disposition} must not appear in staged Process exchanges: ${key}`,
      });
    }
    if (disposition === 'coproduct_only' && stagedQrefs.has(key)) {
      issues.push({
        code: 'coproduct-disposed-as-qref',
        path: dispPath,
        target: key,
        detail: `Target disposed as coproduct_only must not be a Process quantitative reference: ${key}`,
      });
    }
    if (hasStagedProcess && (disposition === 'independent_provider' || disposition === 'waste_treatment') && !stagedQrefs.has(key)) {
      issues.push({
        code: 'target-provider-qref-missing',
        path: dispPath,
        target: key,
        disposition,
        detail: `Target disposed as ${disposition} is missing from staged Process quantitative references: ${key}`,
      });
    }
    if (hasStagedProcess && disposition === 'coproduct_only' && !stagedExchanges.has(key)) {
      issues.push({
        code: 'target-coproduct-exchange-missing',
        path: dispPath,
        target: key,
        detail: `Target disposed as coproduct_only is missing from staged Process exchanges: ${key}`,
      });
    }
  }
  const taskTargets = loadTaskTargetKeys(searchDirs);
  if (taskTargets) {
    for (const expectedKey of taskTargets) {
      if (!seen.has(expectedKey)) {
        issues.push({
          code: 'target-disposition-incomplete',
          path: dispPath,
          target: expectedKey,
          detail: `target-dispositions.json omits declared task target ${expectedKey}`,
        });
      }
    }
    for (const declaredKey of seen.keys()) {
      if (!taskTargets.has(declaredKey)) {
        issues.push({
          code: 'target-disposition-unknown',
          path: dispPath,
          target: declaredKey,
          detail: `target-dispositions.json contains undeclared target ${declaredKey}`,
        });
      }
    }
  }
  return { path: dispPath, count: seen.size };
}

type FileShaVerification =
  | { ok: true; actual: string; realTarget: string }
  | { ok: false; detail: string; expected_sha256?: string; actual_sha256?: string };

type RegistryEntry = {
  doc_id: string;
  file: string;
  sha256: string;
  citation: string;
};

type LoadedEvidenceRegistry = {
  exists: boolean;
  path: string;
  entries: Map<string, RegistryEntry>;
  error?: string;
};

function isValidEntityKey(value: unknown): value is string {
  if (typeof value !== 'string') return false;
  const slash = value.indexOf('/');
  const atIdx = value.indexOf('@', slash + 1);
  if (slash <= 0 || atIdx <= slash + 1) return false;
  const kind = value.slice(0, slash).toLowerCase();
  const ident = value.slice(slash + 1, atIdx);
  const ver = value.slice(atIdx + 1);
  return nativeTypes.has(kind) && UUID.test(ident) && VERSION.test(ver);
}

function isSafeRelPath(value: unknown): value is string {
  if (typeof value !== 'string' || !value.trim() || value.includes('\0') || isAbsolute(value)) return false;
  return !value.split(/[\\/]/).includes('..');
}

function verifyWorkspaceFileSha(
  realRoot: string,
  relPath: unknown,
  expectedSha: unknown,
): FileShaVerification {
  const want = typeof expectedSha === 'string' ? expectedSha : '';
  if (!isSafeRelPath(relPath) || !SHA256_RE.test(want)) {
    return {
      ok: false,
      detail: `Invalid source_relpath or 64-hex source_sha256: ${str(relPath)}`,
    };
  }
  const rawTarget = resolve(realRoot, relPath);
  if (!inside(realRoot, rawTarget)) {
    return {
      ok: false,
      detail: `Anchor source_relpath escapes workspace: ${relPath}`,
    };
  }
  try {
    const st = lstatSync(rawTarget);
    if (st.isSymbolicLink() || !st.isFile()) {
      return { ok: false, detail: 'Anchor target must be a regular file (no symlinks)' };
    }
    const realTarget = realpathSync(rawTarget);
    if (realTarget !== rawTarget || !inside(realRoot, realTarget)) {
      return { ok: false, detail: 'Anchor target resolves through a symlink or outside workspace' };
    }
    const relParts = relative(realRoot, realTarget).split(/[\\/]/);
    if (relParts.some(part => DENIED_ANCHOR_PARTS.has(part))) {
      return { ok: false, detail: 'Anchor target points to a private or protected workspace path' };
    }
    const actual = createHash('sha256').update(readFileSync(realTarget)).digest('hex');
    if (actual !== want) {
      return {
        ok: false,
        expected_sha256: want,
        actual_sha256: actual,
        detail: `SHA-256 mismatch for ${relPath}: expected ${want}, got ${actual}`,
      };
    }
    return { ok: true, actual, realTarget };
  } catch (error) {
    return { ok: false, detail: error instanceof Error ? error.message : String(error) };
  }
}

function loadEvidenceRegistry(realRoot: string): LoadedEvidenceRegistry {
  const regPath = join(realRoot, 'evidence', 'registry.json');
  let st: ReturnType<typeof lstatSync>;
  try {
    st = lstatSync(regPath);
  } catch (error) {
    if ((error as NodeJS.ErrnoException)?.code === 'ENOENT') {
      return { exists: false, path: regPath, entries: new Map() };
    }
    return {
      exists: true,
      path: regPath,
      entries: new Map(),
      error: error instanceof Error ? error.message : String(error),
    };
  }
  if (st.isSymbolicLink() || !st.isFile()) {
    return {
      exists: true,
      path: regPath,
      entries: new Map(),
      error: 'evidence/registry.json must be a regular file (no symlinks)',
    };
  }
  const realReg = realpathSync(regPath);
  if (realReg !== regPath || !inside(realRoot, realReg)) {
    return {
      exists: true,
      path: regPath,
      entries: new Map(),
      error: 'evidence/registry.json resolves through a symlink or outside workspace',
    };
  }
  try {
    const raw: unknown = JSON.parse(readFileSync(realReg, 'utf8'));
    let rawEntries: unknown[];
    if (Array.isArray(raw)) {
      rawEntries = raw;
    } else if (isObj(raw)) {
      if (Array.isArray(raw.entries)) rawEntries = raw.entries;
      else if (Array.isArray(raw.documents)) rawEntries = raw.documents;
      else if (raw.entries === undefined && raw.documents === undefined) rawEntries = [];
      else throw new Error('evidence/registry.json entries/documents must be an array');
    } else {
      throw new Error('evidence/registry.json must be a JSON object or array');
    }
    const entries = new Map<string, RegistryEntry>();
    for (const item of rawEntries) {
      if (!isObj(item)) continue;
      const doc_id = typeof item.doc_id === 'string' ? item.doc_id.trim() : '';
      if (!doc_id) continue;
      const file = typeof item.file === 'string' ? item.file.trim() : '';
      const sha256 = typeof item.sha256 === 'string' ? item.sha256.trim() : '';
      const citation =
        item.citation === undefined || item.citation === null
          ? 'page'
          : typeof item.citation === 'string'
            ? item.citation.trim().toLowerCase()
            : '';
      entries.set(doc_id, { doc_id, file, sha256, citation });
    }
    return { exists: true, path: realReg, entries };
  } catch (error) {
    return {
      exists: true,
      path: realReg,
      entries: new Map(),
      error: error instanceof Error ? error.message : String(error),
    };
  }
}

function hasCorpusDb(root: string): boolean {
  return (
    existsSync(join(root, 'corpus', '_corpus_fts.sqlite')) ||
    existsSync(join(root, 'corpus', 'corpus_fts.sqlite'))
  );
}

function checkEvidenceAnchors(
  root: string,
  searchDirs: string[],
  issues: Finding[],
): Obj | null {
  const candidates = searchDirs.map(dir => join(dir, 'evidence-anchors.json'));
  const anchorsPath = findNonSymlinkArtifact(candidates, 'evidence-anchors-invalid', issues);
  if (!anchorsPath) return null;
  let anchors: unknown[];
  try {
    const raw: unknown = JSON.parse(readFileSync(anchorsPath, 'utf8'));
    if (Array.isArray(raw)) {
      anchors = raw;
    } else if (isObj(raw) && Array.isArray(raw.anchors)) {
      anchors = raw.anchors;
    } else {
      throw new Error('evidence-anchors.json must be an array or {anchors: [...]}');
    }
    if (anchors.some(entry => !isObj(entry))) {
      throw new Error('anchors must be an array of objects');
    }
  } catch (error) {
    issues.push({
      code: 'evidence-anchors-invalid',
      path: anchorsPath,
      detail: error instanceof Error ? error.message : String(error),
    });
    return null;
  }

  const realRoot = realpathSync(root);
  let verified = 0;
  for (const entry of anchors as Obj[]) {
    const check = verifyWorkspaceFileSha(realRoot, entry.source_relpath, entry.source_sha256);
    if (!check.ok) {
      issues.push({
        code: 'evidence-anchor-sha-mismatch',
        path: anchorsPath,
        source_relpath: typeof entry.source_relpath === 'string' ? entry.source_relpath : null,
        ...(check.expected_sha256 ? { expected_sha256: check.expected_sha256 } : {}),
        ...(check.actual_sha256 ? { actual_sha256: check.actual_sha256 } : {}),
        detail: check.detail,
      });
      continue;
    }
    verified += 1;
  }
  return { path: anchorsPath, count: anchors.length, verified };
}

function validManifest(manifest: unknown): string[] {
  const errors: string[] = [];
  if (!isObj(manifest)) return ['Manifest must be a JSON object.'];
  const text = (value: unknown): value is string => typeof value === 'string' && value.trim().length > 0;
  const isNonEmptyLimitations = (value: unknown): boolean =>
    text(value) || (Array.isArray(value) && value.length > 0 && value.every(item => text(item)));

  const schema = manifest.schema;
  if (schema !== undefined && schema !== null && (typeof schema !== 'string' || !MANIFEST_SCHEMAS.has(schema))) {
    errors.push(`Manifest schema must be '${MANIFEST_SCHEMA_V2}' or '${MANIFEST_SCHEMA_V1}' when declared.`);
  }
  const isV2 = schema === MANIFEST_SCHEMA_V2;

  if (manifest.abstentions !== undefined) {
    if (!Array.isArray(manifest.abstentions)) {
      errors.push("Manifest 'abstentions' must be a list.");
    } else {
      const seenAbs = new Set<string>();
      for (const item of manifest.abstentions) {
        const id = isObj(item) ? item.target_id : undefined;
        if (!text(id) || seenAbs.has(id)) errors.push('Each abstention needs a unique nonempty target_id.');
        else seenAbs.add(id);
      }
    }
  }

  if (manifest.targets !== undefined && manifest.targets !== null) {
    if (!Array.isArray(manifest.targets)) {
      errors.push("Manifest 'targets' must be a list when provided.");
    } else {
      const seen = new Set<string>();
      for (const [idx, row] of manifest.targets.entries()) {
        if (!isObj(row)) {
          errors.push(`Target[${idx}] must be an object.`);
          continue;
        }
        const id = str(row.target_id);
        const prefix = `Target '${id}'`;
        if (!text(row.target_id)) errors.push(`Target[${idx}].target_id must be a non-empty string.`);
        else if (seen.has(row.target_id)) errors.push(`Duplicate target_id '${row.target_id}' in manifest.`);
        else seen.add(row.target_id);

        const hasAction = Object.hasOwn(row, 'action');
        const hasStatus = Object.hasOwn(row, 'status');
        if (isV2 || hasAction) {
          if (!text(row.action) || !TARGET_ACTIONS.has(row.action)) {
            errors.push(
              `${prefix}: invalid action '${str(row.action)}' (expected one of ${[...TARGET_ACTIONS].sort().join(', ')}).`,
            );
          } else if (row.action === 'limited' && !isNonEmptyLimitations(row.limitations)) {
            errors.push(`${prefix}: action='limited' requires non-empty 'limitations'.`);
          }
        } else if (hasStatus) {
          if (!text(row.status) || !TARGET_STATUSES.has(row.status)) {
            errors.push(`${prefix}: invalid status '${str(row.status)}'.`);
          }
        } else {
          errors.push(
            `${prefix}: must declare canonical 'action' (${[...TARGET_ACTIONS].sort().join('|')}) or legacy 'status'.`,
          );
        }

        if (row.limitations !== undefined && row.limitations !== null) {
          if (Array.isArray(row.limitations)) {
            if (!row.limitations.every(item => text(item))) {
              errors.push(`${prefix}: 'limitations' entries must be non-empty strings.`);
            }
          } else if (typeof row.limitations !== 'string') {
            errors.push(`${prefix}: 'limitations' must be a string or list of strings.`);
          }
        }

        if (
          row.derivation_mode !== undefined &&
          row.derivation_mode !== null &&
          (!text(row.derivation_mode) || !DERIVATION_MODES.has(row.derivation_mode))
        ) {
          errors.push(`${prefix}: invalid derivation_mode '${str(row.derivation_mode)}'.`);
        }

        if (row.entity_keys !== undefined && row.entity_keys !== null) {
          if (!Array.isArray(row.entity_keys)) {
            errors.push(`${prefix}: 'entity_keys' must be a list.`);
          } else {
            for (const [kIdx, ekey] of row.entity_keys.entries()) {
              if (!isValidEntityKey(ekey)) {
                errors.push(`Target '${id}'.entity_keys[${kIdx}]: invalid entity key '${str(ekey)}'.`);
              }
            }
          }
        }

        if (row.artifacts !== undefined) {
          if (!Array.isArray(row.artifacts)) {
            errors.push(`${prefix}: 'artifacts' must be a list.`);
          } else {
            for (const [i, art] of row.artifacts.entries()) {
              const pointer = `Target '${id}'.artifacts[${i}]`;
              if (!isObj(art)) {
                errors.push(`${pointer} must be an object.`);
                continue;
              }
              if (!nativeTypes.has(lower(art.kind))) errors.push(`${pointer}: unknown kind '${lower(art.kind)}'.`);
              if (typeof art.uuid !== 'string' || !UUID.test(art.uuid)) errors.push(`${pointer}: invalid UUID '${str(art.uuid)}'.`);
              if (typeof art.version !== 'string' || !VERSION.test(art.version)) errors.push(`${pointer}: invalid version '${str(art.version)}'.`);
            }
          }
        }

        if (row.evidence_anchors !== undefined) {
          if (!Array.isArray(row.evidence_anchors)) {
            errors.push(`${prefix}: 'evidence_anchors' must be a list.`);
          } else {
            for (const [i, anchor] of row.evidence_anchors.entries()) {
              const pointer = `Target '${id}'.evidence_anchors[${i}]`;
              if (!isObj(anchor)) {
                errors.push(`${pointer} must be an object.`);
                continue;
              }
              if (anchor.doc_id !== undefined && anchor.doc_id !== null && !text(anchor.doc_id)) {
                errors.push(`${pointer}: invalid doc_id.`);
              }
              if (
                anchor.page !== undefined &&
                anchor.page !== null &&
                (typeof anchor.page !== 'number' || !Number.isInteger(anchor.page) || anchor.page < 1)
              ) {
                errors.push(`${pointer}: page must be int >= 1.`);
              }
              if (anchor.pages !== undefined && anchor.pages !== null) {
                if (
                  !Array.isArray(anchor.pages) ||
                  anchor.pages.length === 0 ||
                  !anchor.pages.every(p => typeof p === 'number' && Number.isInteger(p) && p >= 1)
                ) {
                  errors.push(`${pointer}: pages must be a non-empty list of int >= 1.`);
                }
              }
              if (anchor.locator !== undefined && anchor.locator !== null && !text(anchor.locator)) {
                errors.push(`${pointer}: invalid locator.`);
              }
            }
          }
        }

        if (row.quantities !== undefined && row.quantities !== null) {
          if (!isObj(row.quantities)) {
            errors.push(`${prefix}: 'quantities' must be an object.`);
          } else {
            for (const [qname, qval] of Object.entries(row.quantities)) {
              if (!text(qname)) {
                errors.push(`Target '${id}'.quantities: field names must be non-empty strings.`);
                continue;
              }
              if (!isObj(qval) || strictNum(qval.value) === undefined || !text(qval.unit)) {
                errors.push(
                  `Target '${id}'.quantities['${qname}']: requires finite numeric 'value' and non-empty 'unit'.`,
                );
              }
            }
          }
        }
      }
    }
  }

  if (manifest.exchange_anchors !== undefined && manifest.exchange_anchors !== null) {
    if (!Array.isArray(manifest.exchange_anchors)) {
      errors.push("Manifest 'exchange_anchors' must be a list.");
    } else {
      for (const [eIdx, anchor] of manifest.exchange_anchors.entries()) {
        const pointer = `exchange_anchors[${eIdx}]`;
        if (!isObj(anchor)) {
          errors.push(`${pointer} must be an object.`);
          continue;
        }
        if (!isValidEntityKey(anchor.process_key) || !anchor.process_key.toLowerCase().startsWith('process/')) {
          errors.push(`${pointer}.process_key must be a valid process entity key, got '${str(anchor.process_key)}'.`);
        }
        const eid = anchor.exchange_id;
        if (!(text(eid) || (typeof eid === 'number' && Number.isInteger(eid) && eid >= 0))) {
          errors.push(`${pointer}.exchange_id must be a non-empty string or non-negative integer.`);
        }
        if (typeof anchor.source_uuid !== 'string' || !UUID.test(anchor.source_uuid)) {
          errors.push(`${pointer}.source_uuid is not a valid UUID: '${str(anchor.source_uuid)}'.`);
        }
        if (typeof anchor.source_version !== 'string' || !VERSION.test(anchor.source_version)) {
          errors.push(`${pointer}.source_version is not a valid version: '${str(anchor.source_version)}'.`);
        }
        if (!isSafeRelPath(anchor.source_relpath)) {
          errors.push(`${pointer}.source_relpath must be an in-workspace relative path: '${str(anchor.source_relpath)}'.`);
        }
        if (typeof anchor.source_sha256 !== 'string' || !SHA256_RE.test(anchor.source_sha256)) {
          errors.push(`${pointer}.source_sha256 must be a 64-char lowercase hex SHA-256.`);
        }
      }
    }
  }

  return errors;
}

export function closureReport(root: string, staging: string, flowOnly = false) {
  const resolvedStaging = workspacePath(root, staging, join(root, 'staging'));
  const parentDir = dirname(resolvedStaging);
  const { records, issues: rawIssues } = readCandidates(root, staging);
  const issues = rawIssues.filter(
    finding => !(finding.code === 'invalid-staged-dataset' && GOVERNANCE_ARTIFACTS.has(str(finding.path))),
  );
  const warnings: Finding[] = [];
  const db = openStore(root);
  let corpusDb: ReturnType<typeof openCorpus> | null = null;
  const getCorpus = () => {
    if (corpusDb) return corpusDb;
    if (!hasCorpusDb(root)) return null;
    corpusDb = openCorpus(root);
    return corpusDb;
  };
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
    const realRoot = realpathSync(root);
    const manifestPath = join(parentDir, 'submission_manifest.json');
    if (existsSync(manifestPath)) {
      let rawManifest: unknown;
      let parsedOk = false;
      try {
        rawManifest = JSON.parse(readFileSync(workspacePath(root, manifestPath), 'utf8'));
        parsedOk = true;
      } catch (error) {
        issues.push({
          code: 'invalid-submission-manifest',
          detail: error instanceof Error ? error.message : String(error),
        });
      }
      if (parsedOk) {
        for (const detail of validManifest(rawManifest)) {
          issues.push({ code: 'invalid-submission-manifest', detail });
        }
      }
      const manifest = isObj(rawManifest) ? rawManifest : {};
      const evidenceReg = loadEvidenceRegistry(realRoot);
      if (evidenceReg.error) {
        issues.push({
          code: 'evidence-registry-invalid',
          path: evidenceReg.path,
          detail: evidenceReg.error,
        });
      }
      const verifiedRegCache = new Map<string, FileShaVerification>();
      const verifyRegisteredDoc = (entry: RegistryEntry): FileShaVerification => {
        const cached = verifiedRegCache.get(entry.doc_id);
        if (cached) return cached;
        const result = verifyWorkspaceFileSha(realRoot, entry.file, entry.sha256);
        verifiedRegCache.set(entry.doc_id, result);
        return result;
      };

      boundary = lower(manifest.boundary_mode);
      for (const target of array(manifest.targets).filter(isObj)) {
        if (lower(target.boundary_mode)) boundary = lower(target.boundary_mode);
        for (const key of array(target.cutoff_flows)) cutoff.add(lower(key));
        for (const key of array(target.internal_bridge_flows)) internal.add(lower(key));
        const missingDeclared = new Set<string>();
        const checkDeclaredKey = (key: string) => {
          if (!has(key) && !missingDeclared.has(key)) {
            missingDeclared.add(key);
            issues.push({ code: 'manifest-artifact-missing', target_id: target.target_id ?? null, key });
          }
        };
        for (const art of array(target.artifacts).filter(isObj)) {
          if (art.kind && art.uuid && art.version) {
            checkDeclaredKey(keyOf(str(art.kind), str(art.uuid), str(art.version)));
          }
        }
        for (const ekey of array(target.entity_keys)) {
          if (isValidEntityKey(ekey)) {
            checkDeclaredKey(ekey.toLowerCase());
          }
        }
        for (const anchor of array(target.evidence_anchors).filter(isObj)) {
          if (anchor.source_relpath !== undefined || anchor.source_sha256 !== undefined) {
            const check = verifyWorkspaceFileSha(realRoot, anchor.source_relpath, anchor.source_sha256);
            if (!check.ok) {
              issues.push({
                code: 'evidence-anchor-sha-mismatch',
                target_id: target.target_id ?? null,
                source_relpath: typeof anchor.source_relpath === 'string' ? anchor.source_relpath : null,
                ...(check.expected_sha256 ? { expected_sha256: check.expected_sha256 } : {}),
                ...(check.actual_sha256 ? { actual_sha256: check.actual_sha256 } : {}),
                detail: check.detail,
              });
            }
          }
          const docId = typeof anchor.doc_id === 'string' ? anchor.doc_id.trim() : '';
          if (!docId) continue;
          const requestedPages: number[] = [];
          if (typeof anchor.page === 'number' && Number.isInteger(anchor.page) && anchor.page >= 1) {
            requestedPages.push(anchor.page);
          }
          if (Array.isArray(anchor.pages)) {
            for (const p of anchor.pages) {
              if (typeof p === 'number' && Number.isInteger(p) && p >= 1) requestedPages.push(p);
            }
          }
          const hasPageRef = requestedPages.length > 0;
          const regEntry = evidenceReg.entries.get(docId);
          if (regEntry) {
            const check = verifyRegisteredDoc(regEntry);
            if (!check.ok) {
              issues.push({
                code: 'evidence-anchor-sha-mismatch',
                target_id: target.target_id ?? null,
                doc_id: docId,
                source_relpath: regEntry.file || null,
                ...(check.expected_sha256 ? { expected_sha256: check.expected_sha256 } : {}),
                ...(check.actual_sha256 ? { actual_sha256: check.actual_sha256 } : {}),
                detail: check.detail,
              });
            } else if (hasPageRef && regEntry.citation !== 'page') {
              issues.push({
                code: 'manifest-anchor-citation-mismatch',
                target_id: target.target_id ?? null,
                doc_id: docId,
                citation: regEntry.citation,
                detail: `Registered evidence '${docId}' has citation='${regEntry.citation}', which does not support page references.`,
              });
            }
            continue;
          }
          const cdb = getCorpus();
          if (cdb) {
            if (hasPageRef) {
              for (const pageNum of requestedPages) {
                if (!cdb.prepare('SELECT 1 FROM pages WHERE doc_id=? AND page=?').get(docId, pageNum)) {
                  issues.push({
                    code: 'manifest-anchor-not-found-in-corpus',
                    target_id: target.target_id ?? null,
                    doc_id: docId,
                    page: pageNum,
                  });
                }
              }
            } else if (!cdb.prepare('SELECT 1 FROM pages WHERE doc_id=? LIMIT 1').get(docId)) {
              issues.push({
                code: 'manifest-anchor-not-found-in-corpus',
                target_id: target.target_id ?? null,
                doc_id: docId,
                page: null,
              });
            }
          } else {
            if (hasPageRef) {
              for (const pageNum of requestedPages) {
                issues.push({
                  code: 'manifest-anchor-not-found-in-corpus',
                  target_id: target.target_id ?? null,
                  doc_id: docId,
                  page: pageNum,
                  detail: `Document '${docId}' is not registered in evidence/registry.json and no corpus database is present.`,
                });
              }
            } else {
              issues.push({
                code: 'manifest-anchor-not-found-in-corpus',
                target_id: target.target_id ?? null,
                doc_id: docId,
                page: null,
                detail: `Document '${docId}' is not registered in evidence/registry.json and no corpus database is present.`,
              });
            }
          }
        }
      }
      for (const anchor of array(manifest.exchange_anchors).filter(isObj)) {
        if (
          isSafeRelPath(anchor.source_relpath) &&
          typeof anchor.source_sha256 === 'string' &&
          SHA256_RE.test(anchor.source_sha256)
        ) {
          const check = verifyWorkspaceFileSha(realRoot, anchor.source_relpath, anchor.source_sha256);
          if (!check.ok) {
            issues.push({
              code: 'evidence-anchor-sha-mismatch',
              path: manifestPath,
              source_relpath: anchor.source_relpath,
              ...(check.expected_sha256 ? { expected_sha256: check.expected_sha256 } : {}),
              ...(check.actual_sha256 ? { actual_sha256: check.actual_sha256 } : {}),
              detail: check.detail,
            });
          }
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
    const searchDirs = [...new Set([resolvedStaging, parentDir, root])];
    const dispositions = checkTargetDispositions(searchDirs, records, issues);
    const allocation = checkAllocationLedger(searchDirs, records, issues);
    const evidence_anchors = checkEvidenceAnchors(root, searchDirs, issues);
    const added_or_updated_keys = [...records.keys()].sort();
    return { schema: 'lci-bench.state-closure-report.v1', ok: !issues.length, staged_count: records.size, issues, warnings,
      ...(dispositions ? { dispositions } : {}),
      ...(allocation ? { allocation } : {}),
      ...(evidence_anchors ? { evidence_anchors } : {}),
      projection: { schema: 'lci-bench.changeset-projection.v1', added_or_updated_keys,
        net_new_keys: added_or_updated_keys.filter(key => !baseKeys.has(key)), process_projections: [...summaries.keys()].sort().map(key => summaries.get(key)) } };
  } finally {
    corpusDb?.close();
    db.close();
  }
}

export function closureCommand(root: string, args: string[]): number {
  const { values, positionals: [staging = join(root, 'staging'), ...extra] } = options(args, [], ['flow-only', 'json']);
  if (extra.length) throw new Error('Closure takes one staging directory');
  const report = closureReport(root, staging, values['flow-only'] === true);
  jsonOut(report);
  return report.ok ? 0 : 1;
}
