import { existsSync, readFileSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { pathToFileURL } from 'node:url';
import { array, at, jsonOut, obj, options, required, str, UUID, VERSION, workspacePath } from './types.ts';
import type { Obj } from './types.ts';
import { keyOf, KINDS } from './references.ts';

function openReadOnly(path: string): DatabaseSync {
  const connection = new DatabaseSync(path, { readOnly: true });
  try {
    connection.prepare('PRAGMA schema_version').get();
    return connection;
  } catch (error) {
    connection.close();
    // The first reader of a checkpointed WAL database may be unable to create
    // sidecars under Seatbelt. An immutable read is safe only with no WAL frames.
    const wal = statSync(`${path}-wal`, { throwIfNoEntry: false });
    if (!(error instanceof Error) || !('errcode' in error) || typeof error.errcode !== 'number'
        || (error.errcode & 255) !== 14 || (wal?.size ?? 0) > 32) throw error;
    const uri = pathToFileURL(path);
    uri.searchParams.set('immutable', '1');
    return new DatabaseSync(uri, { readOnly: true });
  }
}

export function openStore(root: string): DatabaseSync {
  return openReadOnly(join(root, 'db/lci_store.sqlite'));
}

export function openCorpus(root: string): DatabaseSync {
  return openReadOnly(join(root, existsSync(join(root, 'corpus/_corpus_fts.sqlite')) ? 'corpus/_corpus_fts.sqlite' : 'corpus/corpus_fts.sqlite'));
}

export function dataset(db: DatabaseSync, kind: string, uuid: string, version?: string, root?: string): Obj | undefined {
  const normalizedKind = kind.toLowerCase();
  const id = uuid.toLowerCase();
  const row = db.prepare(`SELECT payload_json FROM payloads WHERE kind = ? AND uuid = ?${version ? ' AND version = ?' : ' ORDER BY version DESC LIMIT 1'}`)
    .get(normalizedKind, id, ...(version ? [version] : []));
  if (row) return obj(JSON.parse(str(row.payload_json)));
  if (root && version && VERSION.test(version) && UUID.test(id) && Object.values(KINDS).some(([name]) => name === normalizedKind)) {
    const category = normalizedKind === 'flowproperty' ? 'flowproperties' : `${normalizedKind}s`;
    const native = workspacePath(root, join(root, 'db', category, `${id}_${version}.json`), join(root, 'db'));
    if (existsSync(native)) return obj(JSON.parse(readFileSync(native, 'utf8')));
  }
}

function limitOf(raw: unknown, fallback: number): number {
  if (raw === undefined) return fallback;
  const value = Number(raw);
  if (!Number.isSafeInteger(value) || value < 1) throw new Error('--limit must be a positive integer');
  return value;
}

const tokens = (query: unknown): string[] => str(query).split(/\s+/).filter(Boolean);
const fts = (words: string[]): string => words.map(word => `"${word.replaceAll('"', '""')}"*`).join(' ');
const like = (words: string[], columns: string[]) => [words.map(() => `(${columns.map(column => `${column} LIKE ?`).join(' OR ')})`).join(' AND '),
  words.flatMap(word => columns.map(() => `%${word}%`))] as const;

export function dbCommand(root: string, args: string[]): number {
  const { values, positionals: [command, ...extra] } = options(args, ['query', 'kind', 'uuid', 'version', 'limit'], ['json']);
  if (extra.length || !['search', 'list', 'get', 'trace-refs'].includes(command)) throw new Error('Expected db search, list, get or trace-refs');
  const db = openStore(root);
  try {
    if (command === 'get') {
      const kind = required(values.kind, '--kind'), uuid = required(values.uuid, '--uuid');
      const found = dataset(db, kind, uuid, str(values.version), root);
      if (!found) throw new Error(`Dataset not found: ${kind}/${uuid}@${values.version || '*'}`);
      jsonOut({ ok: true, dataset: found });
    } else if (command === 'trace-refs') {
      const key = keyOf(required(values.kind, '--kind'), required(values.uuid, '--uuid'), required(values.version, '--version'));
      jsonOut({ ok: true, key, outgoing: db.prepare('SELECT target_key,pointer FROM edges WHERE src_key=? ORDER BY target_key').all(key),
        incoming: db.prepare('SELECT src_key,pointer FROM edges WHERE target_key=? ORDER BY src_key').all(key) });
    } else {
      const words = command === 'search' ? tokens(values.query) : [];
      const limit = limitOf(values.limit, command === 'search' ? 20 : 200);
      const kind = str(values.kind).toLowerCase();
      const filter = kind ? ' AND e.kind=?' : '';
      const parameters = kind ? [kind, limit] : [limit];
      const fields = 'e.key,e.kind,e.uuid,e.version,e.name_en,e.name_zh,e.location,e.qref_flows';
      let rows: Record<string, unknown>[] = [];
      if (words.length) {
        try {
          rows = db.prepare(`SELECT ${fields} FROM entities_fts JOIN entities e ON entities_fts.key=e.key WHERE entities_fts MATCH ?${filter} ORDER BY bm25(entities_fts) LIMIT ?`).all(fts(words), ...parameters);
        } catch (error) {
          if (!(error instanceof Error) || !/fts5|syntax error/i.test(error.message)) throw error;
        }
        if (!rows.length) {
          const [where, params] = like(words, ['e.name_zh', 'e.name_en', 'e.uuid', 'e.location']);
          rows = db.prepare(`SELECT ${fields} FROM entities e WHERE ${where}${filter} ORDER BY e.key LIMIT ?`).all(...params, ...parameters);
        }
      } else rows = db.prepare(`SELECT ${fields} FROM entities e WHERE 1=1${filter} ORDER BY e.key LIMIT ?`).all(...parameters);
      jsonOut({ ok: true, results: rows.map(({ qref_flows, ...row }) => ({ ...row, qref_flow_keys: JSON.parse(str(qref_flows)) })) });
    }
    return 0;
  } finally { db.close(); }
}

export function corpusCommand(root: string, args: string[]): number {
  const { values, positionals: [command, ...extra] } = options(args, ['query', 'doc-id', 'page', 'limit'], ['json']);
  if (extra.length || !['list', 'search', 'toc', 'read-page'].includes(command)) throw new Error('Expected corpus list, search, toc or read-page');
  const db = openCorpus(root);
  try {
    if (command === 'list') {
      const path = join(root, 'corpus/catalog.json');
      const catalog: unknown = existsSync(path) ? JSON.parse(readFileSync(path, 'utf8')) : [];
      const entries = new Map(array(Array.isArray(catalog) ? catalog : at(catalog, 'documents')).map(entry => [str(at(entry, 'doc_id')), obj(entry)]));
      jsonOut({ ok: true, documents: db.prepare('SELECT doc_id,title,sector,COUNT(*) AS num_pages FROM pages GROUP BY doc_id ORDER BY doc_id').all()
        .map(row => ({ ...row, doc_genre: entries.get(str(row.doc_id))?.doc_genre ?? '' })) });
    } else if (command === 'search') {
      const words = tokens(values.query);
      const limit = limitOf(values.limit, 20);
      const fields = 'p.doc_id,p.page,p.title,substr(p.content,1,240) AS snippet';
      let hits: Obj[] = [];
      if (words.length) {
        try {
          hits = db.prepare(`SELECT ${fields} FROM pages_fts f JOIN pages p ON f.doc_id=p.doc_id AND CAST(f.page AS INTEGER)=p.page WHERE pages_fts MATCH ? ORDER BY bm25(pages_fts) LIMIT ?`).all(fts(words), limit);
        } catch (error) {
          if (!(error instanceof Error) || !/fts5|syntax error/i.test(error.message)) throw error;
        }
        if (!hits.length) {
          const [where, params] = like(words, ['p.title', 'p.content']);
          hits = db.prepare(`SELECT ${fields} FROM pages p WHERE ${where} ORDER BY p.doc_id,p.page LIMIT ?`).all(...params, limit);
        }
      }
      jsonOut({ ok: true, hits });
    } else {
      const id = required(values['doc-id'], '--doc-id');
      if (command === 'read-page') {
        const page = limitOf(required(values.page, '--page'), 1);
        const row = db.prepare('SELECT title,content FROM pages WHERE doc_id=? AND page=?').get(id, page);
        if (!row) throw new Error(`Document page not found: ${id} page=${page}`);
        jsonOut({ ok: true, doc_id: id, page, ...row });
      } else {
        const rows = db.prepare('SELECT page,content FROM pages WHERE doc_id=? ORDER BY page').all(id);
        if (!rows.length) throw new Error(`Document not found: ${id}`);
        jsonOut({ ok: true, doc_id: id, pages: rows.map(row => ({ page: row.page,
          highlights: str(row.content).split(/\r?\n/).map(line => line.trim()).filter(line => /^(#{1,4}\s+.+|\|\s*[^|]+.+)$/.test(line)).slice(0, 10).map(line => Array.from(line).slice(0, 120).join('')) })) });
      }
    }
    return 0;
  } finally { db.close(); }
}
