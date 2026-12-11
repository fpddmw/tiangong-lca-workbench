import { createHash } from 'node:crypto';
import { existsSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { gunzipSync } from 'node:zlib';
import { array, at, isObj, lower, obj, str } from './types.ts';
import type { Candidate, Finding } from './types.ts';

function ruleFile(root: string, name: string): string {
  const mounted = join(root, '.control', name);
  return existsSync(mounted) ? mounted : join(root, 'domain/guardrails', name);
}

function csvRow(line: string): string[] {
  return Array.from(line.matchAll(/(?:^|,)(?:"((?:[^"\r\n]|"")*)"|([^,\r\n]*))/g),
    ([, quoted, plain]) => quoted === undefined ? plain : quoted.replaceAll('""', '"'));
}

export function loadGuardrails(root: string) {
  const rules = obj(JSON.parse(readFileSync(ruleFile(root, 'flow-guardrails.json'), 'utf8')));
  if (rules.schema !== 'tiangong-lca-workbench.flow-guardrails.v1') throw new Error('Invalid flow guardrails schema');
  const policy = JSON.parse(readFileSync(ruleFile(root, 'policy.json'), 'utf8'));
  const rule = array(at(policy, 'reference_data_protection', 'active_packages')).find(row => at(row, 'id') === 'EF-3.1-2-2026');
  const filename = process.env.LCI_BENCH_EF31_INDEX || join(root, 'domain/guardrails/ef31-effective-protected-uuid-families.csv.gz');
  const body = gunzipSync(readFileSync(filename));
  if (createHash('sha256').update(body).digest('hex') !== at(rule, 'exclusion_families_sha256')) throw new Error('EF 3.1 index digest mismatch');
  const [header, ...lines] = body.toString('utf8').replace(/^\uFEFF/, '').trimEnd().split(/\r?\n/);
  const columns = csvRow(header);
  const kinds = columns.indexOf('dataset_type'), uuids = columns.indexOf('uuid');
  if (kinds === -1 || uuids === -1) throw new Error('EF 3.1 index is missing its identity columns');
  const protectedFamilies = new Set(lines.map(line => {
    const row = csvRow(line);
    return `${lower(row[kinds]).replace(/s$/, '')}/${lower(row[uuids])}`;
  }));
  const prefixes = array(rules.banned_generic_waste_prefixes).map(lower).filter(Boolean);
  if (!prefixes.length) prefixes.push('31fba8ef-', '4e05fec1-');
  const bannedUuids = array(rules.banned_generic_waste_uuids).map(lower).filter(Boolean);
  if (!bannedUuids.length) bannedUuids.push('31fba8ef-0000-0000-0000-000000000000', '4e05fec1-0000-0000-0000-000000000000');
  const held = array(rules.forbidden_held_m3_flows).filter(isObj);
  const excluded = array(rules.excluded_flows);
  const poisoned = array(rules.poisoned_providers).filter(isObj);
  function flowRules(entries: unknown[], excludedFlows: boolean) {
    const keys = new Set<string>(), uuids = new Set<string>();
    for (const entry of entries) {
      const key = lower(isObj(entry) ? entry.flow_key || (excludedFlows ? entry.final_flow_key : undefined) : entry);
      const uuid = lower(at(entry, 'uuid')) || key.match(/[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}/i)?.[0];
      if (key && (isObj(entry) || key.includes('@'))) keys.add(key);
      if (uuid) uuids.add(uuid);
    }
    return { keys, uuids };
  }
  return { protectedFamilies, prefixes, bannedUuids, held: flowRules(held, false), excluded: flowRules(excluded, true),
    poisonedFlows: new Set(poisoned.map(row => lower(row.from_key))), poisonedEntities: new Set(poisoned.map(row => lower(row.entity_key))) };
}

export type Guardrails = ReturnType<typeof loadGuardrails>;

export function flowRedline(uuid: string, version: string, rules: Guardrails): string | undefined {
  const id = lower(uuid), family = `${id}@${version}`;
  if (rules.bannedUuids.includes(id) || rules.prefixes.some(prefix => id.startsWith(prefix))) return 'banned-generic-waste-sink';
  if (rules.held.keys.has(family) || rules.held.uuids.has(id)) return 'forbidden-held-m3-flow';
  if (rules.excluded.keys.has(family) || rules.excluded.uuids.has(id)) return 'excluded-non-physical-flow';
  if (rules.poisonedFlows.has(family)) return 'poisoned-flow-key';
}

export function candidateRedlines(record: Candidate, rules: Guardrails): Finding[] {
  const { kind, uuid, version, path, key } = record;
  const codes: string[] = [];
  if (rules.protectedFamilies.has(`${kind}/${uuid}`)) codes.push('ef31-protected-mutation');
  if (kind === 'flow') {
    const code = flowRedline(uuid, version, rules);
    if (code) codes.push(code);
  }
  if (kind === 'process' && rules.poisonedEntities.has(`${uuid}@${version}`)) codes.push('poisoned-entity-key');
  return codes.map(code => ({ code, path, key }));
}
