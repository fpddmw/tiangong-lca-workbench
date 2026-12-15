import { createHash, randomBytes } from 'node:crypto';
import {
  closeSync,
  existsSync,
  fsyncSync,
  mkdirSync,
  openSync,
  readFileSync,
  realpathSync,
  renameSync,
  rmSync,
  writeSync,
} from 'node:fs';
import { basename, dirname, isAbsolute, join, relative, resolve, sep } from 'node:path';
import { parseArgs } from 'node:util';

export type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
export type Obj = { [key: string]: unknown };

export type DatasetKind =
  | 'process'
  | 'flow'
  | 'source'
  | 'lifecyclemodel'
  | 'contact'
  | 'unitgroup'
  | 'flowproperty'
  | 'lciamethod';

export type TidasKindMeta = {
  readonly kind: DatasetKind;
  readonly category: string;
  readonly infoKey: string;
  readonly schemaFile: string;
};

export const TIDAS_KINDS: Record<string, TidasKindMeta> = {
  processDataSet: {
    kind: 'process',
    category: 'processes',
    infoKey: 'processInformation',
    schemaFile: 'tidas_processes.json',
  },
  flowDataSet: {
    kind: 'flow',
    category: 'flows',
    infoKey: 'flowInformation',
    schemaFile: 'tidas_flows.json',
  },
  sourceDataSet: {
    kind: 'source',
    category: 'sources',
    infoKey: 'sourceInformation',
    schemaFile: 'tidas_sources.json',
  },
  lifeCycleModelDataSet: {
    kind: 'lifecyclemodel',
    category: 'lifecyclemodels',
    infoKey: 'lifeCycleModelInformation',
    schemaFile: 'tidas_lifecyclemodels.json',
  },
  contactDataSet: {
    kind: 'contact',
    category: 'contacts',
    infoKey: 'contactInformation',
    schemaFile: 'tidas_contacts.json',
  },
  unitGroupDataSet: {
    kind: 'unitgroup',
    category: 'unitgroups',
    infoKey: 'unitGroupInformation',
    schemaFile: 'tidas_unitgroups.json',
  },
  flowPropertyDataSet: {
    kind: 'flowproperty',
    category: 'flowproperties',
    infoKey: 'flowPropertiesInformation',
    schemaFile: 'tidas_flowproperties.json',
  },
  LCIAMethodDataSet: {
    kind: 'lciamethod',
    category: 'lciamethods',
    infoKey: 'LCIAMethodInformation',
    schemaFile: 'tidas_lciamethods.json',
  },
};

export const KIND_TO_CATEGORY: Record<DatasetKind, string> = {
  process: 'processes',
  flow: 'flows',
  lifecyclemodel: 'lifecyclemodels',
  source: 'sources',
  contact: 'contacts',
  flowproperty: 'flowproperties',
  unitgroup: 'unitgroups',
  lciamethod: 'lciamethods',
};

export const KIND_TO_SCHEMA_FILE: Record<DatasetKind, string> = {
  process: 'tidas_processes.json',
  flow: 'tidas_flows.json',
  lifecyclemodel: 'tidas_lifecyclemodels.json',
  source: 'tidas_sources.json',
  contact: 'tidas_contacts.json',
  flowproperty: 'tidas_flowproperties.json',
  unitgroup: 'tidas_unitgroups.json',
  lciamethod: 'tidas_lciamethods.json',
};

export const TIDAS_CATEGORIES: readonly string[] = [
  'processes',
  'flows',
  'lifecyclemodels',
  'sources',
  'contacts',
  'flowproperties',
  'unitgroups',
  'lciamethods',
];

export const DEFAULT_READONLY_CATEGORIES: ReadonlySet<string> = new Set([
  'flowproperties',
  'unitgroups',
  'lciamethods',
]);

export const REFERENCE_TYPES: Record<string, DatasetKind> = {
  'flow data set': 'flow',
  'flow property data set': 'flowproperty',
  'unit group data set': 'unitgroup',
  'source data set': 'source',
  'contact data set': 'contact',
  'process data set': 'process',
  'lcia method data set': 'lciamethod',
  'life cycle model data set': 'lifecyclemodel',
};

export const PLATFORM_STRIP_KEYS: ReadonlySet<string> = new Set([
  'owner',
  'ownerId',
  'owner_id',
  'userId',
  'user_id',
  'stateCode',
  'state_code',
  'rule_verification',
  'ruleVerification',
  'created_by',
  'createdBy',
  'updated_by',
  'updatedBy',
  'modified_at',
  'json_md5',
  'json_ordered_md5',
  'bodies_equal',
  'worker_payload',
]);

export const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
export const VERSION_RE = /^\d{2}\.\d{2}\.\d{3}$/;
export const SHA256_RE = /^[0-9a-f]{64}$/;
export const ENTITY_KEY_RE =
  /^(process|flow|source|contact|lifecyclemodel|unitgroup|flowproperty|lciamethod)\/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})@(\d{2}\.\d{2}\.\d{3})$/i;

export type ValidationSeverity = 'error' | 'warning';

export type ValidationIssue = {
  code: string;
  severity: ValidationSeverity;
  entity_key: string | null;
  path: string;
  message: string;
  pointer?: string;
  detail?: unknown;
};

export type OutgoingRef = {
  target_key: string;
  pointer: string;
};

export type DatasetSummary = {
  key: string;
  kind: DatasetKind;
  rootKey: string;
  uuid: string;
  version: string;
  name_en: string;
  name_zh: string;
  location: string;
  qref_flow_keys: string[];
  comment: string;
  outgoing_refs: OutgoingRef[];
  payload: Obj;
  path: string;
};

export const isObj = (value: unknown): value is Obj =>
  value !== null && typeof value === 'object' && !Array.isArray(value);

export const asObj = (value: unknown): Obj => (isObj(value) ? value : {});

export const asArray = (value: unknown): unknown[] =>
  value == null ? [] : Array.isArray(value) ? value : [value];

export const str = (value: unknown): string => (value == null ? '' : String(value));

export const lower = (value: unknown): string => str(value).trim().toLowerCase();

export const at = (value: unknown, ...fields: string[]): unknown =>
  fields.reduce((parent, name) => asObj(parent)[name], value);

export function isDatasetKind(value: string): value is DatasetKind {
  return Object.hasOwn(KIND_TO_CATEGORY, value);
}

export function entityKey(kind: string, uuid: string, version: string): string {
  return `${lower(kind)}/${lower(uuid)}@${version.trim()}`;
}

export function parseEntityKey(key: string): { kind: DatasetKind; uuid: string; version: string } | null {
  const match = key.match(ENTITY_KEY_RE);
  if (!match) return null;
  return {
    kind: match[1].toLowerCase() as DatasetKind,
    uuid: match[2].toLowerCase(),
    version: match[3],
  };
}

export function escapePointerToken(token: string): string {
  return token.replaceAll('~', '~0').replaceAll('/', '~1');
}

export function unescapePointerToken(token: string): string {
  return token.replaceAll('~1', '/').replaceAll('~0', '~');
}

export function toPosixRelPath(root: string, targetPath: string): string {
  return relative(root, targetPath).split(sep).join('/');
}

export function isInside(root: string, candidate: string): boolean {
  const delta = relative(root, candidate);
  return !isAbsolute(delta) && delta !== '..' && !delta.startsWith(`..${sep}`);
}

export function resolveExistingPrefix(targetPath: string): string {
  const absolute = resolve(targetPath);
  if (existsSync(absolute)) return realpathSync(absolute);
  const parent = dirname(absolute);
  if (parent === absolute) return absolute;
  return resolve(resolveExistingPrefix(parent), relative(parent, absolute));
}

export function workspacePath(root: string, targetPath: string, scope = root): string {
  const resolvedRoot = realpathSync(root);
  const resolvedScope = resolveExistingPrefix(scope);
  const resolvedTarget = resolveExistingPrefix(isAbsolute(targetPath) ? targetPath : join(resolvedRoot, targetPath));
  if (!isInside(resolvedRoot, resolvedTarget) || !isInside(resolvedScope, resolvedTarget)) {
    throw new Error(`Path "${targetPath}" is outside the authorized workspace scope`);
  }
  return resolvedTarget;
}

export function resolveWorkspaceRoot(): string {
  const raw = process.env.LCI_BENCH_WORKSPACE?.trim() || process.cwd();
  return realpathSync(raw);
}

function sortJsonKeys(value: unknown): unknown {
  if (typeof value === 'number' && !Number.isFinite(value)) {
    throw new Error('Non-finite numbers (NaN/Infinity) are not permitted in canonical JSON');
  }
  if (Array.isArray(value)) {
    return value.map(sortJsonKeys);
  }
  if (isObj(value)) {
    const out: Obj = {};
    for (const key of Object.keys(value).sort()) {
      const child = value[key];
      if (child !== undefined) {
        out[key] = sortJsonKeys(child);
      }
    }
    return out;
  }
  return value;
}

export function canonicalJsonBytes(value: unknown): Buffer {
  const serialized = `${JSON.stringify(sortJsonKeys(value), null, 2)}\n`;
  return Buffer.from(serialized, 'utf8');
}

export function sha256Bytes(data: Buffer | Uint8Array): string {
  return createHash('sha256').update(data).digest('hex');
}

export function sha256File(filePath: string): string {
  return sha256Bytes(readFileSync(filePath));
}

export function atomicWriteBytes(filePath: string, data: Buffer): string {
  mkdirSync(dirname(filePath), { recursive: true });
  const suffix = randomBytes(4).toString('hex');
  const tmpPath = join(dirname(filePath), `.${basename(filePath)}.${process.pid}.${suffix}.tmp`);
  let fd: number | null = null;
  try {
    fd = openSync(tmpPath, 'wx', 0o644);
    writeSync(fd, data, 0, data.length);
    fsyncSync(fd);
    closeSync(fd);
    fd = null;
    renameSync(tmpPath, filePath);
  } finally {
    if (fd !== null) {
      try {
        closeSync(fd);
      } catch {
        // ignore close error during unwind
      }
    }
    if (existsSync(tmpPath)) {
      try {
        rmSync(tmpPath, { force: true });
      } catch {
        // ignore cleanup error
      }
    }
  }
  return sha256Bytes(data);
}

export function atomicWriteJson(filePath: string, value: unknown): string {
  return atomicWriteBytes(filePath, canonicalJsonBytes(value));
}

export function stripPlatformFields(value: unknown): unknown {
  if (Array.isArray(value)) {
    return value.map(stripPlatformFields);
  }
  if (isObj(value)) {
    const out: Obj = {};
    for (const [key, child] of Object.entries(value)) {
      if (PLATFORM_STRIP_KEYS.has(key)) continue;
      out[key] = stripPlatformFields(child);
    }
    return out;
  }
  return value;
}

export function extractLangTexts(value: unknown): Record<string, string> {
  const texts: Record<string, string> = {};
  for (const item of asArray(value)) {
    if (isObj(item)) {
      const lang = lower(item['@xml:lang']) || 'und';
      const txt = str(item['#text']).trim();
      if (txt && !Object.hasOwn(texts, lang)) {
        texts[lang] = txt;
      }
    } else if (typeof item === 'string' && item.trim() && !Object.hasOwn(texts, 'und')) {
      texts.und = item.trim();
    }
  }
  return texts;
}

export function* nestedReferences(value: unknown, pointer = ''): Generator<[string, Obj]> {
  if (isObj(value)) {
    if (Object.hasOwn(value, '@refObjectId')) {
      yield [pointer, value];
    }
    for (const [key, child] of Object.entries(value)) {
      yield* nestedReferences(child, `${pointer}/${escapePointerToken(key)}`);
    }
  } else if (Array.isArray(value)) {
    for (let i = 0; i < value.length; i++) {
      yield* nestedReferences(value[i], `${pointer}/${i}`);
    }
  }
}

export function referenceKeyOf(ref: Obj): string | null {
  const kind = REFERENCE_TYPES[lower(ref['@type'])];
  const id = str(ref['@refObjectId']).trim();
  const version = str(ref['@version']).trim();
  if (kind && UUID_RE.test(id) && VERSION_RE.test(version)) {
    return entityKey(kind, id, version);
  }
  return null;
}

export function unwrapDatasetPayload(raw: unknown): {
  rootKey: string;
  meta: TidasKindMeta;
  payload: Obj;
  wrappers: Obj[];
} | null {
  if (!isObj(raw)) return null;
  const envelope = isObj(raw.data) && Object.keys(raw.data).length > 0 ? raw.data : raw;
  const candidateFields = [
    'json_ordered',
    'jsonOrdered',
    'json',
    'payload',
    ...Object.values(TIDAS_KINDS).map((m) => m.kind),
  ];
  let inner: Obj = envelope;
  for (const field of candidateFields) {
    if (isObj(envelope[field])) {
      inner = envelope[field] as Obj;
      break;
    }
  }
  for (const [rootKey, meta] of Object.entries(TIDAS_KINDS)) {
    if (isObj(inner[rootKey])) {
      // Normalize top-level to canonical single-root TIDAS dataset object
      const payload: Obj = { [rootKey]: inner[rootKey] };
      if (Object.hasOwn(inner, 'common:other')) {
        payload['common:other'] = inner['common:other'];
      }
      return { rootKey, meta, payload, wrappers: [raw, envelope] };
    }
  }
  return null;
}

export function extractDatasetSummary(raw: unknown, relPath = ''): DatasetSummary {
  const unwrapped = unwrapDatasetPayload(raw);
  if (!unwrapped) {
    throw new Error('Payload is not a valid native TIDAS dataset (missing canonical *DataSet root object)');
  }
  const { rootKey, meta, payload, wrappers } = unwrapped;
  const body = asObj(payload[rootKey]);
  const info = asObj(body[meta.infoKey]);
  const dsi = asObj(info.dataSetInformation);
  const pub = asObj(at(body, 'administrativeInformation', 'publicationAndOwnership'));
  const uuidRaw = str(dsi['common:UUID'] ?? dsi.UUID).trim();
  const version = str(pub['common:dataSetVersion'] ?? pub.dataSetVersion).trim();
  if (!UUID_RE.test(uuidRaw) || !VERSION_RE.test(version)) {
    throw new Error(
      `Payload is missing valid UUID ("${uuidRaw}") or dataSetVersion ("${version}", expected NN.NN.NNN)`,
    );
  }
  const uuid = uuidRaw.toLowerCase();
  for (const wrapper of wrappers) {
    if (wrapper.id != null && lower(wrapper.id) !== uuid) {
      throw new Error(`Wrapper id "${str(wrapper.id)}" conflicts with dataset UUID "${uuid}"`);
    }
    if (wrapper.version != null && str(wrapper.version).trim() !== version) {
      throw new Error(`Wrapper version "${str(wrapper.version)}" conflicts with dataset version "${version}"`);
    }
  }

  const nameObj = dsi.name;
  const namesZh: string[] = [];
  const namesEn: string[] = [];
  if (isObj(nameObj)) {
    for (const segKey of [
      'baseName',
      'treatmentStandardsRoutes',
      'mixAndLocationTypes',
      'functionalUnitFlowProperties',
      'flowProperties',
    ]) {
      const langs = extractLangTexts(nameObj[segKey]);
      if (langs.zh) namesZh.push(langs.zh);
      if (langs.en) namesEn.push(langs.en);
      if (!langs.zh && !langs.en && langs.und) namesEn.push(langs.und);
    }
  } else {
    for (const segKey of ['common:shortName', 'common:name']) {
      const langs = extractLangTexts(dsi[segKey]);
      if (langs.zh) namesZh.push(langs.zh);
      if (langs.en) namesEn.push(langs.en);
      if (!langs.zh && !langs.en && langs.und) namesEn.push(langs.und);
    }
  }

  const location =
    meta.kind === 'process' || meta.kind === 'lifecyclemodel'
      ? str(at(info, 'geography', 'locationOfOperationSupplyOrProduction', '@location')).trim()
      : '';

  const qrefFlowKeys: string[] = [];
  if (meta.kind === 'process') {
    const qrefIds = new Set(
      asArray(at(info, 'quantitativeReference', 'referenceToReferenceFlow'))
        .filter((x) => x != null)
        .map((x) => str(x)),
    );
    for (const ex of asArray(at(body, 'exchanges', 'exchange'))) {
      if (!isObj(ex)) continue;
      if (!qrefIds.has(str(ex['@dataSetInternalID']))) continue;
      const ref = asObj(ex.referenceToFlowDataSet);
      const rid = str(ref['@refObjectId']).trim();
      const rver = str(ref['@version']).trim();
      if (UUID_RE.test(rid) && VERSION_RE.test(rver)) {
        qrefFlowKeys.push(entityKey('flow', rid, rver));
      }
    }
  }

  const outgoingRefs: OutgoingRef[] = [];
  const seenOut = new Set<string>();
  for (const [pointer, ref] of nestedReferences(payload)) {
    const targetKey = referenceKeyOf(ref);
    if (!targetKey) continue;
    const dedupeKey = `${targetKey}\0${pointer}`;
    if (!seenOut.has(dedupeKey)) {
      seenOut.add(dedupeKey);
      outgoingRefs.push({ target_key: targetKey, pointer });
    }
  }

  const commentLangs = extractLangTexts(dsi['common:generalComment']);
  const comment = Object.values(commentLangs).filter(Boolean).join(' ');

  return {
    key: entityKey(meta.kind, uuid, version),
    kind: meta.kind,
    rootKey,
    uuid,
    version,
    name_en: namesEn.join(' | '),
    name_zh: namesZh.join(' | '),
    location,
    qref_flow_keys: qrefFlowKeys,
    comment,
    outgoing_refs: outgoingRefs,
    payload,
    path: relPath,
  };
}

export function readBenchMode(root: string): Obj {
  const modePath = join(root, '.bench_mode.json');
  if (!existsSync(modePath)) return {};
  return asObj(JSON.parse(readFileSync(modePath, 'utf8')));
}

export function parseOptions(args: string[], stringOpts: string[] = [], booleanOpts: string[] = []) {
  return parseArgs({
    args,
    allowPositionals: true,
    strict: true,
    options: Object.fromEntries([
      ...stringOpts.map((name) => [name, { type: 'string' }] as const),
      ...booleanOpts.map((name) => [name, { type: 'boolean' }] as const),
    ]),
  });
}

export function requireOpt(value: string | boolean | undefined, flag: string): string {
  if (typeof value !== 'string' || !value.trim()) {
    throw new Error(`${flag} is required`);
  }
  return value.trim();
}

export function parsePositiveInt(raw: string | boolean | undefined, fallback: number, flag: string): number {
  if (raw === undefined) return fallback;
  if (typeof raw !== 'string' || !/^\d+$/.test(raw.trim())) {
    throw new Error(`${flag} must be a positive integer`);
  }
  const num = Number(raw.trim());
  if (!Number.isSafeInteger(num) || num < 1) {
    throw new Error(`${flag} must be a positive integer`);
  }
  return num;
}

export function emitOutput<T>(data: T, asJson: boolean, formatHuman: (data: T) => string): void {
  if (asJson) {
    process.stdout.write(`${JSON.stringify(data, null, 2)}\n`);
  } else {
    const rendered = formatHuman(data);
    process.stdout.write(rendered.endsWith('\n') ? rendered : `${rendered}\n`);
  }
}
