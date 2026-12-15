import { randomBytes } from 'node:crypto';
import {
  closeSync,
  existsSync,
  fsyncSync,
  lstatSync,
  mkdirSync,
  openSync,
  readdirSync,
  readFileSync,
  renameSync,
  rmSync,
  writeSync,
} from 'node:fs';
import { basename, dirname, join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import {
  atomicWriteBytes,
  canonicalJsonBytes,
  DEFAULT_READONLY_CATEGORIES,
  emitOutput,
  extractDatasetSummary,
  KIND_TO_CATEGORY,
  lower,
  parseOptions,
  readBenchMode,
  sha256Bytes,
  sha256File,
  str,
  stripPlatformFields,
  toPosixRelPath,
  workspacePath,
} from './types.ts';
import type { DatasetSummary } from './types.ts';

type TableColumns = Set<string>;

function getTableColumns(db: DatabaseSync, tableName: string): TableColumns {
  const rows = db.prepare(`PRAGMA table_info(${tableName})`).all();
  return new Set(rows.map((r) => str(r.name)));
}

function upsertRecordSql(
  db: DatabaseSync,
  rec: DatasetSummary,
  relPath: string,
  payloadBytes: Buffer,
  payloadSha: string,
  entityCols: TableColumns,
  payloadCols: TableColumns,
  ftsCols: TableColumns,
): void {
  const payloadJson = payloadBytes.toString('utf8');
  const qrefJson = JSON.stringify(rec.qref_flow_keys);

  if (entityCols.has('payload_sha256') && entityCols.has('rel_path')) {
    db.prepare(
      'INSERT OR REPLACE INTO entities (key, kind, uuid, version, name_en, name_zh, location, qref_flows, payload_sha256, rel_path) ' +
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
    ).run(
      rec.key,
      rec.kind,
      rec.uuid,
      rec.version,
      rec.name_en,
      rec.name_zh,
      rec.location,
      qrefJson,
      payloadSha,
      relPath,
    );
  } else {
    db.prepare(
      'INSERT OR REPLACE INTO entities (key, kind, uuid, version, name_en, name_zh, location, qref_flows) ' +
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
    ).run(
      rec.key,
      rec.kind,
      rec.uuid,
      rec.version,
      rec.name_en,
      rec.name_zh,
      rec.location,
      qrefJson,
    );
  }

  if (payloadCols.has('sha256')) {
    db.prepare(
      'INSERT OR REPLACE INTO payloads (key, kind, uuid, version, sha256, payload_json) ' +
        'VALUES (?, ?, ?, ?, ?, ?)',
    ).run(rec.key, rec.kind, rec.uuid, rec.version, payloadSha, payloadJson);
  } else {
    db.prepare(
      'INSERT OR REPLACE INTO payloads (key, kind, uuid, version, payload_json) ' +
        'VALUES (?, ?, ?, ?, ?)',
    ).run(rec.key, rec.kind, rec.uuid, rec.version, payloadJson);
  }

  db.prepare('DELETE FROM edges WHERE src_key = ?').run(rec.key);
  const insertEdge = db.prepare('INSERT INTO edges (src_key, target_key, pointer) VALUES (?, ?, ?)');
  for (const edge of rec.outgoing_refs) {
    insertEdge.run(rec.key, edge.target_key, edge.pointer);
  }

  db.prepare('DELETE FROM entities_fts WHERE key = ?').run(rec.key);
  if (ftsCols.has('text') && ftsCols.has('kind')) {
    const searchBlob = [rec.uuid, rec.name_en, rec.name_zh, rec.location, rec.comment]
      .filter(Boolean)
      .join(' ');
    db.prepare('INSERT INTO entities_fts (key, kind, text) VALUES (?, ?, ?)').run(
      rec.key,
      rec.kind,
      searchBlob,
    );
  } else if (ftsCols.has('name_en') && ftsCols.has('name_zh')) {
    db.prepare('INSERT INTO entities_fts (key, name_en, name_zh) VALUES (?, ?, ?)').run(
      rec.key,
      rec.name_en,
      rec.name_zh,
    );
  }
}

function writeTempFileSync(destPath: string, data: Buffer): string {
  mkdirSync(dirname(destPath), { recursive: true });
  const suffix = randomBytes(4).toString('hex');
  const tmpPath = join(dirname(destPath), `.${basename(destPath)}.${process.pid}.${suffix}.commit.tmp`);
  let fd: number | null = null;
  try {
    fd = openSync(tmpPath, 'wx', 0o644);
    writeSync(fd, data, 0, data.length);
    fsyncSync(fd);
    closeSync(fd);
    fd = null;
    return tmpPath;
  } catch (error) {
    if (fd !== null) {
      try {
        closeSync(fd);
      } catch {
        // ignore
      }
    }
    if (existsSync(tmpPath)) {
      try {
        rmSync(tmpPath, { force: true });
      } catch {
        // ignore
      }
    }
    throw error;
  }
}

export type CommitResult =
  | {
      ok: true;
      committed: true;
      changeset_sha256: string;
      committed_keys: string[];
      receipt_path: string;
      committed_at_utc: string;
    }
  | {
      ok: false;
      committed: false;
      code: string;
      message: string;
      detail?: unknown;
    };

export function commitStaged(
  root: string,
  opts: { simulateFailureAfterSql?: boolean } = {},
): CommitResult {
  const mode = readBenchMode(root);
  if (mode.gated_writes === true) {
    return {
      ok: false,
      committed: false,
      code: 'gated_writes_enabled',
      message:
        'Direct commit into db/ is disabled when gated_writes=true in .bench_mode.json.',
    };
  }

  const readonlyCategories = new Set<string>(DEFAULT_READONLY_CATEGORIES);
  if (Array.isArray(mode.readonly_categories)) {
    for (const c of mode.readonly_categories) {
      const norm = lower(c);
      if (norm) readonlyCategories.add(norm);
    }
  }

  const dbDir = join(root, 'db');
  const dbPath = join(dbDir, 'lci_store.sqlite');
  if (!existsSync(dbPath) || !lstatSync(dbPath).isFile()) {
    return {
      ok: false,
      committed: false,
      code: 'missing_store_db',
      message: 'Workspace SQLite store db/lci_store.sqlite not found.',
    };
  }

  const stagingDir = join(root, 'staging');
  if (!existsSync(stagingDir) || !lstatSync(stagingDir).isDirectory()) {
    return {
      ok: false,
      committed: false,
      code: 'nothing_staged',
      message: 'No staged JSON datasets found in staging/.',
    };
  }

  const stagedFiles: string[] = [];
  for (const entry of readdirSync(stagingDir, { recursive: true, withFileTypes: true })) {
    if (!entry.name.endsWith('.json') || entry.isDirectory()) continue;
    const full = join(entry.parentPath, entry.name);
    const safe = workspacePath(root, full, stagingDir);
    if (!lstatSync(safe).isFile()) {
      return {
        ok: false,
        committed: false,
        code: 'invalid_staged_file',
        message: `Staged candidate must be a regular file inside staging/: ${toPosixRelPath(root, full)}`,
      };
    }
    stagedFiles.push(safe);
  }
  stagedFiles.sort();

  if (stagedFiles.length === 0) {
    return {
      ok: false,
      committed: false,
      code: 'nothing_staged',
      message: 'No staged JSON datasets found in staging/.',
    };
  }

  const summaries: DatasetSummary[] = [];
  const seenKeys = new Map<string, string>();
  for (const file of stagedFiles) {
    const rel = toPosixRelPath(root, file);
    let summary: DatasetSummary;
    try {
      const parsed: unknown = JSON.parse(readFileSync(file, 'utf8'));
      summary = extractDatasetSummary(stripPlatformFields(parsed), rel);
    } catch (error) {
      return {
        ok: false,
        committed: false,
        code: 'invalid_staged_dataset',
        message: `Invalid staged dataset "${rel}": ${error instanceof Error ? error.message : String(error)}`,
      };
    }
    const prev = seenKeys.get(summary.key);
    if (prev) {
      return {
        ok: false,
        committed: false,
        code: 'duplicate_entity_key',
        message: `Duplicate staged dataset identity "${summary.key}" at "${rel}" and "${prev}".`,
      };
    }
    seenKeys.set(summary.key, rel);

    const category = KIND_TO_CATEGORY[summary.kind];
    if (readonlyCategories.has(category)) {
      return {
        ok: false,
        committed: false,
        code: 'readonly_category_violation',
        message: `Cannot commit dataset "${summary.key}" into readonly category "${category}".`,
        detail: { key: summary.key, category },
      };
    }
    summaries.push(summary);
  }
  summaries.sort((a, b) => a.key.localeCompare(b.key));

  const manifestPath = join(root, 'submission_manifest.json');
  let manifestDoc: unknown = null;
  if (existsSync(manifestPath) && lstatSync(manifestPath).isFile()) {
    try {
      manifestDoc = JSON.parse(readFileSync(manifestPath, 'utf8'));
    } catch {
      manifestDoc = null;
    }
  }

  const bundle = {
    staged: summaries.map((s) => ({ rel_path: s.key, payload: s.payload })),
    manifest: manifestDoc,
  };
  const changesetSha256 = sha256Bytes(canonicalJsonBytes(bundle));
  const committedAtUtc = new Date().toISOString();
  const committedAtEpoch = Math.round(Date.now() / 100) / 10;

  const receiptRelPath = `receipts/commit-${changesetSha256}.json`;
  const receiptPath = workspacePath(root, receiptRelPath);

  const db = new DatabaseSync(dbPath);
  const backups: { dest: string; prevBytes: Buffer | null }[] = [];
  const tempSwaps: { dest: string; tmp: string; expectedSha: string; key: string }[] = [];
  let inTransaction = false;

  try {
    const entityCols = getTableColumns(db, 'entities');
    const payloadCols = getTableColumns(db, 'payloads');
    const ftsCols = getTableColumns(db, 'entities_fts');

    db.exec('BEGIN IMMEDIATE');
    inTransaction = true;

    // Protect existing committed (kind, uuid, version) entries against mutation
    const selectPayloadStmt = db.prepare('SELECT payload_json FROM payloads WHERE key = ?');
    const selectEntityStmt = entityCols.has('payload_sha256')
      ? db.prepare('SELECT payload_sha256 FROM entities WHERE key = ?')
      : db.prepare('SELECT key FROM entities WHERE key = ?');

    const preparedRecs: {
      rec: DatasetSummary;
      relPath: string;
      dest: string;
      payloadBytes: Buffer;
      payloadSha: string;
      identicalCommitted: boolean;
    }[] = [];

    for (const rec of summaries) {
      const category = KIND_TO_CATEGORY[rec.kind];
      const relPath = `${category}/${rec.uuid}_${rec.version}.json`;
      const dest = workspacePath(root, join('db', relPath), dbDir);
      const payloadBytes = canonicalJsonBytes(rec.payload);
      const payloadSha = sha256Bytes(payloadBytes);

      const existingPayloadRow = selectPayloadStmt.get(rec.key);
      const existingEntityRow = existingPayloadRow ? undefined : selectEntityStmt.get(rec.key);
      const hasNativeFile = !existingPayloadRow && !existingEntityRow && existsSync(dest) && lstatSync(dest).isFile();

      let identicalCommitted = false;
      if (existingPayloadRow || existingEntityRow || hasNativeFile) {
        let differs = true;
        let existingSha: string | undefined;
        if (existingPayloadRow) {
          const existingObj = stripPlatformFields(JSON.parse(str(existingPayloadRow.payload_json)));
          const existingBytes = canonicalJsonBytes(existingObj);
          existingSha = sha256Bytes(existingBytes);
          differs = !existingBytes.equals(payloadBytes);
        } else if (hasNativeFile) {
          const existingObj = stripPlatformFields(JSON.parse(readFileSync(dest, 'utf8')));
          const existingBytes = canonicalJsonBytes(existingObj);
          existingSha = sha256Bytes(existingBytes);
          differs = !existingBytes.equals(payloadBytes);
        } else if (existingEntityRow && entityCols.has('payload_sha256')) {
          existingSha = str(existingEntityRow.payload_sha256);
          differs = existingSha !== payloadSha;
        }
        if (differs) {
          db.exec('ROLLBACK');
          inTransaction = false;
          return {
            ok: false,
            committed: false,
            code: 'COMMITTED_VERSION_COLLISION',
            message: `Committed version is immutable: "${rec.key}" already exists in db/lci_store.sqlite with different payload bytes. Bump dataSetVersion when revising an existing dataset.`,
            detail: {
              key: rec.key,
              ...(existingSha ? { existing_sha256: existingSha } : {}),
              candidate_sha256: payloadSha,
            },
          };
        }
        identicalCommitted = true;
      }

      preparedRecs.push({ rec, relPath, dest, payloadBytes, payloadSha, identicalCommitted });
    }

    const committedKeys: string[] = [];
    for (const item of preparedRecs) {
      committedKeys.push(item.rec.key);
      if (item.identicalCommitted) {
        // Leave existing committed row and native file untouched when bytes are identical
        continue;
      }

      upsertRecordSql(
        db,
        item.rec,
        item.relPath,
        item.payloadBytes,
        item.payloadSha,
        entityCols,
        payloadCols,
        ftsCols,
      );

      const prevBytes = existsSync(item.dest) && lstatSync(item.dest).isFile() ? readFileSync(item.dest) : null;
      backups.push({ dest: item.dest, prevBytes });
      const tmp = writeTempFileSync(item.dest, item.payloadBytes);
      tempSwaps.push({ dest: item.dest, tmp, expectedSha: item.payloadSha, key: item.rec.key });
    }

    if (opts.simulateFailureAfterSql) {
      throw new Error('Simulated commit failure after SQLite update');
    }

    for (const swap of tempSwaps) {
      renameSync(swap.tmp, swap.dest);
    }

    // Verify transactional readback of written JSON files against indexed SHA-256
    for (const swap of tempSwaps) {
      const actualSha = sha256File(swap.dest);
      if (actualSha !== swap.expectedSha) {
        throw new Error(`Native JSON failed transactional readback for ${swap.key}`);
      }
    }

    const receiptEntry = {
      schema: 'lci-ws.commit-receipt.v1',
      committed: true,
      committed_at_utc: committedAtUtc,
      committed_at_epoch: committedAtEpoch,
      changeset_sha256: changesetSha256,
      committed_keys: committedKeys,
    };
    const receiptBytes = canonicalJsonBytes(receiptEntry);
    const prevReceipt = existsSync(receiptPath) && lstatSync(receiptPath).isFile() ? readFileSync(receiptPath) : null;
    backups.push({ dest: receiptPath, prevBytes: prevReceipt });
    atomicWriteBytes(receiptPath, receiptBytes);

    db.exec('COMMIT');
    inTransaction = false;

    // Clean staging/ only after durable SQLite + disk commit
    rmSync(stagingDir, { recursive: true, force: true });
    mkdirSync(stagingDir, { recursive: true });

    return {
      ok: true,
      committed: true,
      changeset_sha256: changesetSha256,
      committed_keys: committedKeys,
      receipt_path: receiptRelPath,
      committed_at_utc: committedAtUtc,
    };
  } catch (error) {
    if (inTransaction) {
      try {
        db.exec('ROLLBACK');
      } catch {
        // ignore rollback error
      }
    }
    for (const swap of tempSwaps) {
      if (existsSync(swap.tmp)) {
        try {
          rmSync(swap.tmp, { force: true });
        } catch {
          // ignore
        }
      }
    }
    for (const backup of [...backups].reverse()) {
      try {
        if (backup.prevBytes === null) {
          if (existsSync(backup.dest)) rmSync(backup.dest, { force: true });
        } else {
          atomicWriteBytes(backup.dest, backup.prevBytes);
        }
      } catch {
        // best-effort restore
      }
    }
    return {
      ok: false,
      committed: false,
      code: 'atomic_rollback',
      message: error instanceof Error ? error.message : String(error),
    };
  } finally {
    db.close();
  }
}

export function commitCommand(root: string, args: string[]): number {
  const { values, positionals } = parseOptions(args, [], ['json']);
  if (positionals.length > 0) {
    throw new Error(`Unexpected positional arguments for commit: ${positionals.join(' ')}`);
  }
  const asJson = values.json === true;
  const result = commitStaged(root);
  emitOutput(result, asJson, (data) => {
    if (data.ok) {
      return `Committed ${data.committed_keys.length} dataset(s) (changeset=${data.changeset_sha256.slice(0, 12)}, receipt=${data.receipt_path}).`;
    }
    return `Commit FAILED [${data.code}]: ${data.message}`;
  });
  return result.ok ? 0 : 1;
}
