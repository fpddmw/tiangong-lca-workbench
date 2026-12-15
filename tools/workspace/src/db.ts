import { existsSync, lstatSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { pathToFileURL } from 'node:url';
import { deepEqual } from './schema_validator.ts';
import {
  asObj,
  emitOutput,
  entityKey,
  escapePointerToken,
  extractDatasetSummary,
  isDatasetKind,
  isObj,
  KIND_TO_CATEGORY,
  lower,
  parseOptions,
  parsePositiveInt,
  requireOpt,
  str,
  stripPlatformFields,
  toPosixRelPath,
  UUID_RE,
  VERSION_RE,
  workspacePath,
} from './types.ts';
import type { Obj } from './types.ts';

export type PointerChange = {
  op: 'add' | 'remove' | 'replace';
  path: string;
  before?: unknown;
  after?: unknown;
};

export type DiffEntry = {
  key: string;
  kind: string;
  uuid: string;
  version: string;
  file: string;
  status: 'created' | 'modified' | 'unchanged';
  baseline_key: string | null;
  version_bump: boolean;
  change_count: number;
  changes: PointerChange[];
};

export function openSqliteReadOnly(dbPath: string): DatabaseSync {
  if (!existsSync(dbPath)) {
    throw new Error(`SQLite database not found: ${dbPath}`);
  }
  const conn = new DatabaseSync(dbPath, { readOnly: true });
  try {
    conn.prepare('PRAGMA schema_version').get();
    return conn;
  } catch (error) {
    conn.close();
    const wal = statSync(`${dbPath}-wal`, { throwIfNoEntry: false });
    if (
      !(error instanceof Error) ||
      !('errcode' in error) ||
      typeof (error as { errcode?: unknown }).errcode !== 'number' ||
      (((error as { errcode: number }).errcode & 255) !== 14) ||
      (wal?.size ?? 0) > 32
    ) {
      throw error;
    }
    const uri = pathToFileURL(dbPath);
    uri.searchParams.set('immutable', '1');
    return new DatabaseSync(uri, { readOnly: true });
  }
}

export function openStoreReadOnly(root: string): DatabaseSync {
  return openSqliteReadOnly(join(root, 'db', 'lci_store.sqlite'));
}

export function getDatasetFromStore(
  db: DatabaseSync,
  kind: string,
  uuid: string,
  version?: string,
  root?: string,
): { payload: Obj; version: string } | undefined {
  const normKind = lower(kind);
  const normUuid = lower(uuid);
  const normVer = version ? version.trim() : '';
  const row = normVer
    ? db
        .prepare('SELECT version, payload_json FROM payloads WHERE kind = ? AND uuid = ? AND version = ?')
        .get(normKind, normUuid, normVer)
    : db
        .prepare(
          'SELECT version, payload_json FROM payloads WHERE kind = ? AND uuid = ? ORDER BY version DESC LIMIT 1',
        )
        .get(normKind, normUuid);
  if (row) {
    return {
      version: str(row.version),
      payload: asObj(JSON.parse(str(row.payload_json))),
    };
  }
  if (root && normVer && VERSION_RE.test(normVer) && UUID_RE.test(normUuid) && isDatasetKind(normKind)) {
    const category = KIND_TO_CATEGORY[normKind];
    const nativePath = workspacePath(root, join('db', category, `${normUuid}_${normVer}.json`), join(root, 'db'));
    if (existsSync(nativePath) && lstatSync(nativePath).isFile()) {
      return {
        version: normVer,
        payload: asObj(JSON.parse(readFileSync(nativePath, 'utf8'))),
      };
    }
  }
  return undefined;
}

export function jsonPointerDiff(before: unknown, after: unknown, basePath = ''): PointerChange[] {
  const changes: PointerChange[] = [];

  function walk(prev: unknown, next: unknown, pointer: string): void {
    if (deepEqual(prev, next)) return;

    if (isObj(prev) && isObj(next)) {
      const keys = Array.from(new Set([...Object.keys(prev), ...Object.keys(next)])).sort();
      for (const key of keys) {
        const childPtr = `${pointer}/${escapePointerToken(key)}`;
        const inPrev = Object.hasOwn(prev, key);
        const inNext = Object.hasOwn(next, key);
        if (!inPrev && inNext) {
          changes.push({ op: 'add', path: childPtr, after: next[key] });
        } else if (inPrev && !inNext) {
          changes.push({ op: 'remove', path: childPtr, before: prev[key] });
        } else {
          walk(prev[key], next[key], childPtr);
        }
      }
      return;
    }

    if (Array.isArray(prev) && Array.isArray(next)) {
      const shared = Math.min(prev.length, next.length);
      for (let i = 0; i < shared; i++) {
        walk(prev[i], next[i], `${pointer}/${i}`);
      }
      for (let i = shared; i < next.length; i++) {
        changes.push({ op: 'add', path: `${pointer}/${i}`, after: next[i] });
      }
      for (let i = shared; i < prev.length; i++) {
        changes.push({ op: 'remove', path: `${pointer}/${i}`, before: prev[i] });
      }
      return;
    }

    changes.push({
      op: 'replace',
      path: pointer || '/',
      before: prev,
      after: next,
    });
  }

  walk(before, after, basePath);
  return changes;
}

function tokenize(query: string): string[] {
  return query.trim().split(/\s+/).filter(Boolean);
}

function toFtsExpr(words: string[]): string {
  return words.map((word) => `"${word.replaceAll('"', '""')}"*`).join(' ');
}

function buildLikeClause(words: string[], columns: string[]): [string, string[]] {
  const where = words
    .map(() => `(${columns.map((col) => `${col} LIKE ?`).join(' OR ')})`)
    .join(' AND ');
  const params = words.flatMap((word) => columns.map(() => `%${word}%`));
  return [where, params];
}

function collectJsonFiles(root: string, dirPath: string): string[] {
  const safeDir = workspacePath(root, dirPath);
  if (!existsSync(safeDir)) return [];
  if (!lstatSync(safeDir).isDirectory()) {
    throw new Error(`Expected a directory: ${dirPath}`);
  }
  const files: string[] = [];
  for (const entry of readdirSync(safeDir, { recursive: true, withFileTypes: true })) {
    if (!entry.name.endsWith('.json') || entry.isDirectory()) continue;
    const full = join(entry.parentPath, entry.name);
    const verified = workspacePath(root, full, safeDir);
    if (!lstatSync(verified).isFile()) {
      throw new Error(`Candidate must be a regular file inside workspace: ${toPosixRelPath(root, full)}`);
    }
    files.push(verified);
  }
  return files.sort();
}

export function computeDbDiff(
  root: string,
  opts: { staging?: string; input?: string },
): {
  ok: true;
  created: string[];
  modified: string[];
  unchanged: string[];
  entries: DiffEntry[];
} {
  if (opts.staging && opts.input) {
    throw new Error('Specify either --staging or --input, not both');
  }
  let candidateFiles: string[];
  if (opts.input) {
    const file = workspacePath(root, opts.input);
    if (!existsSync(file) || !lstatSync(file).isFile()) {
      throw new Error(`Candidate file not found: ${opts.input}`);
    }
    candidateFiles = [file];
  } else {
    const targetDir = opts.staging ?? join(root, 'staging');
    candidateFiles = existsSync(targetDir) ? collectJsonFiles(root, targetDir) : [];
  }

  const db = openStoreReadOnly(root);
  try {
    const created: string[] = [];
    const modified: string[] = [];
    const unchanged: string[] = [];
    const entries: DiffEntry[] = [];

    for (const file of candidateFiles) {
      const rel = toPosixRelPath(root, file);
      const raw: unknown = JSON.parse(readFileSync(file, 'utf8'));
      const summary = extractDatasetSummary(stripPlatformFields(raw), rel);
      const exactBaseline = getDatasetFromStore(db, summary.kind, summary.uuid, summary.version, root);
      const latestBaseline = exactBaseline ?? getDatasetFromStore(db, summary.kind, summary.uuid, undefined, root);

      if (!latestBaseline) {
        created.push(summary.key);
        entries.push({
          key: summary.key,
          kind: summary.kind,
          uuid: summary.uuid,
          version: summary.version,
          file: rel,
          status: 'created',
          baseline_key: null,
          version_bump: false,
          change_count: 0,
          changes: [],
        });
      } else {
        const baselineKey = entityKey(summary.kind, summary.uuid, latestBaseline.version);
        const versionBump = latestBaseline.version !== summary.version;
        const changes = jsonPointerDiff(latestBaseline.payload, summary.payload);
        const status: 'modified' | 'unchanged' = !versionBump && changes.length === 0 ? 'unchanged' : 'modified';
        if (status === 'unchanged') unchanged.push(summary.key);
        else modified.push(summary.key);
        entries.push({
          key: summary.key,
          kind: summary.kind,
          uuid: summary.uuid,
          version: summary.version,
          file: rel,
          status,
          baseline_key: baselineKey,
          version_bump: versionBump,
          change_count: changes.length,
          changes,
        });
      }
    }

    return { ok: true, created, modified, unchanged, entries };
  } finally {
    db.close();
  }
}

export function dbCommand(root: string, args: string[]): number {
  const [sub, ...rest] = args;
  if (!sub || !['search', 'list', 'get', 'trace-refs', 'diff'].includes(sub)) {
    throw new Error('Expected: lci-ws db <search|list|get|trace-refs|diff>');
  }

  if (sub === 'diff') {
    const { values, positionals } = parseOptions(rest, ['staging', 'input'], ['json']);
    if (positionals.length > 0) {
      throw new Error(`Unexpected positional arguments for db diff: ${positionals.join(' ')}`);
    }
    const asJson = values.json === true;
    const report = computeDbDiff(root, {
      staging: typeof values.staging === 'string' ? values.staging : undefined,
      input: typeof values.input === 'string' ? values.input : undefined,
    });
    emitOutput(report, asJson, (data) => {
      if (data.entries.length === 0) return 'No candidate datasets found to diff.';
      const lines = [
        `Diff summary: ${data.created.length} created, ${data.modified.length} modified, ${data.unchanged.length} unchanged`,
      ];
      for (const entry of data.entries) {
        const base = entry.baseline_key ? ` (baseline: ${entry.baseline_key})` : '';
        lines.push(`- [${entry.status.toUpperCase()}] ${entry.key} (${entry.file})${base}`);
        for (const ch of entry.changes.slice(0, 20)) {
          lines.push(`    ${ch.op} ${ch.path}`);
        }
        if (entry.changes.length > 20) {
          lines.push(`    ... (${entry.changes.length - 20} more changes)`);
        }
      }
      return lines.join('\n');
    });
    return 0;
  }

  const { values, positionals } = parseOptions(
    rest,
    ['query', 'kind', 'uuid', 'version', 'limit'],
    ['json'],
  );
  if (positionals.length > 0) {
    throw new Error(`Unexpected positional arguments for db ${sub}: ${positionals.join(' ')}`);
  }
  const asJson = values.json === true;
  const db = openStoreReadOnly(root);
  try {
    if (sub === 'get') {
      const kind = lower(requireOpt(values.kind, '--kind'));
      const uuid = lower(requireOpt(values.uuid, '--uuid'));
      const ver = typeof values.version === 'string' && values.version.trim() ? values.version.trim() : undefined;
      const found = getDatasetFromStore(db, kind, uuid, ver, root);
      if (!found) {
        throw new Error(`Dataset not found: ${kind}/${uuid}@${ver ?? '*'}`);
      }
      const key = entityKey(kind, uuid, found.version);
      const out = { ok: true, key, kind, uuid, version: found.version, dataset: found.payload };
      emitOutput(out, asJson, () => JSON.stringify(found.payload, null, 2));
      return 0;
    }

    if (sub === 'trace-refs') {
      const kind = lower(requireOpt(values.kind, '--kind'));
      const uuid = lower(requireOpt(values.uuid, '--uuid'));
      const ver = requireOpt(values.version, '--version');
      const key = entityKey(kind, uuid, ver);
      const outgoing = db
        .prepare('SELECT target_key, pointer FROM edges WHERE src_key = ? ORDER BY target_key, pointer')
        .all(key)
        .map((row) => ({ target_key: str(row.target_key), pointer: str(row.pointer) }));
      const incoming = db
        .prepare('SELECT src_key, pointer FROM edges WHERE target_key = ? ORDER BY src_key, pointer')
        .all(key)
        .map((row) => ({ src_key: str(row.src_key), pointer: str(row.pointer) }));
      const out = { ok: true, key, outgoing, incoming };
      emitOutput(out, asJson, (data) => {
        const lines = [
          `References for ${data.key}: ${data.outgoing.length} outgoing, ${data.incoming.length} incoming`,
        ];
        if (data.outgoing.length) {
          lines.push('Outgoing:');
          for (const e of data.outgoing) lines.push(`  -> ${e.target_key} (${e.pointer})`);
        }
        if (data.incoming.length) {
          lines.push('Incoming:');
          for (const e of data.incoming) lines.push(`  <- ${e.src_key} (${e.pointer})`);
        }
        return lines.join('\n');
      });
      return 0;
    }

    // search or list
    const queryStr = sub === 'search' ? (typeof values.query === 'string' ? values.query : requireOpt(values.query, '--query')) : '';
    const words = sub === 'search' ? tokenize(queryStr) : [];
    const limit = parsePositiveInt(values.limit, sub === 'search' ? 20 : 200, '--limit');
    const kind = typeof values.kind === 'string' && values.kind.trim() ? lower(values.kind) : '';
    if (kind && !isDatasetKind(kind)) {
      throw new Error(`Unknown dataset kind: "${kind}"`);
    }
    const kindFilter = kind ? ' AND e.kind = ?' : '';
    const tailParams = kind ? [kind, limit] : [limit];
    const fields = 'e.key, e.kind, e.uuid, e.version, e.name_en, e.name_zh, e.location, e.qref_flows';

    let rows: Record<string, unknown>[] = [];
    if (words.length > 0) {
      try {
        rows = db
          .prepare(
            `SELECT ${fields} FROM entities_fts JOIN entities e ON entities_fts.key = e.key ` +
              `WHERE entities_fts MATCH ?${kindFilter} ORDER BY bm25(entities_fts) LIMIT ?`,
          )
          .all(toFtsExpr(words), ...tailParams);
      } catch (error) {
        if (!(error instanceof Error) || !/fts5|syntax error|no such column/i.test(error.message)) {
          throw error;
        }
      }
      if (rows.length === 0) {
        const [where, likeParams] = buildLikeClause(words, ['e.name_zh', 'e.name_en', 'e.uuid', 'e.location']);
        rows = db
          .prepare(`SELECT ${fields} FROM entities e WHERE ${where}${kindFilter} ORDER BY e.key LIMIT ?`)
          .all(...likeParams, ...tailParams);
      }
    } else {
      rows = db
        .prepare(`SELECT ${fields} FROM entities e WHERE 1=1${kindFilter} ORDER BY e.key LIMIT ?`)
        .all(...tailParams);
    }

    const results = rows.map((row) => ({
      key: str(row.key),
      kind: str(row.kind),
      uuid: str(row.uuid),
      version: str(row.version),
      name_en: str(row.name_en),
      name_zh: str(row.name_zh),
      location: str(row.location),
      qref_flow_keys: JSON.parse(str(row.qref_flows) || '[]') as string[],
    }));
    const out = {
      ok: true,
      ...(sub === 'search' ? { query: queryStr } : {}),
      kind: kind || null,
      count: results.length,
      results,
    };
    emitOutput(out, asJson, (data) => {
      if (data.results.length === 0) return 'No matching entities.';
      return data.results
        .map((r) => {
          const label = [r.name_en, r.name_zh].filter(Boolean).join(' / ') || '(unnamed)';
          const loc = r.location ? ` [${r.location}]` : '';
          return `${r.key}  ${label}${loc}`;
        })
        .join('\n');
    });
    return 0;
  } finally {
    db.close();
  }
}
