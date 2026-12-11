import { lstatSync, readFileSync, readdirSync } from 'node:fs';
import { basename, extname, join, relative } from 'node:path';
import { array, at, isObj, lower, obj, str, UUID, VERSION, workspacePath } from './types.ts';
import type { Candidate, Finding, Obj } from './types.ts';

export const KINDS: Record<string, readonly [string, string]> = {
  flowDataSet: ['flow', 'flowInformation'], flowPropertyDataSet: ['flowproperty', 'flowPropertiesInformation'],
  unitGroupDataSet: ['unitgroup', 'unitGroupInformation'], processDataSet: ['process', 'processInformation'],
  sourceDataSet: ['source', 'sourceInformation'], contactDataSet: ['contact', 'contactInformation'],
  LCIAMethodDataSet: ['lciamethod', 'LCIAMethodInformation'], lifeCycleModelDataSet: ['lifecyclemodel', 'lifeCycleModelInformation'],
};
export const REFERENCE_TYPES: Record<string, string> = {
  'flow data set': 'flow', 'flow property data set': 'flowproperty', 'unit group data set': 'unitgroup',
  'source data set': 'source', 'contact data set': 'contact', 'process data set': 'process',
  'lcia method data set': 'lciamethod', 'life cycle model data set': 'lifecyclemodel',
};
export const keyOf = (kind: string, id: string, version: string): string => `${lower(kind)}/${lower(id)}@${version}`;
export const langTexts = (value: unknown): Record<string, string> => {
  const texts: Record<string, string> = {};
  for (const entry of array(value)) {
    const lang = lower(at(entry, '@xml:lang')) || 'und';
    const content = (typeof entry === 'string' ? entry : str(at(entry, '#text'))).trim();
    if (content && !Object.hasOwn(texts, lang)) texts[lang] = content;
  }
  return texts;
};

export function* nestedReferences(value: unknown, pointer = ''): Generator<[string, Obj]> {
  if (isObj(value)) {
    if (Object.hasOwn(value, '@refObjectId')) yield [pointer, value];
    for (const [key, child] of Object.entries(value)) {
      yield* nestedReferences(child, `${pointer}/${key.replaceAll('~', '~0').replaceAll('/', '~1')}`);
    }
  } else if (Array.isArray(value)) {
    for (const [index, child] of value.entries()) yield* nestedReferences(child, `${pointer}/${index}`);
  }
}

export function referenceKey(ref: Obj): string | undefined {
  const kind = REFERENCE_TYPES[lower(ref['@type'])];
  const id = str(ref['@refObjectId']);
  const version = str(ref['@version']);
  if (kind && UUID.test(id) && VERSION.test(version)) return keyOf(kind, id, version);
}

export function summarize(raw: unknown, path: string): Candidate {
  const row = obj(raw);
  const envelope = isObj(row.data) && Object.keys(row.data).length ? row.data : row;
  const payload = obj(['json_ordered', 'jsonOrdered', 'json', 'payload', ...Object.values(KINDS).map(v => v[0])]
    .map(field => envelope[field]).find(isObj) ?? envelope);
  const entry = Object.entries(KINDS).find(([name]) => isObj(payload[name]));
  if (!entry) throw new Error('Payload is not a valid native TIDAS dataset with UUID and version');
  const [root, [kind, information]] = entry;
  const info = obj(at(payload, root, information));
  const dsi = obj(info.dataSetInformation);
  const pub = obj(at(payload, root, 'administrativeInformation', 'publicationAndOwnership'));
  const uuid = lower(dsi['common:UUID'] ?? dsi.UUID);
  const version = str(pub['common:dataSetVersion'] ?? pub.dataSetVersion);
  if (!UUID.test(uuid) || !VERSION.test(version) || [row, envelope].some(wrapper =>
    lower(wrapper.id ?? uuid) !== uuid || (wrapper.version ?? version) !== version)) {
    throw new Error('Payload is not a valid native TIDAS dataset with UUID and version');
  }
  const name = dsi.name;
  const segments = isObj(name) ? ['baseName', 'treatmentStandardsRoutes', 'mixAndLocationTypes', 'functionalUnitFlowProperties', 'flowProperties'].map(field => name[field])
    : [dsi['common:shortName'], dsi['common:name']];
  const langs = segments.map(langTexts);
  const qrefIds = new Set(array(at(info, 'quantitativeReference', 'referenceToReferenceFlow')).map(str));
  const qref_flow_keys: string[] = [];
  if (kind === 'process') {
    for (const exchange of array(at(payload, root, 'exchanges', 'exchange')).filter(isObj)) {
      if (!qrefIds.has(str(exchange['@dataSetInternalID']))) continue;
      const ref = obj(exchange.referenceToFlowDataSet);
      const flow = referenceKey({ ...ref, '@type': 'flow data set' });
      if (flow) qref_flow_keys.push(flow);
    }
  }
  const outgoing_refs = [...nestedReferences(payload)].flatMap(([pointer, ref]) => {
    const target_key = referenceKey(ref);
    return target_key ? [{ pointer, target_key }] : [];
  });
  return { key: keyOf(kind, uuid, version), kind, uuid, version, path, payload, outgoing_refs, qref_flow_keys,
    name_en: langs.map(lang => lang.en || (!lang.zh && lang.und) || '').filter(Boolean).join(' | '),
    name_zh: langs.map(lang => lang.zh).filter(Boolean).join(' | '),
    location: ['process', 'lifecyclemodel'].includes(kind) ? str(at(info, 'geography', 'locationOfOperationSupplyOrProduction', '@location')).trim() : '' };
}

export function readCandidates(root: string, path: string): { records: Map<string, Candidate>; issues: Finding[] } {
  const staging = workspacePath(root, path, join(root, 'staging'));
  if (!lstatSync(staging).isDirectory()) throw new Error('A staging directory is required');
  const records = new Map<string, Candidate>();
  const issues: Finding[] = [];
  const paths = readdirSync(staging, { recursive: true, withFileTypes: true })
    .filter(entry => entry.name.endsWith('.json') && !entry.isDirectory()).map(entry => join(entry.parentPath, entry.name)).sort();
  for (const file of paths) {
    const path = relative(staging, file);
    try {
      if (!lstatSync(file).isFile()) throw new Error('Candidate must be a regular file inside staging');
      const record = summarize(JSON.parse(readFileSync(file, 'utf8')), path);
      if (records.has(record.key)) issues.push({ code: 'duplicate-staged-identity', key: record.key, path });
      else records.set(record.key, record);
    } catch (error) {
      issues.push({ code: 'invalid-staged-dataset', path, detail: error instanceof Error ? error.message : String(error) });
    }
  }
  return { records, issues };
}

export function referenceStatus(ref: Obj, has: (key: string) => boolean): Obj {
  const id = ref['@refObjectId'];
  const version = ref['@version'];
  if (typeof id !== 'string' || !UUID.test(id)) return { status: 'invalid_identifier', declared_id: id ?? null };
  const key = referenceKey(ref);
  if (!key) return { status: 'incomplete_reference', declared_id: id, declared_version: version ?? null };
  const kind = key.split('/')[0];
  const uri = ref['@uri'];
  if (typeof uri === 'string') {
    let parsed: URL;
    try { parsed = new URL(uri, 'https://workspace.invalid'); }
    catch { return { status: 'invalid_reference_uri', declared_id: id }; }
    const stem = basename(parsed.pathname, extname(parsed.pathname));
    if (UUID.test(stem) && lower(stem) !== lower(id)) return { status: 'reference_uri_conflict', declared_id: id, uri_id: stem };
    const locatorTypes: Record<string, string> = { process: 'process', flow: 'flow', source: 'source', contact: 'contact', lifeCycleModel: 'lifecyclemodel',
      productFlow: 'flow', elementaryFlow: 'flow', wasteFlow: 'flow', flowProperty: 'flowproperty', unitGroup: 'unitgroup' };
    let uriKind: string | undefined;
    let uriId: string | null = null;
    let uriVersion: string | null = null;
    if (parsed.protocol === 'https:' && !parsed.hash) {
      if (parsed.host === 'lcdn.tiangong.earth' && /^\/datasetdetail\/[^/]+\.xhtml$/.test(parsed.pathname)) {
        uriKind = locatorTypes[stem];
        if (parsed.searchParams.getAll('uuid').length === 1 && parsed.searchParams.getAll('version').length === 1) {
          uriId = parsed.searchParams.get('uuid');
          uriVersion = parsed.searchParams.get('version');
        }
      } else if (parsed.host === 'data.tiangong.earth' && !parsed.search && /^\/[^/]+\/[^/]+\.xml$/.test(parsed.pathname)) {
        uriKind = parsed.pathname.split('/')[1].replace(/s$/, '');
        [uriId, uriVersion = null] = stem.split('_');
      }
    }
    if (uriKind && uriId && UUID.test(uriId) && (uriVersion === null || VERSION.test(uriVersion)) &&
        (uriKind !== kind || lower(uriId) !== lower(id) || (uriVersion !== null && uriVersion !== version))) {
      return { status: 'reference_uri_conflict', uri, uri_kind: uriKind, uri_id: uriId, uri_version: uriVersion,
        body_kind: kind, body_id: id, body_version: version };
    }
    const uriVersionMatch = stem.match(/\d{2}\.\d{2}\.\d{3}/)?.[0];
    if (uriVersionMatch && uriVersionMatch !== version) return { status: 'reference_uri_conflict', declared_version: version, uri_version: uriVersionMatch };
  }
  const handle = key.replace('@', '/');
  return has(key) ? { status: 'bound_local_body', handle } : { status: 'unresolved', requested: handle };
}

export function resolveUnitChain(ref: Obj, get: (key: string) => Obj | undefined) {
  const kindMap = [
    ['flow', 'flowDataSet'], ['flowproperty', 'flowPropertyDataSet'], ['unitgroup', 'unitGroupDataSet'],
  ] as const;
  let flow_type = '';
  let flow_handle: string | null = null;
  let name = '';
  const factors = new Set<string>();
  const result = (chain_status: string) => ({ flow_type, flow_handle, name, factors, chain_status });
  let pointer = ref;
  const unique = (rows: unknown, id: unknown) => {
    if (typeof id !== 'number' && typeof id !== 'string') return {};
    const matches = array(rows).filter(row => str(at(row, '@dataSetInternalID')) === str(id));
    return matches.length === 1 ? obj(matches[0]) : {};
  };
  for (const [kind, field] of kindMap) {
    const key = referenceKey(pointer);
    const body = key?.startsWith(`${kind}/`) && referenceStatus(pointer, k => get(k) != null).status === 'bound_local_body' ? get(key)?.[field] : undefined;
    if (kind === 'flow') {
      if (body === undefined) return result('unresolved_flow');
      flow_handle = key!.replace('@', '/');
      flow_type = str(at(body, 'modellingAndValidation', 'LCIMethod', 'typeOfDataSet'));
      const member = unique(at(body, 'flowProperties', 'flowProperty'), at(body, 'flowInformation', 'quantitativeReference', 'referenceToReferenceFlowProperty'));
      if (!Object.keys(member).length) return result('missing_or_ambiguous_reference_property');
      pointer = obj(member.referenceToFlowPropertyDataSet);
    } else if (kind === 'flowproperty') {
      if (body === undefined) return result('unresolved_property');
      pointer = obj(at(body, 'flowPropertiesInformation', 'quantitativeReference', 'referenceToReferenceUnitGroup'));
    } else {
      if (body === undefined) return result('unresolved_unit_group');
      const units = array(at(body, 'units', 'unit')).filter(isObj);
      const member = unique(units, at(body, 'unitGroupInformation', 'quantitativeReference', 'referenceToReferenceUnit'));
      name = str(member.name);
      if (!name.trim()) return result('missing_or_ambiguous_reference_unit');
      const duplicates = new Set<string>();
      const amounts = new Map<string, number>();
      for (const unit of units) {
        if (typeof unit.name !== 'string' || duplicates.has(unit.name)) continue;
        if (amounts.has(unit.name)) { amounts.delete(unit.name); duplicates.add(unit.name); continue; }
        const amount = Number(unit.meanValue);
        if (Number.isFinite(amount) && amount > 0) amounts.set(unit.name, amount);
      }
      if (amounts.get(name) === 1) for (const unit of amounts.keys()) factors.add(unit);
    }
  }
  return result('resolved');
}
