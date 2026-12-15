import { spawnSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import {
  existsSync,
  lstatSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  readdirSync,
  renameSync,
  rmSync,
  writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { basename, dirname, extname, isAbsolute, join, relative, resolve } from 'node:path';
import type { DatabaseSync } from 'node:sqlite';
import { pathToFileURL } from 'node:url';
import { checkNativeDatasetHygiene } from './content-hygiene.ts';
import { keyOf, KINDS as TIDAS_KINDS, nestedReferences, REFERENCE_TYPES, summarize } from './references.ts';
import { corpusCommand, dataset, openStore } from './store-cli.ts';
import {
  array,
  at,
  inside,
  isObj,
  lower,
  obj,
  resolveExistingPrefix,
  str,
  UUID,
  VERSION,
} from './types.ts';
import type { Obj } from './types.ts';

export const CLI_VERSION = '0.4.6';
const CLI_RELATIVE = 'node_modules/@tiangong-lca/cli/bin/tiangong-lca.js';

const KINDS: Record<string, string> = {
  process: 'process',
  flow: 'flow',
  model: 'lifecyclemodel',
  source: 'source',
  contact: 'contact',
  unitgroup: 'unitgroup',
  flowproperty: 'flowproperty',
};

const DATASET_ACTIONS = ['get', 'search', 'list', 'list-references', 'validate', 'statistics', 'contract'] as const;
const DATASET_ACTION_SET = new Set<string>(DATASET_ACTIONS);
const QA_KINDS = new Set(['flow', 'flowproperty', 'unitgroup']);
const CATEGORY_OF: Record<string, string> = {
  flow: 'flows',
  flowproperty: 'flowproperties',
  unitgroup: 'unitgroups',
  process: 'processes',
  source: 'sources',
  contact: 'contacts',
  lciamethod: 'lciamethods',
  lifecyclemodel: 'lifecyclemodels',
};
const DENIED_WORKSPACE_PARTS = new Set(['.bench_control', 'private_eval', '.secrets']);
const GOVERNANCE_FILENAMES = new Set([
  'submission_manifest.json',
  'target-dispositions.json',
  'allocation-ledger.json',
  'evidence-anchors.json',
]);
const REMOTE_OVERRIDE_FLAGS = new Set([
  '--api-base-url',
  '--supabase-url',
  '--base-url',
  '--endpoint',
  '--remote-url',
  '--server-url',
  '--url',
  '--publishable-key',
  '--access-token',
  '--session-file',
  '--remote',
]);
const STAGE_STATE_SQL =
  'CASE WHEN EXISTS (SELECT 1 FROM stage_before.entities b WHERE b.key = e.key AND b.payload_sha256 = e.payload_sha256) THEN 100 ELSE 0 END';

class LcaCowError extends Error {
  code: string;
  constructor(code: string, message: string) {
    super(message);
    this.code = code;
  }
}

type ParsedArgs = {
  command: string[];
  unknown: string[];
  json: boolean;
  force: boolean;
  dryRun: boolean;
  query?: string;
  uuid?: string;
  version?: string;
  scope?: string;
  state?: number;
  kind?: string;
  limit?: number;
  maxRows?: number;
  groupBy?: string;
  owner?: string;
  input?: string;
  before?: string;
  after?: string;
  directory?: string;
  output?: string;
  checks?: string;
  include?: string;
  referenceDocuments?: string;
};

type OfficialRuntime = {
  node: string;
  entry: string;
  cwd: string;
  version: string;
};

function deepEqual(left: unknown, right: unknown): boolean {
  if (left === right) return true;
  if (typeof left !== typeof right || left === null || right === null) return false;
  if (Array.isArray(left) || Array.isArray(right)) {
    if (!Array.isArray(left) || !Array.isArray(right) || left.length !== right.length) return false;
    return left.every((item, index) => deepEqual(item, right[index]));
  }
  if (isObj(left) && isObj(right)) {
    const leftKeys = Object.keys(left);
    const rightKeys = Object.keys(right);
    if (leftKeys.length !== rightKeys.length) return false;
    return leftKeys.every(key => Object.hasOwn(right, key) && deepEqual(left[key], right[key]));
  }
  return false;
}

function strictInt(raw: string, label: string): number {
  const trimmed = raw.trim();
  if (!/^-?\d+$/.test(trimmed)) throw new Error(`${label} must be an integer (got ${JSON.stringify(raw)})`);
  const parsed = Number(trimmed);
  if (!Number.isSafeInteger(parsed)) throw new Error(`${label} is out of range`);
  return parsed;
}

function publicArgv(argv: string[]): string[] {
  if (argv[0] === '--' && argv[1] !== '--') return argv.slice(1);
  if (argv[0] === '--json' && argv.length > 1) {
    const tail = argv.slice(1);
    const split = tail.indexOf('--');
    return split >= 0 ? [...tail.slice(0, split), '--json', ...tail.slice(split)] : [...tail, '--json'];
  }
  return argv;
}

export function enforceLauncherRedlines(command: string[], rawArgs: string[] = []): void {
  for (const token of rawArgs) {
    if (token === '--') break;
    const flag = token.includes('=') ? token.slice(0, token.indexOf('=')) : token;
    if (REMOTE_OVERRIDE_FLAGS.has(flag)) {
      throw new LcaCowError(
        'MUTATION_DISABLED',
        `Hard redline: remote URL or credential override ${flag} is disabled in the offline benchmark CLI.`,
      );
    }
  }

  const normalized = publicArgv(command);
  if (normalized[0] === 'auth' && ['login', 'logout', 'refresh', 'token'].includes(normalized[1] ?? '')) {
    throw new LcaCowError(
      'MUTATION_DISABLED',
      `Hard redline: online auth ${normalized[1]} is disabled in the offline benchmark CLI.`,
    );
  }
  if (normalized[0] === 'review' && (normalized[1] === 'submit' || normalized[1] === 'resubmit')) {
    throw new LcaCowError(
      'MUTATION_DISABLED',
      'Hard redline: live review submit/resubmit is disabled in the offline benchmark CLI.',
    );
  }
  if (normalized[0] === 'dataset' && normalized[1] === 'model' && normalized[2] === 'result-group') {
    throw new LcaCowError(
      'MUTATION_DISABLED',
      'Hard redline: dataset model result-group write is disabled without explicit inspect/recover or human operator control.',
    );
  }
  if (normalized.length >= 3 && normalized[0] === 'dataset') {
    const action = normalized[2];
    if (action === 'publish') {
      throw new LcaCowError(
        'MUTATION_DISABLED',
        'Hard redline: dataset publish is disabled in the offline benchmark CLI; human operator owns publication.',
      );
    }
    if (action === 'delete') {
      throw new LcaCowError(
        'MUTATION_DISABLED',
        'Hard redline: dataset delete is disabled in the offline benchmark CLI; human operator owns deletion.',
      );
    }
    if (action === 'create' || action === 'save') {
      throw new LcaCowError(
        'MUTATION_DISABLED',
        'Hard redline: direct dataset create/save from worker CLI is blocked. Stage datasets in staging/ and commit through the benchmark commit gate.',
      );
    }
  }
}

function parseCliArgs(args: string[]): ParsedArgs {
  const parsed: ParsedArgs = {
    command: [],
    unknown: [],
    json: false,
    force: false,
    dryRun: false,
  };
  const valueMap: Record<string, keyof ParsedArgs> = {
    '--query': 'query',
    '--uuid': 'uuid',
    '--id': 'uuid',
    '--version': 'version',
    '--scope': 'scope',
    '--kind': 'kind',
    '--group-by': 'groupBy',
    '--owner': 'owner',
    '--input': 'input',
    '--file': 'input',
    '--before': 'before',
    '--after': 'after',
    '--dir': 'directory',
    '--directory': 'directory',
    '--output': 'output',
    '--checks': 'checks',
    '--include': 'include',
    '--reference-documents': 'referenceDocuments',
  };
  const intMap: Record<string, 'state' | 'limit' | 'maxRows'> = {
    '--state': 'state',
    '--limit': 'limit',
    '--max-rows': 'maxRows',
  };

  let literalOnly = false;
  for (let i = 0; i < args.length; i += 1) {
    const token = args[i];
    if (literalOnly) {
      parsed.command.push(token);
      continue;
    }
    if (token === '--') {
      literalOnly = true;
      continue;
    }
    if (!token.startsWith('-') || token === '-') {
      parsed.command.push(token);
      continue;
    }
    if (token === '--json') {
      parsed.json = true;
      continue;
    }
    if (token === '--force') {
      parsed.force = true;
      continue;
    }
    if (token === '--dry-run') {
      parsed.dryRun = true;
      continue;
    }

    const eqIdx = token.indexOf('=');
    const flag = eqIdx >= 0 ? token.slice(0, eqIdx) : token;
    if (REMOTE_OVERRIDE_FLAGS.has(flag)) {
      throw new LcaCowError(
        'MUTATION_DISABLED',
        `Hard redline: remote URL or credential override ${flag} is disabled in the offline benchmark CLI.`,
      );
    }
    const readVal = (): string => {
      if (eqIdx >= 0) return token.slice(eqIdx + 1);
      if (i + 1 >= args.length) throw new Error(`Option ${flag} requires a value`);
      i += 1;
      return args[i];
    };

    if (Object.hasOwn(valueMap, flag)) {
      const targetKey = valueMap[flag];
      (parsed as Record<string, unknown>)[targetKey] = readVal();
      continue;
    }
    if (Object.hasOwn(intMap, flag)) {
      const targetKey = intMap[flag];
      const value = strictInt(readVal(), flag);
      if (targetKey === 'state' && value !== 0 && value !== 100) {
        throw new Error('--state must be 0 or 100');
      }
      parsed[targetKey] = value;
      continue;
    }
    parsed.unknown.push(token);
  }
  return parsed;
}

function safeWorkspacePath(root: string, rawPath: string, forOutput = false): string {
  if (!rawPath || rawPath.includes('\0')) throw new Error('Invalid workspace path');
  let base = root;
  if (!isAbsolute(rawPath)) {
    let cwd = root;
    try {
      cwd = resolveExistingPrefix(process.cwd());
    } catch {
      cwd = root;
    }
    if (inside(root, cwd) && cwd !== root) {
      if (forOutput || existsSync(resolve(cwd, rawPath))) base = cwd;
    }
  }
  const candidate = resolve(base, rawPath);
  const resolved = resolveExistingPrefix(candidate);
  if (!inside(root, resolved)) throw new Error('Input must be inside the workspace');
  const rel = relative(root, resolved);
  if (rel && rel.split(/[\\/]/).some(part => DENIED_WORKSPACE_PARTS.has(part))) {
    throw new Error('Private files are unavailable to CLI tools');
  }
  return resolved;
}

function atomicWriteJson(target: string, body: unknown, force: boolean): void {
  try {
    const st = lstatSync(target);
    if (st.isSymbolicLink()) throw new Error('Output path must not be a symlink');
    if (st.isDirectory()) throw new Error('Output path must not be a directory');
    if (!force) throw new Error(`Output file already exists; pass --force to overwrite: ${target}`);
  } catch (error) {
    if ((error as NodeJS.ErrnoException)?.code !== 'ENOENT') throw error;
  }
  mkdirSync(dirname(target), { recursive: true });
  const temp = join(dirname(target), `.${basename(target)}.${randomUUID()}.tmp`);
  try {
    writeFileSync(temp, `${JSON.stringify(body, null, 2)}\n`, { flag: 'wx', flush: true });
    renameSync(temp, target);
  } finally {
    rmSync(temp, { force: true });
  }
}

function resolveScope(request: Obj, parsed: ParsedArgs): string {
  const scope = parsed.scope ?? (request.scope != null ? str(request.scope) : 'local');
  if (!['local', 'open', 'all', 'public'].includes(scope) || parsed.owner !== undefined || request.owner != null) {
    throw new LcaCowError(
      'OFFLINE_UNAVAILABLE',
      'Only the visible local snapshot is available; remote ownership and account scopes are unavailable',
    );
  }
  return scope;
}

function findFallbackCliEntry(): string | undefined {
  const roots = [
    resolve(import.meta.dirname, '../../..'),
    resolve(import.meta.dirname, '../../../../tiangong-lca-workbench'),
  ];
  const rels = [
    join(`.toolchain/cli/${CLI_VERSION}`, CLI_RELATIVE),
    join(`.toolchain/package-tools/cli-${CLI_VERSION}`, CLI_RELATIVE),
    join('installation/cli', CLI_RELATIVE),
  ];
  for (const rel of rels) {
    for (const candidateRoot of roots) {
      const candidate = join(candidateRoot, rel);
      if (existsSync(candidate)) return candidate;
    }
  }
  return undefined;
}

function findFallbackNodeBinary(root: string, inSandbox = false): string | undefined {
  if (!inSandbox) {
    const explicit = process.env.LCI_BENCH_TIANGONG_NODE;
    if (explicit && existsSync(explicit)) return explicit;
  }
  const roots = inSandbox
    ? [root]
    : [
        root,
        resolve(import.meta.dirname, '../../..'),
        resolve(import.meta.dirname, '../../../../tiangong-lca-workbench'),
      ];
  for (const candidateRoot of roots) {
    const nodeRoot = join(candidateRoot, '.toolchain/node');
    if (!existsSync(nodeRoot)) continue;
    try {
      const entries = readdirSync(nodeRoot)
        .filter(name => name !== 'bin')
        .sort((a, b) => b.localeCompare(a, undefined, { numeric: true }));
      for (const name of entries) {
        const candidate = join(nodeRoot, name, 'bin/node');
        if (existsSync(candidate)) return candidate;
      }
    } catch {
      // Ignore unreadable or non-directory .toolchain/node
    }
    const direct = join(nodeRoot, 'bin/node');
    if (existsSync(direct)) return direct;
  }
  return undefined;
}

function resolveOfficialRuntime(root: string): OfficialRuntime {
  const mounted = join(root, '.toolchain/tiangong-lca');
  const localEntry = join(mounted, CLI_RELATIVE);
  const sandboxEnv = process.env.LCI_BENCH_SCIENCE_SANDBOX;
  const inSandbox = Boolean(sandboxEnv && resolveExistingPrefix(sandboxEnv) === root);
  let entry: string | undefined;
  if (existsSync(localEntry)) {
    entry = localEntry;
  } else if (!inSandbox) {
    const explicit = process.env.LCI_BENCH_TIANGONG_CLI_ENTRY;
    entry = explicit && existsSync(explicit) ? explicit : findFallbackCliEntry();
  }
  if (!entry || !existsSync(entry)) {
    throw new LcaCowError('OFFLINE_UNAVAILABLE', 'The official offline SDK is not mounted');
  }
  const metadata = obj(JSON.parse(readFileSync(join(dirname(entry), '../package.json'), 'utf8')));
  if (metadata.name !== '@tiangong-lca/cli' || metadata.version !== CLI_VERSION) {
    throw new LcaCowError('OFFLINE_UNAVAILABLE', `The offline toolchain requires @tiangong-lca/cli@${CLI_VERSION}`);
  }
  const mountedNode = join(mounted, 'bin/node');
  const node = existsSync(mountedNode)
    ? mountedNode
    : findFallbackNodeBinary(root, inSandbox) ?? process.execPath;
  return { node, entry, cwd: existsSync(mounted) ? mounted : dirname(entry), version: CLI_VERSION };
}

function officialResult(root: string, argv: string[]): { exitCode: number; body: Obj } {
  const rt = resolveOfficialRuntime(root);
  const temp = mkdtempSync(join(tmpdir(), 'lci-sdk-'));
  try {
    const result = spawnSync(rt.node, ['--no-warnings', rt.entry, ...argv, '--json'], {
      cwd: rt.cwd,
      env: { PATH: '/usr/bin:/bin', HOME: temp, TMPDIR: temp, NO_NETWORK: '1' },
      encoding: 'utf8',
      timeout: 30_000,
      maxBuffer: 16 * 1024 * 1024,
    });
    if (result.error) throw result.error;
    if (result.status === null) {
      throw new Error(`Official CLI ${argv.slice(0, 3).join(' ')} stopped: ${result.signal}`);
    }
    let parsed: unknown;
    try {
      parsed = JSON.parse(result.stdout);
    } catch {
      throw new Error(
        `Official CLI ${argv.slice(0, 3).join(' ')} failed (exit ${result.status}): ${(result.stderr || '').trim()}`,
      );
    }
    if (!isObj(parsed)) throw new Error('Official CLI returned an invalid result envelope');
    return { exitCode: result.status, body: parsed };
  } finally {
    rmSync(temp, { recursive: true, force: true });
  }
}

function openCowStore(root: string): { db: DatabaseSync; hasBaseline: boolean } {
  const db = openStore(root);
  const baseline = process.env.LCI_BENCH_BASELINE_INDEX;
  if (!baseline) return { db, hasBaseline: false };
  if (!existsSync(baseline)) {
    db.close();
    throw new Error('Computing stateCode requires the live CoW index and the stage baseline index');
  }
  try {
    const uri = pathToFileURL(baseline);
    uri.searchParams.set('mode', 'ro');
    uri.searchParams.set('immutable', '1');
    db.prepare('ATTACH DATABASE ? AS stage_before').run(uri.href);
  } catch (error) {
    db.close();
    throw error;
  }
  return { db, hasBaseline: true };
}

function stateFilter(hasBaseline: boolean, states: number[]): { where: string; params: number[] } {
  if (!states.length) return { where: '', params: [] };
  if (!hasBaseline) throw new Error('State filtering requires the stage baseline index');
  return {
    where: ` AND (${STAGE_STATE_SQL}) IN (${states.map(() => '?').join(', ')})`,
    params: states,
  };
}

function formatEntityRow(row: Record<string, unknown>, hasBaseline: boolean): Obj {
  return {
    key: row.key,
    kind: row.kind,
    uuid: row.uuid,
    version: row.version,
    name_en: row.name_en,
    name_zh: row.name_zh,
    location: row.location,
    qref_flow_keys: JSON.parse(str(row.qref_flows) || '[]'),
    ...(hasBaseline ? { stateCode: row.stateCode } : {}),
  };
}

function storeList(
  db: DatabaseSync,
  hasBaseline: boolean,
  kind: string,
  limit: number,
  state?: number,
): Obj[] {
  const { where, params: stateParams } = stateFilter(hasBaseline, state === undefined ? [] : [state]);
  const stateSql = hasBaseline ? STAGE_STATE_SQL : 'NULL';
  const rows = db
    .prepare(
      `SELECT e.key, e.kind, e.uuid, e.version, e.name_en, e.name_zh, e.location, e.qref_flows, ${stateSql} AS stateCode ` +
        `FROM entities e WHERE e.kind = ?${where} ORDER BY e.key LIMIT ?`,
    )
    .all(kind, ...stateParams, limit) as Record<string, unknown>[];
  return rows.map(row => formatEntityRow(row, hasBaseline));
}

function storeSearch(
  db: DatabaseSync,
  hasBaseline: boolean,
  query: string,
  kind: string,
  limit: number,
  state?: number,
): Obj[] {
  const tokens = query.trim().split(/\s+/).filter(Boolean);
  if (!tokens.length) return storeList(db, hasBaseline, kind, limit, state);
  const { where, params: stateParams } = stateFilter(hasBaseline, state === undefined ? [] : [state]);
  const stateSql = hasBaseline ? STAGE_STATE_SQL : 'NULL';
  const ftsExpr = tokens.map(token => `"${token.replaceAll('"', '""')}"*`).join(' ');
  const selectFields = `e.key, e.kind, e.uuid, e.version, e.name_en, e.name_zh, e.location, e.qref_flows, ${stateSql} AS stateCode`;
  let rows: Record<string, unknown>[] = [];
  try {
    rows = db
      .prepare(
        `SELECT ${selectFields} FROM entities_fts f JOIN entities e ON f.key = e.key ` +
          `WHERE entities_fts MATCH ? AND e.kind = ?${where} ORDER BY bm25(entities_fts) LIMIT ?`,
      )
      .all(ftsExpr, kind, ...stateParams, limit) as Record<string, unknown>[];
  } catch (error) {
    if (!(error instanceof Error) || !/fts5|syntax error|no such table/i.test(error.message)) throw error;
  }
  if (!rows.length) {
    const likeClause = tokens
      .map(() => '(e.name_zh LIKE ? OR e.name_en LIKE ? OR e.uuid LIKE ? OR e.location LIKE ?)')
      .join(' AND ');
    const likeParams = tokens.flatMap(token => {
      const pat = `%${token}%`;
      return [pat, pat, pat, pat];
    });
    rows = db
      .prepare(
        `SELECT ${selectFields} FROM entities e WHERE ${likeClause} AND e.kind = ?${where} ORDER BY e.key LIMIT ?`,
      )
      .all(...likeParams, kind, ...stateParams, limit) as Record<string, unknown>[];
  }
  return rows.map(row => formatEntityRow(row, hasBaseline));
}

function storeDatasetState(db: DatabaseSync, hasBaseline: boolean, key: string): number | null {
  if (!hasBaseline) return null;
  const row = db
    .prepare(`SELECT ${STAGE_STATE_SQL} AS stateCode FROM entities e WHERE e.key = ?`)
    .get(key) as Record<string, unknown> | undefined;
  return row && typeof row.stateCode === 'number' ? row.stateCode : null;
}

function storeLatestVersion(db: DatabaseSync, kind: string, uuid: string): string | null {
  const row = db
    .prepare('SELECT MAX(version) AS version FROM entities WHERE kind = ? AND uuid = ?')
    .get(kind, uuid) as Record<string, unknown> | undefined;
  return typeof row?.version === 'string' ? row.version : null;
}

function storeTraceRefs(db: DatabaseSync, kind: string, uuid: string, version: string): Obj {
  const key = keyOf(kind, uuid, version);
  const outgoing = db.prepare('SELECT target_key, pointer FROM edges WHERE src_key = ? ORDER BY target_key').all(key);
  const incoming = db.prepare('SELECT src_key, pointer FROM edges WHERE target_key = ? ORDER BY src_key').all(key);
  return { key, outgoing, incoming };
}

function storeStatistics(
  db: DatabaseSync,
  hasBaseline: boolean,
  kind: string,
  parsed: ParsedArgs,
  request: Obj,
): Obj {
  const scope = resolveScope(request, parsed);
  let limit: unknown = parsed.maxRows ?? (request.maxRows !== undefined ? request.maxRows : parsed.limit);
  if (limit === undefined || limit === null) limit = 10000;
  if (typeof limit !== 'number' || !Number.isSafeInteger(limit) || limit < 1) {
    throw new Error('maxRows must be a positive integer');
  }
  const grouping = parsed.groupBy ?? (request.groupBy != null ? str(request.groupBy) : 'state');
  if (!['state', 'location', 'version', 'kind'].includes(grouping)) {
    throw new LcaCowError('OFFLINE_UNAVAILABLE', `Grouping ${JSON.stringify(grouping)} is unavailable in the local snapshot`);
  }
  let states: unknown = parsed.state !== undefined ? [parsed.state] : request.stateCodes ?? [];
  if (
    !Array.isArray(states) ||
    states.some(code => typeof code !== 'number' || !Number.isInteger(code) || (code !== 0 && code !== 100))
  ) {
    throw new Error('stateCodes must contain only benchmark snapshot states 0 or 100');
  }
  let stateNums = states as number[];
  if (scope === 'public') {
    if (stateNums.includes(0)) throw new Error('The public snapshot scope requires state 100');
    stateNums = [100];
  }
  const { where, params: stateParams } = stateFilter(hasBaseline, stateNums);
  const stateSql = hasBaseline ? STAGE_STATE_SQL : 'NULL';
  const rows = db
    .prepare(
      `SELECT e.kind, e.version, e.location, ${stateSql} AS stateCode ` +
        `FROM entities e WHERE e.kind = ?${where} ORDER BY e.key LIMIT ?`,
    )
    .iterate(kind, ...stateParams, limit + 1);

  const counts: Record<string, number> = {};
  let scanned = 0;
  let unknown = 0;
  for (const row of rows as Iterable<Record<string, unknown>>) {
    if (scanned === limit) {
      return {
        scope,
        groupBy: grouping,
        scanned,
        groups: counts,
        unknownStateCount: unknown,
        maxRows: limit,
        completeness: 'partial',
      };
    }
    scanned += 1;
    const stateVal = row.stateCode;
    if (grouping === 'state' && (stateVal === null || stateVal === undefined)) unknown += 1;
    const rawVal = grouping === 'state' ? stateVal : row[grouping];
    const bucket = rawVal !== null && rawVal !== undefined && rawVal !== '' ? str(rawVal) : 'unknown';
    counts[bucket] = (counts[bucket] ?? 0) + 1;
  }
  return {
    scope,
    groupBy: grouping,
    scanned,
    groups: counts,
    unknownStateCount: unknown,
    maxRows: limit,
    completeness: unknown ? 'partial' : 'complete',
  };
}

function referenceBody(row: unknown): { key: string; kind: string; uuid: string; version: string; payload: Obj } | null {
  if (!isObj(row)) return null;
  let candidate: Obj = row;
  if (isObj(candidate.data) && isObj(candidate.data.content)) {
    candidate = candidate.data.content;
  }
  const envelope = isObj(candidate.data) && Object.keys(candidate.data).length ? candidate.data : candidate;
  const wrappers = ['json_ordered', 'jsonOrdered', 'json', 'payload', ...Object.values(TIDAS_KINDS).map(([k]) => k)];
  const payload = wrappers.map(field => envelope[field]).find(isObj) ?? envelope;
  for (const [rootKey, [kind, infoKey]] of Object.entries(TIDAS_KINDS)) {
    const body = payload[rootKey];
    if (!isObj(body)) continue;
    const dsi = obj(at(body, infoKey, 'dataSetInformation'));
    const pub = obj(at(body, 'administrativeInformation', 'publicationAndOwnership'));
    const ident = dsi['common:UUID'] ?? dsi.UUID;
    const version = pub['common:dataSetVersion'] ?? pub.dataSetVersion;
    if (typeof ident !== 'string' || !UUID.test(ident)) return null;
    if (typeof version !== 'string' || !VERSION.test(version)) return null;
    for (const wrapper of [envelope, candidate]) {
      const metaId = wrapper.id ?? ident;
      const metaVer = wrapper.version ?? version;
      if (typeof metaId !== 'string' || lower(metaId) !== lower(ident) || metaVer !== version) return null;
    }
    const normId = lower(ident);
    return { key: keyOf(kind, normId, version), kind, uuid: normId, version, payload };
  }
  return null;
}

function readReferenceRows(filePath: string): unknown[] {
  const text = readFileSync(filePath, 'utf8');
  if (extname(filePath).toLowerCase() === '.jsonl') {
    return text
      .split(/\r?\n/)
      .filter(line => line.trim())
      .map(line => JSON.parse(line));
  }
  const parsed: unknown = JSON.parse(text);
  if (isObj(parsed)) {
    if ('rows' in parsed) return Array.isArray(parsed.rows) ? parsed.rows : [parsed.rows];
    if ('documents' in parsed) return Array.isArray(parsed.documents) ? parsed.documents : [parsed.documents];
  }
  return Array.isArray(parsed) ? parsed : [parsed];
}

function targetOf(ref: Obj): { kind: string | undefined; uuid: string; version: string } {
  return {
    kind: REFERENCE_TYPES[lower(ref['@type'])],
    uuid: lower(ref['@refObjectId']),
    version: str(ref['@version']).trim(),
  };
}

function shortDescriptionOf(ref: Obj): string | null {
  const raw = ref['common:shortDescription'];
  const entry = Array.isArray(raw) ? raw.find(item => isObj(item) && item['#text']) : raw;
  if (isObj(entry) && typeof entry['#text'] === 'string') return entry['#text'];
  return typeof entry === 'string' ? entry : null;
}

class OfflineReferences {
  private readonly db: DatabaseSync;
  private readonly root: string;
  private readonly candidate: Obj;
  private readonly candidateKey: string | null;
  private readonly suppliedDocs = new Map<string, { kind: string; uuid: string; version: string; payload: Obj }>();
  private readonly packageDocs = new Map<string, { kind: string; uuid: string; version: string; payload: Obj }>();
  private readonly packageConflicts = new Set<string>();
  private readonly resolvedCache = new Map<string, Obj | null>();

  constructor(db: DatabaseSync, root: string, candidate: Obj, inputPath: string, suppliedPath?: string) {
    this.db = db;
    this.root = root;
    this.candidate = candidate;
    this.candidateKey = referenceBody(candidate)?.key ?? null;

    if (suppliedPath) {
      for (const row of readReferenceRows(suppliedPath)) {
        const parsed = referenceBody(row);
        if (!parsed) throw new Error('reference-documents must contain exact canonical TIDAS datasets');
        const existing = this.suppliedDocs.get(parsed.key);
        if (existing && !deepEqual(existing.payload, parsed.payload)) {
          throw new Error(`Conflicting supplied reference documents for ${parsed.key}`);
        }
        this.suppliedDocs.set(parsed.key, parsed);
      }
    }

    this.discoverPackageDocuments(inputPath);
  }

  private discoverPackageDocuments(inputPath: string): void {
    const stagingRoot = join(this.root, 'staging');
    const inStaging = existsSync(stagingRoot) && inside(stagingRoot, inputPath);
    const scanDir = inStaging ? stagingRoot : dirname(inputPath);
    if (!existsSync(scanDir)) return;
    let jsonPaths: string[] = [];
    try {
      const entries = readdirSync(scanDir, { recursive: inStaging, withFileTypes: true });
      jsonPaths = entries
        .filter(entry => entry.name.endsWith('.json') && !entry.isDirectory() && !entry.isSymbolicLink())
        .map(entry => join(entry.parentPath, entry.name))
        .sort();
    } catch {
      return;
    }
    for (const file of jsonPaths) {
      if (file === inputPath || GOVERNANCE_FILENAMES.has(basename(file))) continue;
      let st;
      try {
        st = lstatSync(file);
      } catch {
        continue;
      }
      if (st.isSymbolicLink() || !st.isFile()) continue;
      let raw: unknown;
      try {
        raw = JSON.parse(readFileSync(file, 'utf8'));
      } catch {
        continue;
      }
      const parsed = referenceBody(raw);
      if (!parsed || parsed.key === this.candidateKey) continue;
      const explicit = this.suppliedDocs.get(parsed.key);
      if (explicit) {
        if (!deepEqual(explicit.payload, parsed.payload)) {
          throw new Error(`Conflicting staged and supplied reference document for ${parsed.key}`);
        }
        continue;
      }
      const prevPkg = this.packageDocs.get(parsed.key);
      if (!prevPkg) this.packageDocs.set(parsed.key, parsed);
      else if (!deepEqual(prevPkg.payload, parsed.payload)) this.packageConflicts.add(parsed.key);
    }
  }

  read(kind: string, uuid: string, version: string): Obj | null {
    const key = keyOf(kind, uuid, version);
    if (key === this.candidateKey) return this.candidate;
    if (this.resolvedCache.has(key)) return this.resolvedCache.get(key) ?? null;

    const stored = dataset(this.db, kind, uuid, version, this.root) ?? null;
    const supplied = this.suppliedDocs.get(key)?.payload ?? null;
    if (stored !== null && supplied !== null && !deepEqual(stored, supplied)) {
      throw new Error(`Supplied reference differs from the local snapshot for ${key}`);
    }
    if (stored === null && supplied === null && this.packageConflicts.has(key)) {
      throw new Error(`Conflicting staged reference documents for ${key}`);
    }
    const packaged = this.packageDocs.get(key)?.payload ?? null;
    const resolved = stored ?? supplied ?? packaged;
    this.resolvedCache.set(key, resolved);
    return resolved;
  }

  processDocuments(): Obj[] {
    const docs = new Map<string, Obj>();
    for (const [key, entry] of this.suppliedDocs) {
      if (QA_KINDS.has(entry.kind)) docs.set(key, entry.payload);
    }
    const queue: Array<{ kind: string | undefined; uuid: string; version: string }> = [
      ...[...nestedReferences(this.candidate)].map(([, ref]) => targetOf(ref)),
    ];
    const seen = new Set<string>();
    while (queue.length > 0) {
      const next = queue.shift()!;
      if (!next.kind || !QA_KINDS.has(next.kind) || !UUID.test(next.uuid) || !VERSION.test(next.version)) continue;
      const key = keyOf(next.kind, next.uuid, next.version);
      if (seen.has(key)) continue;
      seen.add(key);
      const body = this.read(next.kind, next.uuid, next.version);
      if (body) {
        docs.set(key, body);
        for (const [, ref] of nestedReferences(body)) queue.push(targetOf(ref));
      }
    }
    return [...docs.values()];
  }

  allocationFlowDocuments(): Obj[] {
    const exchanges = array(at(this.candidate, 'processDataSet', 'exchanges', 'exchange')).filter(isObj);
    const targetIds = new Set<string>();
    for (const ex of exchanges) {
      for (const alloc of array(at(ex, 'allocations', 'allocation')).filter(isObj)) {
        const targetId = alloc['@internalReferenceToCoProduct'];
        if (targetId !== undefined && targetId !== null && str(targetId).trim() !== '') {
          targetIds.add(str(targetId));
        }
      }
    }
    if (!targetIds.size) return [];
    const docs = new Map<string, Obj>();
    for (const ex of exchanges) {
      if (!targetIds.has(str(ex['@dataSetInternalID']))) continue;
      const ref = obj(ex.referenceToFlowDataSet);
      const uid = lower(ref['@refObjectId']);
      const ver = str(ref['@version']).trim();
      if (!UUID.test(uid) || !VERSION.test(ver)) continue;
      const flowDoc = this.read('flow', uid, ver);
      if (flowDoc && isObj(flowDoc.flowDataSet)) {
        docs.set(keyOf('flow', uid, ver), flowDoc);
      }
    }
    return [...docs.values()];
  }

  audit(): Obj {
    const checks: Obj[] = [];
    const blockers: Obj[] = [];
    for (const [path, ref] of nestedReferences(this.candidate)) {
      const { kind, uuid, version } = targetOf(ref);
      const table = kind ? CATEGORY_OF[kind] ?? null : null;
      let exactDoc: Obj | null = null;
      let latest: string | null = null;
      let status: string;
      if (!kind || !UUID.test(uuid)) {
        status = 'unsupported_type';
      } else if (!VERSION.test(version)) {
        status = version ? 'missing_version' : 'version_missing';
      } else {
        exactDoc = this.read(kind, uuid, version);
        const dbLatest = storeLatestVersion(this.db, kind, uuid);
        const candidates = [
          dbLatest,
          ...[...this.suppliedDocs.values(), ...this.packageDocs.values()]
            .filter(entry => entry.kind === kind && entry.uuid === uuid)
            .map(entry => entry.version),
          exactDoc !== null ? version : null,
        ].filter((value): value is string => typeof value === 'string');
        latest = candidates.sort().at(-1) ?? null;
        status = exactDoc !== null ? 'ok' : latest ? 'missing_version' : 'missing_dataset';
      }
      const subject = `${table || 'unknown'}:${uuid}@${version || '?'}`;
      const message =
        status === 'ok' ? `Exact local reference resolved: ${subject}.` : `Local reference ${status}: ${subject}.`;
      const check: Obj = {
        row_index: 0,
        role: 'reference',
        path,
        table,
        type: ref['@type'] ?? null,
        id: uuid,
        version: version || null,
        exact_version: exactDoc !== null ? version : null,
        latest_version: latest,
        exact_source_url: null,
        latest_source_url: null,
        short_description: shortDescriptionOf(ref),
        status,
        message,
      };
      checks.push(check);
      if (status !== 'ok') {
        blockers.push({
          row_index: 0,
          role: 'reference',
          path,
          table,
          id: uuid,
          version: version || null,
          latest_version: latest,
          message,
          code: status,
          severity: 'error',
        });
      }
    }
    const countBy = (field: string) =>
      checks.reduce<Record<string, number>>((acc, item) => {
        const key = str(item[field]);
        if (key) acc[key] = (acc[key] ?? 0) + 1;
        return acc;
      }, {});
    return {
      status: blockers.length ? 'failed' : 'passed',
      rootPolicy: 'candidate',
      blockers,
      checks,
      observedAt: new Date().toISOString(),
      counts: {
        rows: 1,
        references: checks.length,
        checked: checks.length,
        blockers: blockers.length,
        by_status: countBy('status'),
        by_table: countBy('table'),
      },
    };
  }
}

function validateDataset(
  root: string,
  name: string,
  inputPath: string,
  request: Obj,
  parsed: ParsedArgs,
): { exitCode: number; body: Obj } {
  if (parsed.referenceDocuments !== undefined && name !== 'process') {
    throw new LcaCowError(
      'INVALID_LOCAL_REQUEST',
      `dataset ${name} validate does not accept --reference-documents; only dataset process validate accepts --reference-documents.`,
    );
  }
  const ds = summarize(request, basename(inputPath));
  if (ds.kind !== KINDS[name]) throw new Error(`${basename(inputPath)}: expected dataset ${name}`);
  const hygieneIssues = checkNativeDatasetHygiene(ds.payload, basename(inputPath));
  const requested = [...new Set(str(parsed.checks || 'schema,business').split(',').map(c => c.trim()).filter(Boolean))];
  const wantReferences = requested.includes('references');
  const checks = requested.filter(c => c !== 'references');
  if (!checks.length) checks.push('schema', 'business');

  resolveOfficialRuntime(root);

  const suppliedPath = parsed.referenceDocuments ? safeWorkspacePath(root, parsed.referenceDocuments) : undefined;
  const needLocal = wantReferences || (name === 'process' && (checks.includes('business') || Boolean(suppliedPath)));

  const { db } = openCowStore(root);
  const scratch = mkdtempSync(join(tmpdir(), 'lci-reference-documents-'));
  try {
    const local = needLocal ? new OfflineReferences(db, root, ds.payload, inputPath, suppliedPath) : null;
    let cliInputPath = inputPath;
    const argv = ['dataset', name, 'validate', '--checks', checks.join(',')];
    if (name === 'process' && checks.includes('business') && local) {
      const mergedDocsPath = join(scratch, 'documents.json');
      writeFileSync(mergedDocsPath, JSON.stringify({ documents: local.processDocuments() }));
      argv.push('--reference-documents', mergedDocsPath);

      if (!isObj(request.semantic_context)) {
        const allocFlows = local.allocationFlowDocuments();
        if (allocFlows.length > 0) {
          cliInputPath = join(scratch, 'candidate-with-semantic.json');
          writeFileSync(
            cliInputPath,
            JSON.stringify({ ...request, semantic_context: { flow_documents: allocFlows } }),
          );
        }
      }
    }
    const fullOut = join(scratch, 'validation-full.json');
    argv.push('--input', cliInputPath, '--output', fullOut, '--force');

    const { exitCode, body } = officialResult(root, argv);
    const data = isObj(body.data) ? body.data : null;
    let validation = data && isObj(data.validation) ? data.validation : null;
    if (!validation) {
      if (exitCode) return { exitCode, body };
      throw new Error('Official CLI returned no validation report');
    }

    if (existsSync(fullOut)) {
      try {
        const fullParsed: unknown = JSON.parse(readFileSync(fullOut, 'utf8'));
        const consistencyKeys = ['id', 'version', 'type', 'status', 'issue_count', 'payload_sha256'] as const;
        if (isObj(fullParsed) && consistencyKeys.every(key => fullParsed[key] === validation![key])) {
          validation = fullParsed;
          data!.validation = fullParsed;
          if (isObj(body.completeness)) body.completeness.truncated = false;
        }
      } catch {
        // Keep preview if full artifact could not be read.
      }
    }

    validation.offline_hygiene = { ok: hygieneIssues.length === 0, issues: hygieneIssues };
    if (hygieneIssues.length > 0) {
      const existingIssues = Array.isArray(validation.issues) ? validation.issues : [];
      validation.issues = [...existingIssues, ...hygieneIssues];
      validation.issue_count = validation.issues.length;
      validation.status = 'failed';
      body.outcome = 'validation_failed';
    }
    if (wantReferences && local) {
      const refs = local.audit();
      validation.references = refs;
      validation.checks = [...checks, 'references'];
      if (!isObj(body.completeness)) body.completeness = {};
      const completeness = body.completeness as Obj;
      for (const layer of [validation, completeness]) {
        layer.notChecked = array(layer.notChecked).filter(item => item !== 'remote_references');
      }
      completeness.scope = 'local_checks_and_exact_reference_admission';
      if (refs.status === 'failed') {
        validation.status = 'failed';
        body.outcome = 'validation_failed';
      }
      body.summary = `${name} validation ${str(validation.status)}; checks: ${(validation.checks as string[]).join(',')}.`;
    }
    const ok = exitCode === 0 && validation.status === 'passed';
    data!.ok = ok;
    if ('ok' in validation) validation.ok = ok;
    return { exitCode: exitCode || (ok ? 0 : 1), body };
  } finally {
    db.close();
    rmSync(scratch, { recursive: true, force: true });
  }
}

function compareProcesses(
  root: string,
  db: DatabaseSync,
  parsed: ParsedArgs,
  request: Obj,
): Obj {
  const resolveSide = (value: unknown, label: string) => {
    let raw: unknown = value;
    if (typeof raw === 'string') {
      const path = safeWorkspacePath(root, raw);
      raw = JSON.parse(readFileSync(path, 'utf8'));
    } else if (isObj(raw) && !isObj(raw.processDataSet) && ('id' in raw || 'uuid' in raw)) {
      const uid = str(raw.id ?? raw.uuid);
      const ver = raw.version != null ? str(raw.version) : undefined;
      const found = dataset(db, 'process', uid, ver, root);
      if (!found) throw new Error(`Dataset not found: process/${uid}@${ver || '*'}`);
      raw = found;
    }
    const summary = summarize(raw, label);
    if (summary.kind !== 'process') {
      throw new Error(`${label} must be a canonical Process or an exact local Process reference`);
    }
    return summary;
  };

  let beforeVal: unknown;
  let afterVal: unknown;
  if (parsed.before || parsed.after) {
    if (!parsed.before || !parsed.after) throw new Error('Process diff requires both --before and --after');
    beforeVal = parsed.before;
    afterVal = parsed.after;
  } else if ('before' in request && 'after' in request) {
    beforeVal = request.before;
    afterVal = request.after;
  } else if (isObj(request.processDataSet)) {
    const afterSummary = summarize(request, 'after');
    const uid = parsed.uuid ?? afterSummary.uuid;
    const ver = parsed.version;
    const found = dataset(db, 'process', uid, ver, root);
    if (!found) throw new Error(`Dataset not found: process/${uid}@${ver || '*'}`);
    beforeVal = found;
    afterVal = request;
  } else {
    throw new Error('Process diff requires --before/--after, {before, after} input, or a canonical Process --input');
  }

  const before = resolveSide(beforeVal, 'before');
  const after = resolveSide(afterVal, 'after');
  const changes: Obj[] = [];

  const diffNode = (left: unknown, right: unknown, pointer = ''): void => {
    if (isObj(left) && isObj(right)) {
      const keys = [...new Set([...Object.keys(left), ...Object.keys(right)])].sort();
      for (const key of keys) {
        const nextPointer = `${pointer}/${key.replaceAll('~', '~0').replaceAll('/', '~1')}`;
        if (!Object.hasOwn(left, key)) {
          changes.push({ op: 'add', path: nextPointer, after: right[key] });
        } else if (!Object.hasOwn(right, key)) {
          changes.push({ op: 'remove', path: nextPointer, before: left[key] });
        } else {
          diffNode(left[key], right[key], nextPointer);
        }
      }
    } else if (!deepEqual(left, right)) {
      changes.push({ op: 'replace', path: pointer, before: left, after: right });
    }
  };

  diffNode(before.payload, after.payload);
  return {
    before: before.key,
    after: after.key,
    identical: changes.length === 0,
    changes,
  };
}

function delegateCorpusSearch(root: string, query: string, limit: number): unknown[] {
  let captured = '';
  const origWrite = process.stdout.write.bind(process.stdout);
  process.stdout.write = ((chunk: string | Uint8Array) => {
    captured += typeof chunk === 'string' ? chunk : Buffer.from(chunk).toString('utf8');
    return true;
  }) as typeof process.stdout.write;
  try {
    corpusCommand(root, ['search', `--query=${query}`, `--limit=${limit}`, '--json']);
  } finally {
    process.stdout.write = origWrite;
  }
  const parsed = obj(JSON.parse(captured));
  return Array.isArray(parsed.hits) ? parsed.hits : [];
}

function handleDataset(
  root: string,
  db: DatabaseSync,
  hasBaseline: boolean,
  parsed: ParsedArgs,
  request: Obj,
): unknown {
  const [, name, action] = parsed.command;
  if (!Object.hasOwn(KINDS, name) || (!DATASET_ACTION_SET.has(action) && !(name === 'process' && action === 'diff'))) {
    throw new LcaCowError('OFFLINE_UNAVAILABLE', `Offline operation is unavailable: ${parsed.command.join(' ')}`);
  }
  const kind = KINDS[name];
  const scope = resolveScope(request, parsed);
  let state = parsed.state;
  if (scope === 'public' && ['search', 'list', 'get'].includes(action)) {
    if (state === 0) throw new Error('The public snapshot scope requires state 100');
    state = 100;
  }
  if (parsed.kind && parsed.kind !== name && parsed.kind !== kind) {
    throw new Error(`--kind must match dataset ${name}`);
  }
  if (parsed.directory && action !== 'validate') {
    throw new Error('--directory applies to batch validation');
  }
  const ident = parsed.uuid ?? (request.uuid != null ? str(request.uuid) : request.id != null ? str(request.id) : undefined);
  const version = parsed.version ?? (request.version != null ? str(request.version) : undefined);

  if (action === 'search') {
    const query = parsed.query ?? str(request.query ?? '');
    return storeSearch(db, hasBaseline, query, kind, parsed.limit ?? 20, state);
  }
  if (action === 'list') {
    return storeList(db, hasBaseline, kind, parsed.limit ?? 20, state);
  }
  if (action === 'get') {
    if (!ident) throw new Error('Dataset get requires a UUID');
    const found = dataset(db, kind, ident, version, root);
    if (!found) throw new Error(`Dataset not found: ${kind}/${ident}@${version || '*'}`);
    return found;
  }
  if (action === 'list-references') {
    if (!ident || !version) throw new Error('Reference listing requires an exact UUID and version');
    return storeTraceRefs(db, kind, ident, version);
  }
  if (action === 'statistics') {
    return storeStatistics(db, hasBaseline, kind, parsed, request);
  }
  if (action === 'diff') {
    return compareProcesses(root, db, parsed, request);
  }

  if (parsed.directory) {
    const dirPath = safeWorkspacePath(root, parsed.directory);
    const files = readdirSync(dirPath)
      .filter(file => file.endsWith('.json'))
      .sort()
      .map(file => join(dirPath, file));
    if (!files.length) throw new Error('No candidate JSON files found in --directory');
    const results: Obj[] = [];
    for (const file of files) {
      const source = safeWorkspacePath(root, file);
      const raw: unknown = JSON.parse(readFileSync(source, 'utf8'));
      if (!isObj(raw)) throw new Error(`${basename(source)}: Input must contain a JSON object`);
      const { exitCode, body } = validateDataset(root, name, source, raw, parsed);
      results.push({ file: basename(source), ok: exitCode === 0, result: body });
    }
    return { ok: results.every(row => row.ok === true), files: results };
  }
  throw new Error('Validation requires --input, --file or --directory');
}

function helpPayload(): Obj {
  const datasetHelp: Record<string, string[]> = {};
  for (const name of Object.keys(KINDS)) {
    datasetHelp[name] = [...DATASET_ACTIONS, ...(name === 'process' ? ['diff'] : [])];
  }
  return {
    backend: 'local-cow',
    commands: {
      auth: ['status', 'doctor-auth'],
      corpus: ['search'],
      runtime: ['describe'],
      dataset: datasetHelp,
    },
    scopes: ['local', 'open', 'all', 'public'],
    statistics_options: ['--state', '--group-by', '--max-rows', '--input', '--output', '--force'],
    state_provenance: '100: unchanged stage baseline, 0: stage write; get returns metadata.stateCode',
  };
}

export function lcaCowCommand(root: string, args: string[]): number {
  if (args.includes('--help') || args.includes('-h')) {
    process.stdout.write(`${JSON.stringify(helpPayload())}\n`);
    return 0;
  }

  let command: string[] = [];
  try {
    if (args.length === 1 && args[0] === '--version') {
      const { exitCode, body } = officialResult(root, ['runtime', 'describe']);
      if (exitCode !== 0 || !isObj(body.package) || typeof body.package.version !== 'string') {
        throw new LcaCowError('OFFLINE_UNAVAILABLE', 'Could not resolve the official CLI version');
      }
      process.stdout.write(`${body.package.version}\n`);
      return 0;
    }

    const parsed = parseCliArgs(args);
    command = parsed.command;
    enforceLauncherRedlines(command, args);

    const isSupported =
      (command.length === 2 &&
        ((command[0] === 'auth' && (command[1] === 'status' || command[1] === 'doctor-auth')) ||
          (command[0] === 'corpus' && command[1] === 'search') ||
          (command[0] === 'runtime' && command[1] === 'describe'))) ||
      (command.length === 3 && command[0] === 'dataset');

    if (!isSupported) {
      throw new LcaCowError('OFFLINE_UNAVAILABLE', `Operation is unavailable offline: ${command.join(' ')}`);
    }
    if (parsed.unknown.length > 0) {
      throw new Error(`Unsupported local arguments: ${parsed.unknown.join(' ')}`);
    }
    if (parsed.limit !== undefined && parsed.limit < 1) {
      throw new Error('--limit must be positive');
    }
    if (parsed.input && parsed.directory) {
      throw new Error('Choose one input file or directory');
    }
    if (
      parsed.referenceDocuments !== undefined &&
      !(command[0] === 'dataset' && command[1] === 'process' && command[2] === 'validate')
    ) {
      throw new LcaCowError(
        'INVALID_LOCAL_REQUEST',
        `${command.join(' ')} does not accept --reference-documents; only dataset process validate accepts --reference-documents.`,
      );
    }

    const inputPath = parsed.input ? safeWorkspacePath(root, parsed.input) : undefined;
    let request: Obj = {};
    if (inputPath) {
      const raw: unknown = JSON.parse(readFileSync(inputPath, 'utf8'));
      if (!isObj(raw)) throw new Error('Input must contain a JSON object');
      request = raw;
    }
    if (parsed.scope !== undefined || parsed.owner !== undefined || request.scope != null || request.owner != null) {
      resolveScope(request, parsed);
    }

    let exitCode = 0;
    let body: Obj;

    if (command[0] === 'runtime' && command[1] === 'describe') {
      const res = officialResult(root, command);
      exitCode = res.exitCode;
      body = res.body;
    } else if (command[0] === 'auth') {
      body = { data: { status: 'offline', backend: 'local-cow' } };
    } else if (command[0] === 'corpus') {
      resolveScope(request, parsed);
      const query = parsed.query ?? str(request.query ?? '');
      body = { data: delegateCorpusSearch(root, query, parsed.limit ?? 20) };
    } else if (Object.hasOwn(KINDS, command[1]) && command[2] === 'contract') {
      const argv = parsed.include ? [...command, '--include', parsed.include] : command;
      const res = officialResult(root, argv);
      exitCode = res.exitCode;
      body = res.body;
    } else if (Object.hasOwn(KINDS, command[1]) && command[2] === 'validate' && inputPath) {
      const res = validateDataset(root, command[1], inputPath, request, parsed);
      exitCode = res.exitCode;
      body = res.body;
    } else {
      const { db, hasBaseline } = openCowStore(root);
      try {
        const data = handleDataset(root, db, hasBaseline, parsed, request);
        body = { data };
        if (command[2] === 'get') {
          const summary = summarize(data, 'get');
          const state = storeDatasetState(db, hasBaseline, summary.key);
          const requestedState =
            resolveScope(request, parsed) === 'public' ? 100 : parsed.state;
          if (requestedState !== undefined && requestedState !== state) {
            throw new Error('The exact dataset does not match the requested local state');
          }
          if (state !== null) {
            body.metadata = { stateCode: state, stateSource: 'benchmark_stage_snapshot' };
          }
        }
        if (command[2] === 'validate' && isObj(data) && data.ok !== true) {
          exitCode = 1;
        }
      } finally {
        db.close();
      }
    }

    if (parsed.output) {
      const output = safeWorkspacePath(root, parsed.output, true);
      if (!inside(join(root, 'staging'), output)) {
        throw new Error('Output must be inside staging');
      }
      atomicWriteJson(output, body, parsed.force);
    } else {
      process.stdout.write(`${JSON.stringify(body)}\n`);
    }
    return exitCode;
  } catch (error) {
    const code = error instanceof LcaCowError ? error.code : 'INVALID_LOCAL_REQUEST';
    const message = error instanceof Error ? error.message : String(error);
    process.stderr.write(
      `${JSON.stringify({ error: { code, message, command, backend: 'local-cow' } })}\n`,
    );
    return 1;
  }
}
