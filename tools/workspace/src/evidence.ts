import { existsSync, lstatSync, readFileSync, statSync } from 'node:fs';
import { basename, extname, isAbsolute, join } from 'node:path';
import type { DatabaseSync } from 'node:sqlite';
import { inflateRawSync, inflateSync } from 'node:zlib';
import { openSqliteReadOnly } from './db.ts';
import {
  asArray,
  asObj,
  at,
  atomicWriteBytes,
  atomicWriteJson,
  emitOutput,
  isObj,
  parseOptions,
  parsePositiveInt,
  requireOpt,
  SHA256_RE,
  sha256Bytes,
  sha256File,
  str,
  toPosixRelPath,
  unescapePointerToken,
  workspacePath,
} from './types.ts';
import type { Obj } from './types.ts';

export const EVIDENCE_REGISTRY_SCHEMA = 'lci-ws.evidence-registry.v1';
export const EVIDENCE_REGISTRY_RELPATH = 'evidence/registry.json';

export type CitationMode = 'page' | 'locator';
export type FetchFailureClass = 'ok' | 'blocked_by_policy' | 'no_public_data' | 'technical_fetch_failure';

export type EvidenceRegistryEntry = {
  doc_id: string;
  title: string;
  file: string;
  sha256: string;
  bytes: number;
  url: string | null;
  final_url?: string | null;
  content_type?: string | null;
  retrieved_at_utc?: string | null;
  query?: string | null;
  citation: CitationMode;
  registered_at_utc: string;
};

export type EvidenceRegistry = {
  schema: string;
  entries: EvidenceRegistryEntry[];
};

export type EvidenceVerifyIssue = {
  code: 'evidence-path-out-of-scope' | 'evidence-file-missing' | 'evidence-sha256-mismatch' | 'evidence-invalid-entry';
  doc_id: string;
  file: string;
  expected_sha256?: string;
  actual_sha256?: string;
  message: string;
};

const TEXT_EXTENSIONS = new Set([
  '.md',
  '.markdown',
  '.txt',
  '.csv',
  '.tsv',
  '.json',
  '.jsonl',
  '.xml',
  '.html',
  '.htm',
  '.yaml',
  '.yml',
  '.log',
]);

const PAGE_CITATION_EXTENSIONS = new Set(['.pdf', '.md', '.markdown', '.txt']);
const IMAGE_EXTENSIONS = new Set(['.png', '.jpg', '.jpeg', '.gif', '.webp', '.tif', '.tiff', '.bmp']);

const HEADING_OR_TABLE_RE = /^(#{1,4}\s+.+|\|\s*[^|]+.+)$/;
const PAGE_MARKER_RE = /^\[Page\s+(\d+)\]\s*$/gm;
const INNER_PAGE_MARKER_RE =
  /^(?:={2,}\s*(?:PDF\s+)?Page\s+(\d+)\s*={2,}|-{2,}\s*(?:PDF\s+)?Page\s+(\d+)\s*-{2,}|#{1,6}\s*(?:PDF\s+)?Page\s+(\d+)\b.*|PDF\s+p\.\s*(\d+))\s*$/gim;
const TRIVIAL_PREAMBLE_RE = /^pages?\s+\d+\s*$/i;

export function splitPages(text: string): Map<number, string> {
  const brackets = [...text.matchAll(PAGE_MARKER_RE)];
  if (brackets.length >= 2) {
    const pages = new Map<number, string>();
    for (let i = 0; i < brackets.length; i++) {
      const m = brackets[i];
      const pnum = Number(m[1]);
      const start = (m.index ?? 0) + m[0].length;
      const end = i + 1 < brackets.length ? (brackets[i + 1].index ?? text.length) : text.length;
      const chunk = text.slice(start, end).trim();
      const prev = pages.get(pnum);
      pages.set(pnum, prev ? `${prev}\n\n${chunk}`.trim() : chunk);
    }
    return pages;
  }

  const body =
    brackets.length === 1
      ? text.replace(/^\[Page\s+\d+\]\s*$/m, '').replace(/^[\r\n]+/, '')
      : text;
  const inner = [...body.matchAll(INNER_PAGE_MARKER_RE)];
  if (inner.length >= 2 || (inner.length === 1 && !body.includes('\f'))) {
    const pages = new Map<number, string>();
    const preamble = body.slice(0, inner[0].index ?? 0).trim();
    for (let i = 0; i < inner.length; i++) {
      const m = inner[i];
      const pnum = Number(m[1] ?? m[2] ?? m[3] ?? m[4]);
      const start = (m.index ?? 0) + m[0].length;
      const end = i + 1 < inner.length ? (inner[i + 1].index ?? body.length) : body.length;
      let chunk = body.slice(start, end).trim();
      if (i === 0 && preamble && !TRIVIAL_PREAMBLE_RE.test(preamble)) {
        chunk = chunk ? `${preamble}\n\n${chunk}`.trim() : preamble;
      }
      const prev = pages.get(pnum);
      pages.set(pnum, prev ? `${prev}\n\n${chunk}`.trim() : chunk);
    }
    return pages;
  }

  if (body.includes('\f')) {
    const chunks = body.split('\f');
    while (chunks.length > 1 && !chunks[chunks.length - 1].trim()) {
      chunks.pop();
    }
    const pages = new Map<number, string>();
    chunks.forEach((chunk, idx) => pages.set(idx + 1, chunk.trim()));
    if ([...pages.values()].some((v) => v.length > 0)) {
      return pages;
    }
  }

  if (brackets.length === 1) {
    const pnum = Number(brackets[0][1]);
    const start = (brackets[0].index ?? 0) + brackets[0][0].length;
    const chunk = text.slice(start).trim();
    const pages = new Map<number, string>();
    if (chunk) pages.set(pnum, chunk);
    return pages;
  }

  const pages = new Map<number, string>();
  const trimmed = text.trim();
  if (trimmed) pages.set(1, trimmed);
  return pages;
}

export function findCorpusDbPath(root: string): string | null {
  for (const name of ['_corpus_fts.sqlite', 'corpus_fts.sqlite']) {
    const candidate = join(root, 'corpus', name);
    if (existsSync(candidate)) return candidate;
  }
  return null;
}

export function openCorpusIfPresent(root: string): DatabaseSync | null {
  const dbPath = findCorpusDbPath(root);
  return dbPath ? openSqliteReadOnly(dbPath) : null;
}

export function loadEvidenceRegistry(root: string): { exists: boolean; registry: EvidenceRegistry } {
  const regPath = join(root, EVIDENCE_REGISTRY_RELPATH);
  if (!existsSync(regPath)) {
    return { exists: false, registry: { schema: EVIDENCE_REGISTRY_SCHEMA, entries: [] } };
  }
  const safePath = workspacePath(root, regPath);
  const raw: unknown = JSON.parse(readFileSync(safePath, 'utf8'));
  let rawEntries: unknown[];
  let schema = EVIDENCE_REGISTRY_SCHEMA;
  if (Array.isArray(raw)) {
    rawEntries = raw;
  } else if (isObj(raw)) {
    if (typeof raw.schema === 'string') schema = raw.schema;
    rawEntries = Array.isArray(raw.entries)
      ? raw.entries
      : Array.isArray(raw.documents)
        ? raw.documents
        : [];
  } else {
    throw new Error(`Invalid ${EVIDENCE_REGISTRY_RELPATH}: expected JSON object or array`);
  }
  const entries: EvidenceRegistryEntry[] = rawEntries.map((item) => {
    const rec = asObj(item);
    const out: EvidenceRegistryEntry = {
      doc_id: str(rec.doc_id).trim(),
      title: str(rec.title).trim(),
      file: str(rec.file).trim(),
      sha256: str(rec.sha256).trim(),
      bytes: typeof rec.bytes === 'number' ? rec.bytes : 0,
      url: typeof rec.url === 'string' && rec.url.trim() ? rec.url.trim() : null,
      citation: rec.citation === 'locator' ? 'locator' : 'page',
      registered_at_utc: str(rec.registered_at_utc).trim(),
    };
    if (typeof rec.final_url === 'string' && rec.final_url.trim()) out.final_url = rec.final_url.trim();
    if (typeof rec.content_type === 'string' && rec.content_type.trim()) out.content_type = rec.content_type.trim();
    if (typeof rec.retrieved_at_utc === 'string' && rec.retrieved_at_utc.trim()) {
      out.retrieved_at_utc = rec.retrieved_at_utc.trim();
    }
    if (typeof rec.query === 'string' && rec.query.trim()) out.query = rec.query.trim();
    return out;
  });
  return { exists: true, registry: { schema, entries } };
}

function validateHttpUrl(rawUrl: string): string {
  let parsedUrl: URL;
  try {
    parsedUrl = new URL(rawUrl);
  } catch {
    throw new Error(`Invalid URL: "${rawUrl}"`);
  }
  if (parsedUrl.protocol !== 'http:' && parsedUrl.protocol !== 'https:') {
    throw new Error(`URL must use http or https protocol: "${rawUrl}"`);
  }
  return parsedUrl.toString();
}

export function registerEvidenceFile(
  root: string,
  opts: {
    file: string;
    docId?: string;
    title?: string;
    url?: string | null;
    finalUrl?: string | null;
    contentType?: string | null;
    retrievedAtUtc?: string | null;
    query?: string | null;
    citation?: string;
  },
): { entry: EvidenceRegistryEntry; registry_path: string } {
  if (!opts.file || isAbsolute(opts.file)) {
    if (opts.file && isAbsolute(opts.file)) {
      workspacePath(root, opts.file);
    } else if (!opts.file) {
      throw new Error('--file is required');
    }
  }
  const resolvedFile = workspacePath(root, opts.file);
  if (!existsSync(resolvedFile) || !lstatSync(resolvedFile).isFile()) {
    throw new Error(`Evidence file not found or not a regular file: ${opts.file}`);
  }

  const relFile = toPosixRelPath(root, resolvedFile);
  if (relFile === '' || relFile.startsWith('..')) {
    throw new Error(`Evidence file must reside inside workspace: ${opts.file}`);
  }

  let citation: CitationMode;
  if (opts.citation !== undefined) {
    if (opts.citation !== 'page' && opts.citation !== 'locator') {
      throw new Error(`--citation must be "page" or "locator", got "${opts.citation}"`);
    }
    citation = opts.citation;
  } else {
    const ext = extname(relFile).toLowerCase();
    citation = PAGE_CITATION_EXTENSIONS.has(ext) ? 'page' : 'locator';
  }

  const validatedUrl = opts.url ? validateHttpUrl(opts.url) : null;
  const validatedFinalUrl = opts.finalUrl ? validateHttpUrl(opts.finalUrl) : null;

  const digest = sha256File(resolvedFile);
  const bytes = statSync(resolvedFile).size;
  const stem = basename(relFile, extname(relFile))
    .replace(/[^A-Za-z0-9._-]+/g, '-')
    .replace(/^-+|-+$/g, '');
  const docId = (opts.docId?.trim() || (stem ? `EV-${stem}` : `EV-${digest.slice(0, 12)}`)).slice(0, 128);
  const title = opts.title?.trim() || basename(relFile);
  const nowIso = new Date().toISOString();

  const { registry } = loadEvidenceRegistry(root);
  const entry: EvidenceRegistryEntry = {
    doc_id: docId,
    title,
    file: relFile,
    sha256: digest,
    bytes,
    url: validatedUrl,
    ...(validatedFinalUrl ? { final_url: validatedFinalUrl } : {}),
    ...(opts.contentType?.trim() ? { content_type: opts.contentType.trim() } : {}),
    ...(opts.retrievedAtUtc?.trim() ? { retrieved_at_utc: opts.retrievedAtUtc.trim() } : {}),
    ...(opts.query?.trim() ? { query: opts.query.trim() } : {}),
    citation,
    registered_at_utc: nowIso,
  };

  const existingIdx = registry.entries.findIndex((e) => e.doc_id === docId);
  if (existingIdx >= 0) {
    registry.entries[existingIdx] = entry;
  } else {
    registry.entries.push(entry);
  }
  registry.entries.sort((a, b) => a.doc_id.localeCompare(b.doc_id));
  registry.schema = EVIDENCE_REGISTRY_SCHEMA;

  const regPath = join(root, EVIDENCE_REGISTRY_RELPATH);
  atomicWriteJson(regPath, registry);

  return { entry, registry_path: EVIDENCE_REGISTRY_RELPATH };
}

export function verifyEvidenceRegistry(root: string): {
  ok: boolean;
  checked: number;
  verified: { doc_id: string; file: string; sha256: string }[];
  issues: EvidenceVerifyIssue[];
} {
  const { exists, registry } = loadEvidenceRegistry(root);
  if (!exists) {
    return { ok: true, checked: 0, verified: [], issues: [] };
  }
  const verified: { doc_id: string; file: string; sha256: string }[] = [];
  const issues: EvidenceVerifyIssue[] = [];

  for (const entry of registry.entries) {
    const docId = entry.doc_id || '(missing doc_id)';
    if (!entry.doc_id || !entry.file || !SHA256_RE.test(entry.sha256)) {
      issues.push({
        code: 'evidence-invalid-entry',
        doc_id: docId,
        file: entry.file || '',
        expected_sha256: entry.sha256,
        message: `Registry entry "${docId}" is missing required doc_id, file, or valid 64-hex sha256.`,
      });
      continue;
    }

    let resolved: string;
    try {
      if (isAbsolute(entry.file) || entry.file.split(/[\\/]/).includes('..')) {
        throw new Error('Relative in-workspace path required');
      }
      resolved = workspacePath(root, entry.file);
    } catch {
      issues.push({
        code: 'evidence-path-out-of-scope',
        doc_id: docId,
        file: entry.file,
        expected_sha256: entry.sha256,
        message: `Registered evidence file "${entry.file}" (doc_id="${docId}") resolves outside workspace scope.`,
      });
      continue;
    }

    if (!existsSync(resolved) || !lstatSync(resolved).isFile()) {
      issues.push({
        code: 'evidence-file-missing',
        doc_id: docId,
        file: entry.file,
        expected_sha256: entry.sha256,
        message: `Registered evidence file "${entry.file}" (doc_id="${docId}") is missing.`,
      });
      continue;
    }

    const actual = sha256File(resolved);
    if (actual !== entry.sha256) {
      issues.push({
        code: 'evidence-sha256-mismatch',
        doc_id: docId,
        file: entry.file,
        expected_sha256: entry.sha256,
        actual_sha256: actual,
        message: `SHA-256 mismatch for "${entry.file}" (doc_id="${docId}"): expected ${entry.sha256}, actual ${actual}.`,
      });
      continue;
    }

    verified.push({ doc_id: entry.doc_id, file: entry.file, sha256: actual });
  }

  return {
    ok: issues.length === 0,
    checked: registry.entries.length,
    verified,
    issues,
  };
}

function isReadableTextFile(relFile: string): boolean {
  return TEXT_EXTENSIONS.has(extname(relFile).toLowerCase());
}

function buildSnippet(content: string, terms: string[]): string {
  const flat = content.replace(/\s+/g, ' ').trim();
  if (flat.length <= 240) return flat;
  const low = flat.toLowerCase();
  let firstIdx = -1;
  for (const term of terms) {
    const idx = low.indexOf(term.toLowerCase());
    if (idx >= 0 && (firstIdx === -1 || idx < firstIdx)) firstIdx = idx;
  }
  if (firstIdx <= 40) return flat.slice(0, 240);
  const start = Math.max(0, firstIdx - 60);
  return flat.slice(start, start + 240);
}

function extFromContentType(contentType: string): string {
  const mime = contentType.split(';')[0].trim().toLowerCase();
  switch (mime) {
    case 'application/pdf':
      return '.pdf';
    case 'text/markdown':
      return '.md';
    case 'text/plain':
      return '.txt';
    case 'text/html':
    case 'application/xhtml+xml':
      return '.html';
    case 'text/csv':
      return '.csv';
    case 'text/tab-separated-values':
      return '.tsv';
    case 'application/json':
    case 'application/ld+json':
      return '.json';
    case 'application/xml':
    case 'text/xml':
      return '.xml';
    case 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet':
      return '.xlsx';
    case 'image/png':
      return '.png';
    case 'image/jpeg':
      return '.jpg';
    case 'image/gif':
      return '.gif';
    case 'image/webp':
      return '.webp';
    case 'image/tiff':
      return '.tiff';
    default:
      return '.bin';
  }
}

function deriveFetchedFilename(
  urlStr: string,
  contentType: string,
  suggestedName: string | undefined,
  digest: string,
  docId?: string,
): string {
  if (suggestedName) {
    const clean = basename(suggestedName).replace(/[^A-Za-z0-9._-]+/g, '_');
    if (clean && clean !== '.' && clean !== '..') {
      return clean;
    }
  }
  let urlBase = '';
  try {
    const u = new URL(urlStr);
    urlBase = basename(u.pathname).replace(/[^A-Za-z0-9._-]+/g, '_');
  } catch {
    urlBase = '';
  }
  const hasUrlExt = urlBase && extname(urlBase).length > 0 && extname(urlBase).length <= 8;
  const mimeExt = extFromContentType(contentType);
  const ext = mimeExt !== '.bin' ? mimeExt : hasUrlExt ? extname(urlBase).toLowerCase() : '.bin';
  if (docId && docId.trim()) {
    const safeDoc = docId
      .trim()
      .replace(/[^A-Za-z0-9._-]+/g, '_')
      .replace(/^[._]+|[._]+$/g, '')
      .slice(0, 96);
    if (safeDoc) {
      return safeDoc.toLowerCase().endsWith(ext.toLowerCase()) ? safeDoc : `${safeDoc}${ext}`;
    }
  }
  const stem =
    (hasUrlExt ? basename(urlBase, extname(urlBase)) : urlBase || 'fetched')
      .slice(0, 48)
      .replace(/^_+|_+$/g, '') || 'fetched';
  return `${stem}_${digest.slice(0, 12)}${ext}`;
}

function normalizeFailureClass(raw: unknown, httpStatus: number, code: string): FetchFailureClass {
  if (raw === 'ok' || raw === 'blocked_by_policy' || raw === 'no_public_data' || raw === 'technical_fetch_failure') {
    return raw;
  }
  const lowCode = code.toLowerCase();
  if (httpStatus === 403 && (lowCode.includes('policy') || lowCode.includes('blocked'))) {
    return 'blocked_by_policy';
  }
  if (httpStatus === 404 || httpStatus === 410 || lowCode.includes('not_found')) {
    return 'no_public_data';
  }
  return 'technical_fetch_failure';
}

function parseRowRange(raw: string | boolean | undefined, defaultStart = 1, defaultEnd = 50): { start: number; end: number } {
  if (raw === undefined) return { start: defaultStart, end: defaultEnd };
  if (typeof raw !== 'string' || !raw.trim()) {
    throw new Error('--rows must be <START-END> or <ROW> (1-based positive integers)');
  }
  const trimmed = raw.trim();
  const single = trimmed.match(/^(\d+)$/);
  if (single) {
    const n = Number(single[1]);
    if (!Number.isSafeInteger(n) || n < 1) throw new Error('--rows must use positive 1-based integers');
    return { start: n, end: n };
  }
  const range = trimmed.match(/^(\d+)\s*[-:]\s*(\d+)$/);
  if (!range) {
    throw new Error(`Invalid --rows "${raw}": expected "<START-END>" or "<ROW>" (1-based)`);
  }
  const start = Number(range[1]);
  const end = Number(range[2]);
  if (!Number.isSafeInteger(start) || !Number.isSafeInteger(end) || start < 1 || end < start) {
    throw new Error(`Invalid --rows "${raw}": require 1 <= start <= end`);
  }
  if (end - start > 5000) {
    throw new Error('--rows span exceeds maximum 5000 rows per read call');
  }
  return { start, end };
}

function parseDelimitedText(text: string, delimiter: string): string[][] {
  const clean = text.startsWith('\uFEFF') ? text.slice(1) : text;
  const rows: string[][] = [];
  let row: string[] = [];
  let field = '';
  let inQuotes = false;

  for (let i = 0; i < clean.length; i++) {
    const ch = clean[i];
    if (inQuotes) {
      if (ch === '"') {
        if (clean[i + 1] === '"') {
          field += '"';
          i++;
        } else {
          inQuotes = false;
        }
      } else {
        field += ch;
      }
      continue;
    }
    if (ch === '"') {
      inQuotes = true;
    } else if (ch === delimiter) {
      row.push(field);
      field = '';
    } else if (ch === '\r') {
      if (clean[i + 1] === '\n') i++;
      row.push(field);
      rows.push(row);
      row = [];
      field = '';
    } else if (ch === '\n') {
      row.push(field);
      rows.push(row);
      row = [];
      field = '';
    } else {
      field += ch;
    }
  }
  if (field.length > 0 || row.length > 0) {
    row.push(field);
    rows.push(row);
  }
  return rows;
}

function resolveJsonPointer(doc: unknown, pointer: string): unknown {
  if (pointer === '') return doc;
  if (!pointer.startsWith('/')) {
    throw new Error(`Invalid JSON Pointer "${pointer}": must be empty or start with "/"`);
  }
  const tokens = pointer.slice(1).split('/').map(unescapePointerToken);
  let cur: unknown = doc;
  for (let i = 0; i < tokens.length; i++) {
    const tok = tokens[i];
    if (Array.isArray(cur)) {
      if (!/^(?:0|[1-9]\d*)$/.test(tok)) {
        throw new Error(`JSON Pointer "${pointer}": invalid array index "${tok}"`);
      }
      const idx = Number(tok);
      if (idx < 0 || idx >= cur.length) {
        throw new Error(`JSON Pointer "${pointer}": array index ${idx} out of bounds (length ${cur.length})`);
      }
      cur = cur[idx];
    } else if (isObj(cur)) {
      if (!Object.hasOwn(cur, tok)) {
        throw new Error(`JSON Pointer "${pointer}": property "${tok}" not found`);
      }
      cur = cur[tok];
    } else {
      throw new Error(`JSON Pointer "${pointer}": cannot traverse non-container at token "${tok}"`);
    }
  }
  return cur;
}

function decodeXmlEntities(raw: string): string {
  return raw
    .replaceAll('&lt;', '<')
    .replaceAll('&gt;', '>')
    .replaceAll('&quot;', '"')
    .replaceAll('&apos;', "'")
    .replaceAll('&amp;', '&')
    .replace(/&#x([0-9a-fA-F]+);/g, (_, hex: string) => String.fromCodePoint(parseInt(hex, 16)))
    .replace(/&#(\d+);/g, (_, dec: string) => String.fromCodePoint(Number(dec)));
}

function parseXmlAttributes(tagContent: string): Record<string, string> {
  const attrs: Record<string, string> = {};
  for (const m of tagContent.matchAll(/([A-Za-z_][\w:.-]*)\s*=\s*(?:"([^"]*)"|'([^']*)')/g)) {
    attrs[m[1]] = decodeXmlEntities(m[2] ?? m[3] ?? '');
  }
  return attrs;
}

type ZipEntryMeta = {
  name: string;
  compressionMethod: number;
  compressedSize: number;
  uncompressedSize: number;
  localHeaderOffset: number;
};

function readZipEntries(buf: Buffer): Map<string, ZipEntryMeta> {
  const entries = new Map<string, ZipEntryMeta>();
  const minOffset = Math.max(0, buf.length - 65557);
  let eocdOffset = -1;
  for (let off = buf.length - 22; off >= minOffset; off--) {
    if (buf.readUInt32LE(off) === 0x06054b50) {
      eocdOffset = off;
      break;
    }
  }
  if (eocdOffset < 0) {
    throw new Error('ZIP End of Central Directory record not found');
  }
  const cdSize = buf.readUInt32LE(eocdOffset + 12);
  const cdOffset = buf.readUInt32LE(eocdOffset + 16);
  const cdEnd = Math.min(buf.length, cdOffset + cdSize);

  let pos = cdOffset;
  while (pos + 46 <= cdEnd) {
    if (buf.readUInt32LE(pos) !== 0x02014b50) break;
    const compressionMethod = buf.readUInt16LE(pos + 10);
    const compressedSize = buf.readUInt32LE(pos + 20);
    const uncompressedSize = buf.readUInt32LE(pos + 24);
    const nameLen = buf.readUInt16LE(pos + 28);
    const extraLen = buf.readUInt16LE(pos + 30);
    const commentLen = buf.readUInt16LE(pos + 32);
    const localHeaderOffset = buf.readUInt32LE(pos + 42);
    const name = buf.subarray(pos + 46, pos + 46 + nameLen).toString('utf8');
    entries.set(name, { name, compressionMethod, compressedSize, uncompressedSize, localHeaderOffset });
    pos += 46 + nameLen + extraLen + commentLen;
  }
  return entries;
}

function extractZipEntry(buf: Buffer, meta: ZipEntryMeta, maxBytes = 32 * 1024 * 1024): Buffer {
  if (meta.uncompressedSize > maxBytes) {
    throw new Error(`ZIP entry "${meta.name}" exceeds size limit (${meta.uncompressedSize} > ${maxBytes})`);
  }
  const off = meta.localHeaderOffset;
  if (off + 30 > buf.length || buf.readUInt32LE(off) !== 0x04034b50) {
    throw new Error(`Invalid ZIP local file header for "${meta.name}"`);
  }
  const nameLen = buf.readUInt16LE(off + 26);
  const extraLen = buf.readUInt16LE(off + 28);
  const dataStart = off + 30 + nameLen + extraLen;
  const dataEnd = dataStart + meta.compressedSize;
  if (dataEnd > buf.length) {
    throw new Error(`Truncated ZIP entry "${meta.name}"`);
  }
  const slice = buf.subarray(dataStart, dataEnd);
  if (meta.compressionMethod === 0) return Buffer.from(slice);
  if (meta.compressionMethod === 8) return inflateRawSync(slice, { maxOutputLength: maxBytes });
  throw new Error(`Unsupported ZIP compression method ${meta.compressionMethod} in "${meta.name}"`);
}

function colLettersToIndex(letters: string): number {
  let idx = 0;
  for (const ch of letters.toUpperCase()) {
    idx = idx * 26 + (ch.charCodeAt(0) - 64);
  }
  return Math.max(0, idx - 1);
}

function inspectXlsxBuffer(
  buf: Buffer,
  sheetOpt: string | undefined,
  rowRange: { start: number; end: number },
): Obj {
  const recommendedReaders = [
    'python3 -c "import zipfile, xml.etree.ElementTree as ET; ..." (or openpyxl if installed)',
    'lci-ws evidence read --file <RELPATH> --sheet <SHEET_NAME> --rows <START-END> --json',
  ];
  try {
    const entries = readZipEntries(buf);
    const wbEntry = entries.get('xl/workbook.xml');
    if (!wbEntry) {
      return {
        format: 'xlsx',
        extractable_text_available: false,
        sheets: [],
        parse_note: 'Archive missing xl/workbook.xml (may be encrypted or non-standard workbook).',
        recommended_local_readers: recommendedReaders,
      };
    }
    const wbXml = extractZipEntry(buf, wbEntry).toString('utf8');
    const relsMap = new Map<string, string>();
    const relsEntry = entries.get('xl/_rels/workbook.xml.rels');
    if (relsEntry) {
      const relsXml = extractZipEntry(buf, relsEntry).toString('utf8');
      for (const m of relsXml.matchAll(/<Relationship\b([^>]*?)\/?>/g)) {
        const attrs = parseXmlAttributes(m[1]);
        if (attrs.Id && attrs.Target) {
          const normTarget = attrs.Target.replace(/^\/+/, '');
          relsMap.set(attrs.Id, normTarget.startsWith('xl/') ? normTarget : `xl/${normTarget}`);
        }
      }
    }

    const sheetsMeta: { name: string; target: string }[] = [];
    let sheetIdx = 0;
    for (const m of wbXml.matchAll(/<sheet\b([^>]*?)\/?>/g)) {
      sheetIdx++;
      const attrs = parseXmlAttributes(m[1]);
      const name = attrs.name || `Sheet${sheetIdx}`;
      const rid = attrs['r:id'] || attrs.id || '';
      const target = relsMap.get(rid) || `xl/worksheets/sheet${sheetIdx}.xml`;
      sheetsMeta.push({ name, target });
    }
    const sheetNames = sheetsMeta.map((s) => s.name);
    if (sheetsMeta.length === 0) {
      return {
        format: 'xlsx',
        extractable_text_available: false,
        sheets: [],
        parse_note: 'No worksheets declared in xl/workbook.xml.',
        recommended_local_readers: recommendedReaders,
      };
    }

    let selected = sheetsMeta[0];
    if (sheetOpt) {
      const exact = sheetsMeta.find((s) => s.name === sheetOpt);
      const ci = exact ?? sheetsMeta.find((s) => s.name.toLowerCase() === sheetOpt.toLowerCase());
      if (!ci) {
        throw new Error(`Worksheet "${sheetOpt}" not found. Available sheets: ${sheetNames.join(', ')}`);
      }
      selected = ci;
    }

    const sharedStrings: string[] = [];
    const ssEntry = entries.get('xl/sharedStrings.xml');
    if (ssEntry) {
      const ssXml = extractZipEntry(buf, ssEntry).toString('utf8');
      for (const si of ssXml.matchAll(/<si\b[^>]*>([\s\S]*?)<\/si>/g)) {
        const parts: string[] = [];
        for (const t of si[1].matchAll(/<t\b[^>]*>([\s\S]*?)<\/t>/g)) {
          parts.push(decodeXmlEntities(t[1]));
        }
        sharedStrings.push(parts.join(''));
      }
    }

    const wsEntry = entries.get(selected.target);
    if (!wsEntry) {
      return {
        format: 'xlsx',
        extractable_text_available: false,
        sheets: sheetNames,
        active_sheet: selected.name,
        parse_note: `Worksheet XML "${selected.target}" missing in archive.`,
        recommended_local_readers: recommendedReaders,
      };
    }
    const wsXml = extractZipEntry(buf, wsEntry).toString('utf8');

    const parsedRows: { row_number: number; cells: Record<string, string>; values: string[] }[] = [];
    let implicitRow = 0;
    for (const rm of wsXml.matchAll(/<row\b([^>]*)>([\s\S]*?)<\/row>/g)) {
      implicitRow++;
      const rAttrs = parseXmlAttributes(rm[1]);
      const rowNum = rAttrs.r && /^\d+$/.test(rAttrs.r) ? Number(rAttrs.r) : implicitRow;
      const cells: Record<string, string> = {};
      const values: string[] = [];
      for (const cm of rm[2].matchAll(/<c\b([^>]*?)(?:\/>|>([\s\S]*?)<\/c>)/g)) {
        const cAttrs = parseXmlAttributes(cm[1]);
        const cInner = cm[2] ?? '';
        const ref = cAttrs.r || '';
        const cellType = cAttrs.t || '';
        let val = '';
        if (cellType === 'inlineStr') {
          const tParts = [...cInner.matchAll(/<t\b[^>]*>([\s\S]*?)<\/t>/g)].map((m) => decodeXmlEntities(m[1]));
          val = tParts.join('');
        } else {
          const vMatch = cInner.match(/<v\b[^>]*>([\s\S]*?)<\/v>/);
          const rawV = vMatch ? decodeXmlEntities(vMatch[1]) : '';
          if (cellType === 's' && /^\d+$/.test(rawV)) {
            val = sharedStrings[Number(rawV)] ?? '';
          } else if (cellType === 'b') {
            val = rawV === '1' ? 'TRUE' : 'FALSE';
          } else {
            val = rawV;
          }
        }
        if (ref) {
          cells[ref] = val;
          const colMatch = ref.match(/^([A-Za-z]+)/);
          if (colMatch) {
            const cIdx = colLettersToIndex(colMatch[1]);
            while (values.length <= cIdx) values.push('');
            values[cIdx] = val;
          } else {
            values.push(val);
          }
        } else {
          values.push(val);
        }
      }
      parsedRows.push({ row_number: rowNum, cells, values });
    }

    const sliced = parsedRows.filter((r) => r.row_number >= rowRange.start && r.row_number <= rowRange.end);
    return {
      format: 'xlsx',
      extractable_text_available: parsedRows.length > 0,
      sheets: sheetNames,
      active_sheet: selected.name,
      total_rows: parsedRows.length,
      row_range: [rowRange.start, rowRange.end],
      rows: sliced,
      locator_hint: `sheet=${selected.name}, cell=<COL><ROW>`,
      recommended_local_readers: recommendedReaders,
    };
  } catch (error) {
    if (sheetOpt && error instanceof Error && error.message.startsWith('Worksheet "')) {
      throw error;
    }
    return {
      format: 'xlsx',
      extractable_text_available: false,
      sheets: [],
      parse_note: `Unable to parse XLSX directly (${error instanceof Error ? error.message : String(error)}).`,
      recommended_local_readers: recommendedReaders,
    };
  }
}

function unescapePdfLiteral(raw: string): string {
  return raw
    .replace(/\\([nrtbf()\\])/g, (_, ch: string) => {
      switch (ch) {
        case 'n':
          return '\n';
        case 'r':
          return '\r';
        case 't':
          return '\t';
        case 'b':
          return '\b';
        case 'f':
          return '\f';
        default:
          return ch;
      }
    })
    .replace(/\\([0-7]{1,3})/g, (_, oct: string) => String.fromCharCode(parseInt(oct, 8)));
}

function extractPdfTextFromContent(streamText: string): string[] {
  const parts: string[] = [];
  for (const bt of streamText.matchAll(/BT([\s\S]*?)ET/g)) {
    const block = bt[1];
    const lineChunks: string[] = [];
    for (const tj of block.matchAll(/\(([^()\\]*(?:\\.[^()\\]*)*)\)\s*Tj/g)) {
      lineChunks.push(unescapePdfLiteral(tj[1]));
    }
    for (const tjArr of block.matchAll(/\[([\s\S]*?)\]\s*TJ/g)) {
      const inner = [...tjArr[1].matchAll(/\(([^()\\]*(?:\\.[^()\\]*)*)\)/g)].map((m) => unescapePdfLiteral(m[1]));
      if (inner.length > 0) lineChunks.push(inner.join(''));
    }
    const joined = lineChunks.join(' ').replace(/\s+/g, ' ').trim();
    if (joined) parts.push(joined);
  }
  return parts;
}

function inspectPdfBuffer(buf: Buffer, pageOpt: number | undefined): Obj {
  const latin = buf.toString('latin1');
  const verMatch = latin.match(/%PDF-(\d+\.\d+)/);
  const pdfVersion = verMatch ? verMatch[1] : null;

  const pageMatches = latin.match(/\/Type\s*\/Page(?![A-Za-z])/g) ?? [];
  let estimatedPages = pageMatches.length;
  if (estimatedPages === 0) {
    const countMatch = latin.match(/\/Count\s+(\d+)/);
    if (countMatch) estimatedPages = Number(countMatch[1]);
  }

  const metadata: Record<string, string> = {};
  for (const key of ['Title', 'Author', 'Subject', 'Creator', 'Producer', 'CreationDate']) {
    const m = latin.match(new RegExp(`/${key}\\s*\\(([^()\\\\]*(?:\\\\.[^()\\\\]*)*)\\)`));
    if (m && m[1].trim()) {
      metadata[key.toLowerCase()] = unescapePdfLiteral(m[1]).trim().slice(0, 300);
    }
  }

  const extractedChunks: string[] = [];
  let totalChars = 0;
  const MAX_TEXT_CHARS = 65536;
  const streamRe = /stream\r?\n/g;
  let sm: RegExpExecArray | null;
  while ((sm = streamRe.exec(latin)) !== null && totalChars < MAX_TEXT_CHARS) {
    const dictWindow = latin.slice(Math.max(0, sm.index - 256), sm.index);
    const dataStart = sm.index + sm[0].length;
    const endIdx = latin.indexOf('endstream', dataStart);
    if (endIdx < 0) break;
    let rawStream = buf.subarray(dataStart, endIdx);
    // Strip single trailing CR/LF before endstream if present
    if (rawStream.length > 0 && rawStream[rawStream.length - 1] === 0x0a) {
      rawStream = rawStream.subarray(0, rawStream.length - 1);
    }
    if (rawStream.length > 0 && rawStream[rawStream.length - 1] === 0x0d) {
      rawStream = rawStream.subarray(0, rawStream.length - 1);
    }

    let decodedText = '';
    if (/\/FlateDecode\b/.test(dictWindow)) {
      try {
        decodedText = inflateSync(rawStream, { maxOutputLength: 2 * 1024 * 1024 }).toString('latin1');
      } catch {
        decodedText = '';
      }
    } else if (!/\/DCTDecode|\/JPXDecode|\/JBIG2Decode|\/CCITTFaxDecode/.test(dictWindow)) {
      decodedText = rawStream.toString('latin1');
    }

    if (decodedText && decodedText.includes('BT')) {
      for (const chunk of extractPdfTextFromContent(decodedText)) {
        extractedChunks.push(chunk);
        totalChars += chunk.length;
        if (totalChars >= MAX_TEXT_CHARS) break;
      }
    }
    streamRe.lastIndex = endIdx + 9;
  }

  const extractedText = extractedChunks.join('\n').trim();
  const extractable = extractedText.length > 0;
  return {
    format: 'pdf',
    pdf_version: pdfVersion,
    estimated_pages: estimatedPages,
    requested_page: pageOpt ?? null,
    metadata,
    extractable_text_available: extractable,
    likely_scanned_or_encoded: !extractable,
    extracted_text_preview: extractable ? extractedText.slice(0, 8000) : '',
    recommended_local_readers: [
      'python3 -c "import pypdf; r = pypdf.PdfReader(\'<FILE>\'); print(len(r.pages), r.pages[0].extract_text())"',
      'pdftotext <FILE> -  (if available on PATH)',
      'OCR fallback (e.g. tesseract) when extractable_text_available is false / scanned PDF',
    ],
  };
}

function inspectImageBuffer(buf: Buffer, format: string): Obj {
  let width: number | null = null;
  let height: number | null = null;
  if (format === 'image/png' && buf.length >= 24) {
    width = buf.readUInt32BE(16);
    height = buf.readUInt32BE(20);
  } else if (format === 'image/gif' && buf.length >= 10) {
    width = buf.readUInt16LE(6);
    height = buf.readUInt16LE(8);
  } else if (format === 'image/jpeg' && buf.length > 4) {
    let offset = 2;
    while (offset + 9 < buf.length) {
      if (buf[offset] !== 0xff) break;
      const marker = buf[offset + 1];
      const segLen = buf.readUInt16BE(offset + 2);
      if (marker === 0xc0 || marker === 0xc1 || marker === 0xc2) {
        height = buf.readUInt16BE(offset + 5);
        width = buf.readUInt16BE(offset + 7);
        break;
      }
      if (segLen < 2) break;
      offset += 2 + segLen;
    }
  }
  return {
    format,
    dimensions: width !== null && height !== null ? { width, height } : null,
    extractable_text_available: false,
    likely_scanned_or_encoded: true,
    recommended_local_readers: [
      'OCR fallback (e.g. tesseract <FILE> stdout) or visual inspection for scanned tables/figures',
    ],
  };
}

function detectFileFormat(relFile: string, buf: Buffer): string {
  const ext = extname(relFile).toLowerCase();
  if (buf.length >= 5 && buf.subarray(0, 5).toString('ascii') === '%PDF-') return 'pdf';
  if (
    buf.length >= 8 &&
    buf[0] === 0x89 &&
    buf[1] === 0x50 &&
    buf[2] === 0x4e &&
    buf[3] === 0x47 &&
    buf[4] === 0x0d &&
    buf[5] === 0x0a &&
    buf[6] === 0x1a &&
    buf[7] === 0x0a
  ) {
    return 'image/png';
  }
  if (buf.length >= 3 && buf[0] === 0xff && buf[1] === 0xd8 && buf[2] === 0xff) return 'image/jpeg';
  if (buf.length >= 6 && (buf.subarray(0, 6).toString('ascii') === 'GIF87a' || buf.subarray(0, 6).toString('ascii') === 'GIF89a')) {
    return 'image/gif';
  }
  if (buf.length >= 12 && buf.subarray(0, 4).toString('ascii') === 'RIFF' && buf.subarray(8, 12).toString('ascii') === 'WEBP') {
    return 'image/webp';
  }
  if (
    buf.length >= 4 &&
    ((buf[0] === 0x49 && buf[1] === 0x49 && buf[2] === 0x2a && buf[3] === 0x00) ||
      (buf[0] === 0x4d && buf[1] === 0x4d && buf[2] === 0x00 && buf[3] === 0x2a))
  ) {
    return 'image/tiff';
  }
  if (ext === '.xlsx' && buf.length >= 4 && buf.readUInt32LE(0) === 0x04034b50) return 'xlsx';
  if (ext === '.csv') return 'csv';
  if (ext === '.tsv') return 'tsv';
  if (ext === '.json') return 'json';
  if (ext === '.jsonl') return 'jsonl';
  if (ext === '.pdf') return 'pdf';
  if (ext === '.xlsx') return 'xlsx';
  if (IMAGE_EXTENSIONS.has(ext)) return `image/${ext.slice(1)}`;
  if (TEXT_EXTENSIONS.has(ext)) return 'text';
  const probe = buf.subarray(0, Math.min(buf.length, 8192));
  return probe.includes(0) ? 'binary' : 'text';
}

export async function evidenceCommand(root: string, args: string[]): Promise<number> {
  const [sub, ...rest] = args;
  if (!sub || !['list', 'search', 'toc', 'read-page', 'read', 'register', 'verify', 'fetch'].includes(sub)) {
    throw new Error('Expected: lci-ws evidence <list|search|toc|read-page|read|register|verify|fetch>');
  }

  if (sub === 'list') {
    const { values, positionals } = parseOptions(rest, [], ['json']);
    if (positionals.length > 0) throw new Error('evidence list takes no positional arguments');
    const asJson = values.json === true;
    const documents: Obj[] = [];

    const corpusDb = openCorpusIfPresent(root);
    if (corpusDb) {
      try {
        const catalogPath = join(root, 'corpus', 'catalog.json');
        const catalogRaw: unknown = existsSync(catalogPath) ? JSON.parse(readFileSync(catalogPath, 'utf8')) : [];
        const catalogList = Array.isArray(catalogRaw) ? catalogRaw : asArray(at(catalogRaw, 'documents'));
        const catalogMap = new Map(catalogList.map((e) => [str(at(e, 'doc_id')), asObj(e)]));
        const rows = corpusDb
          .prepare('SELECT doc_id, title, sector, COUNT(*) AS num_pages FROM pages GROUP BY doc_id ORDER BY doc_id')
          .all();
        for (const row of rows) {
          const id = str(row.doc_id);
          documents.push({
            doc_id: id,
            title: str(row.title),
            sector: str(row.sector),
            doc_genre: str(catalogMap.get(id)?.doc_genre),
            num_pages: Number(row.num_pages),
            source: 'corpus',
          });
        }
      } finally {
        corpusDb.close();
      }
    }

    const { registry } = loadEvidenceRegistry(root);
    for (const entry of registry.entries) {
      documents.push({
        ...entry,
        source: 'registry',
      });
    }

    const out = { ok: true, count: documents.length, documents };
    emitOutput(out, asJson, (data) => {
      if (data.documents.length === 0) return 'No evidence documents registered or mounted.';
      return data.documents
        .map((d) => {
          const src = str(d.source);
          if (src === 'corpus') {
            return `[corpus] ${str(d.doc_id)}  ${str(d.title)} (${str(d.num_pages)} pages)`;
          }
          return `[registry] ${str(d.doc_id)}  ${str(d.title)}  file=${str(d.file)}  citation=${str(d.citation)}  sha256=${str(d.sha256).slice(0, 12)}`;
        })
        .join('\n');
    });
    return 0;
  }

  if (sub === 'search') {
    const { values, positionals } = parseOptions(rest, ['query', 'limit'], ['json']);
    if (positionals.length > 0) throw new Error('evidence search takes no positional arguments');
    const asJson = values.json === true;
    const query = requireOpt(values.query, '--query');
    const limit = parsePositiveInt(values.limit, 20, '--limit');
    const words = query.split(/\s+/).filter(Boolean);
    const hits: Obj[] = [];

    const corpusDb = openCorpusIfPresent(root);
    if (corpusDb && words.length > 0) {
      try {
        const ftsExpr = words.map((w) => `"${w.replaceAll('"', '""')}"*`).join(' ');
        const fields = 'p.doc_id, p.page, p.title, substr(p.content, 1, 240) AS snippet';
        let rows: Record<string, unknown>[] = [];
        try {
          rows = corpusDb
            .prepare(
              `SELECT ${fields} FROM pages_fts f JOIN pages p ON f.doc_id = p.doc_id AND CAST(f.page AS INTEGER) = p.page ` +
                `WHERE pages_fts MATCH ? ORDER BY bm25(pages_fts) LIMIT ?`,
            )
            .all(ftsExpr, limit);
        } catch (error) {
          if (!(error instanceof Error) || !/fts5|syntax error/i.test(error.message)) throw error;
        }
        if (rows.length === 0) {
          const where = words.map(() => '(p.title LIKE ? OR p.content LIKE ?)').join(' AND ');
          const params = words.flatMap((w) => [`%${w}%`, `%${w}%`]);
          rows = corpusDb
            .prepare(`SELECT ${fields} FROM pages p WHERE ${where} ORDER BY p.doc_id, p.page LIMIT ?`)
            .all(...params, limit);
        }
        for (const r of rows) {
          hits.push({
            doc_id: str(r.doc_id),
            page: Number(r.page),
            title: str(r.title),
            snippet: str(r.snippet),
            source: 'corpus',
          });
        }
      } finally {
        corpusDb.close();
      }
    }

    const { registry } = loadEvidenceRegistry(root);
    for (const entry of registry.entries) {
      if (hits.length >= limit) break;
      if (!entry.file || !isReadableTextFile(entry.file)) continue;
      let resolved: string;
      try {
        resolved = workspacePath(root, entry.file);
      } catch {
        continue;
      }
      if (!existsSync(resolved) || !lstatSync(resolved).isFile()) continue;
      const text = readFileSync(resolved, 'utf8');
      const pages = splitPages(text);
      for (const [pageNum, content] of [...pages.entries()].sort((a, b) => a[0] - b[0])) {
        const haystack = `${entry.title}\n${content}`.toLowerCase();
        if (words.every((w) => haystack.includes(w.toLowerCase()))) {
          hits.push({
            doc_id: entry.doc_id,
            page: pageNum,
            title: entry.title,
            snippet: buildSnippet(content, words),
            source: 'registry',
            file: entry.file,
          });
          if (hits.length >= limit) break;
        }
      }
    }

    const trimmed = hits.slice(0, limit);
    const out = { ok: true, query, count: trimmed.length, hits: trimmed };
    emitOutput(out, asJson, (data) => {
      if (data.hits.length === 0) return `No matches for "${data.query}".`;
      return data.hits
        .map((h) => `[${str(h.source)}] ${str(h.doc_id)} p.${str(h.page)} (${str(h.title)}): ${str(h.snippet).replace(/\s+/g, ' ')}`)
        .join('\n');
    });
    return 0;
  }

  if (sub === 'toc') {
    const { values, positionals } = parseOptions(rest, ['doc-id'], ['json']);
    if (positionals.length > 0) throw new Error('evidence toc takes no positional arguments');
    const asJson = values.json === true;
    const docId = requireOpt(values['doc-id'], '--doc-id');

    const corpusDb = openCorpusIfPresent(root);
    if (corpusDb) {
      try {
        const rows = corpusDb
          .prepare('SELECT page, content FROM pages WHERE doc_id = ? ORDER BY page')
          .all(docId);
        if (rows.length > 0) {
          const pages = rows.map((row) => ({
            page: Number(row.page),
            highlights: str(row.content)
              .split(/\r?\n/)
              .map((line) => line.trim())
              .filter((line) => HEADING_OR_TABLE_RE.test(line))
              .slice(0, 10)
              .map((line) => Array.from(line).slice(0, 120).join('')),
          }));
          const out = { ok: true, doc_id: docId, source: 'corpus', pages };
          emitOutput(out, asJson, (data) => {
            const lines = [`TOC for ${data.doc_id} (${data.pages.length} pages):`];
            for (const p of data.pages) {
              lines.push(`  Page ${p.page}: ${p.highlights.length ? p.highlights.join(' | ') : '(no headings/tables)'}`);
            }
            return lines.join('\n');
          });
          return 0;
        }
      } finally {
        corpusDb.close();
      }
    }

    const { registry } = loadEvidenceRegistry(root);
    const entry = registry.entries.find((e) => e.doc_id === docId);
    if (!entry) {
      throw new Error(`Document not found: ${docId}`);
    }
    const resolved = workspacePath(root, entry.file);
    if (!existsSync(resolved) || !lstatSync(resolved).isFile()) {
      throw new Error(`Registered evidence file missing for ${docId}: ${entry.file}`);
    }
    if (!isReadableTextFile(entry.file)) {
      const out = {
        ok: true,
        doc_id: docId,
        source: 'registry',
        file: entry.file,
        citation: entry.citation,
        pages: [],
        note: 'Non-text document; inspect via `lci-ws evidence read --doc-id <DOC_ID>` or extracted rendition.',
      };
      emitOutput(out, asJson, (data) => `TOC for ${data.doc_id} (${data.file}): ${data.note}`);
      return 0;
    }

    const pagesMap = splitPages(readFileSync(resolved, 'utf8'));
    const pages = [...pagesMap.entries()]
      .sort((a, b) => a[0] - b[0])
      .map(([pageNum, content]) => ({
        page: pageNum,
        highlights: content
          .split(/\r?\n/)
          .map((line) => line.trim())
          .filter((line) => HEADING_OR_TABLE_RE.test(line))
          .slice(0, 10)
          .map((line) => Array.from(line).slice(0, 120).join('')),
      }));
    const out = { ok: true, doc_id: docId, source: 'registry', file: entry.file, pages };
    emitOutput(out, asJson, (data) => {
      const lines = [`TOC for ${data.doc_id} (${data.file}, ${data.pages.length} pages):`];
      for (const p of data.pages) {
        lines.push(`  Page ${p.page}: ${p.highlights.length ? p.highlights.join(' | ') : '(no headings/tables)'}`);
      }
      return lines.join('\n');
    });
    return 0;
  }

  if (sub === 'read-page') {
    const { values, positionals } = parseOptions(rest, ['doc-id', 'page'], ['json']);
    if (positionals.length > 0) throw new Error('evidence read-page takes no positional arguments');
    const asJson = values.json === true;
    const docId = requireOpt(values['doc-id'], '--doc-id');
    const page = parsePositiveInt(requireOpt(values.page, '--page'), 1, '--page');

    const corpusDb = openCorpusIfPresent(root);
    if (corpusDb) {
      try {
        const row = corpusDb
          .prepare('SELECT title, content FROM pages WHERE doc_id = ? AND page = ?')
          .get(docId, page);
        if (row) {
          const out = {
            ok: true,
            doc_id: docId,
            page,
            title: str(row.title),
            content: str(row.content),
            source: 'corpus',
          };
          emitOutput(out, asJson, (data) => `[${data.doc_id} Page ${data.page}] ${data.title}\n\n${data.content}`);
          return 0;
        }
      } finally {
        corpusDb.close();
      }
    }

    const { registry } = loadEvidenceRegistry(root);
    const entry = registry.entries.find((e) => e.doc_id === docId);
    if (!entry) {
      throw new Error(`Document page not found: ${docId} page=${page}`);
    }
    const resolved = workspacePath(root, entry.file);
    if (!existsSync(resolved) || !lstatSync(resolved).isFile()) {
      throw new Error(`Registered evidence file missing for ${docId}: ${entry.file}`);
    }
    if (!isReadableTextFile(entry.file)) {
      throw new Error(`Document ${docId} (${entry.file}) is binary; use "lci-ws evidence read --doc-id ${docId}" to inspect metadata/streams or extract a text rendition`);
    }
    const pagesMap = splitPages(readFileSync(resolved, 'utf8'));
    const content = pagesMap.get(page);
    if (content === undefined) {
      throw new Error(`Document page not found: ${docId} page=${page}`);
    }
    const out = {
      ok: true,
      doc_id: docId,
      page,
      title: entry.title,
      content,
      source: 'registry',
      file: entry.file,
    };
    emitOutput(out, asJson, (data) => `[${data.doc_id} Page ${data.page}] ${data.title}\n\n${data.content}`);
    return 0;
  }

  if (sub === 'read') {
    const { values, positionals } = parseOptions(
      rest,
      ['file', 'doc-id', 'page', 'sheet', 'rows', 'pointer'],
      ['json'],
    );
    if (positionals.length > 0) throw new Error('evidence read takes no positional arguments');
    const asJson = values.json === true;
    const rawFile = typeof values.file === 'string' && values.file.trim() ? values.file.trim() : undefined;
    const rawDocId = typeof values['doc-id'] === 'string' && values['doc-id'].trim() ? values['doc-id'].trim() : undefined;
    if (!rawFile && !rawDocId) {
      throw new Error('evidence read requires --file <RELPATH> or --doc-id <DOC_ID>');
    }
    if (rawFile && rawDocId) {
      throw new Error('Specify either --file or --doc-id, not both');
    }

    const pageOpt = values.page !== undefined ? parsePositiveInt(values.page, 1, '--page') : undefined;
    const sheetOpt = typeof values.sheet === 'string' && values.sheet.trim() ? values.sheet.trim() : undefined;
    const pointerOpt = typeof values.pointer === 'string' ? values.pointer : undefined;
    const hasRowsOpt = values.rows !== undefined;
    const rowRange = parseRowRange(values.rows, 1, 50);

    let resolvedPath: string | null = null;
    let relFile = '';
    let docId: string | null = rawDocId ?? null;
    let title: string | null = null;

    if (rawDocId) {
      const { registry } = loadEvidenceRegistry(root);
      const entry = registry.entries.find((e) => e.doc_id === rawDocId);
      if (entry) {
        resolvedPath = workspacePath(root, entry.file);
        relFile = toPosixRelPath(root, resolvedPath);
        title = entry.title;
      } else {
        // Fallback to indexed corpus DB if present.
        const corpusDb = openCorpusIfPresent(root);
        if (corpusDb) {
          try {
            const pagesRows = corpusDb
              .prepare('SELECT page, title, content FROM pages WHERE doc_id = ? ORDER BY page')
              .all(rawDocId);
            if (pagesRows.length > 0) {
              const availPages = pagesRows.map((r) => Number(r.page));
              const targetPage = pageOpt ?? availPages[0];
              const match = pagesRows.find((r) => Number(r.page) === targetPage);
              if (!match) {
                throw new Error(
                  `Document page not found: ${rawDocId} page=${targetPage} (available pages: ${availPages.join(', ')})`,
                );
              }
              const pageContent = str(match.content);
              const allLines = pageContent.split(/\r?\n/);
              const slicedLines = hasRowsOpt
                ? allLines.slice(rowRange.start - 1, rowRange.end).map((text, idx) => ({
                    line_number: rowRange.start + idx,
                    text,
                  }))
                : undefined;
              const out: Obj = {
                ok: true,
                source: 'corpus',
                doc_id: rawDocId,
                title: str(match.title),
                format: 'text',
                page: targetPage,
                available_pages: availPages,
                total_lines: allLines.length,
                ...(slicedLines
                  ? { row_range: [rowRange.start, Math.min(rowRange.end, allLines.length)], lines: slicedLines }
                  : { content: pageContent }),
              };
              emitOutput(out, asJson, (data) =>
                slicedLines
                  ? slicedLines.map((l) => `${l.line_number}: ${l.text}`).join('\n')
                  : `[${str(data.doc_id)} Page ${str(data.page)}] ${str(data.title)}\n\n${str(data.content)}`,
              );
              return 0;
            }
          } finally {
            corpusDb.close();
          }
        }
        throw new Error(`Document not found in evidence/registry.json or corpus: ${rawDocId}`);
      }
    } else if (rawFile) {
      resolvedPath = workspacePath(root, rawFile);
      relFile = toPosixRelPath(root, resolvedPath);
      const { registry } = loadEvidenceRegistry(root);
      const matched = registry.entries.find((e) => e.file === relFile);
      if (matched) {
        docId = matched.doc_id;
        title = matched.title;
      }
    }

    if (!resolvedPath || !existsSync(resolvedPath) || !lstatSync(resolvedPath).isFile()) {
      throw new Error(`Evidence file not found or not a regular file: ${rawFile || rawDocId}`);
    }

    const buf = readFileSync(resolvedPath);
    const digest = sha256Bytes(buf);
    const bytes = buf.length;
    const format = detectFileFormat(relFile, buf);

    const baseMeta = {
      ok: true,
      file: relFile,
      doc_id: docId,
      title: title ?? basename(relFile),
      sha256: digest,
      bytes,
      format,
    };

    if (format === 'csv' || format === 'tsv') {
      const delimiter = format === 'tsv' ? '\t' : ',';
      const parsed = parseDelimitedText(buf.toString('utf8'), delimiter);
      const headers = parsed[0] ?? [];
      const totalRows = parsed.length;
      const totalColumns = parsed.reduce((max, r) => Math.max(max, r.length), 0);
      const startIdx = Math.max(1, rowRange.start);
      const endIdx = Math.min(totalRows, rowRange.end);
      const rows = [];
      for (let r = startIdx; r <= endIdx; r++) {
        const vals = parsed[r - 1] ?? [];
        const record: Record<string, string> = {};
        if (r >= 2 && headers.length > 0) {
          for (let c = 0; c < headers.length; c++) {
            const key = headers[c] || `col_${c + 1}`;
            record[key] = vals[c] ?? '';
          }
        }
        rows.push({ row_number: r, values: vals, ...(r >= 2 ? { record } : {}) });
      }
      const out = {
        ...baseMeta,
        headers,
        total_rows: totalRows,
        total_columns: totalColumns,
        row_range: [startIdx, endIdx],
        rows,
        locator_hint: 'row=<1-based-row>, col=<header>',
      };
      emitOutput(out, asJson, (data) => {
        const lines = [
          `${data.file} (${data.format}, ${data.total_rows} rows x ${data.total_columns} cols, sha256=${data.sha256.slice(0, 12)})`,
          `Headers: ${data.headers.join(' | ')}`,
        ];
        for (const row of data.rows) {
          lines.push(`Row ${row.row_number}: ${row.values.join(' | ')}`);
        }
        return lines.join('\n');
      });
      return 0;
    }

    if (format === 'json') {
      let parsed: unknown;
      try {
        parsed = JSON.parse(buf.toString('utf8'));
      } catch (error) {
        throw new Error(`Invalid JSON in ${relFile}: ${error instanceof Error ? error.message : String(error)}`);
      }
      const pointer = pointerOpt ?? '';
      let resolvedValue = pointerOpt !== undefined ? resolveJsonPointer(parsed, pointer) : parsed;
      let slicedArrayRange: [number, number] | null = null;
      if (hasRowsOpt && Array.isArray(resolvedValue)) {
        const startIdx = Math.max(1, rowRange.start);
        const endIdx = Math.min(resolvedValue.length, rowRange.end);
        resolvedValue = resolvedValue.slice(startIdx - 1, endIdx);
        slicedArrayRange = [startIdx, endIdx];
      }
      const valueType = resolvedValue === null ? 'null' : Array.isArray(resolvedValue) ? 'array' : typeof resolvedValue;
      const out: Obj = {
        ...baseMeta,
        pointer,
        value_type: valueType,
        ...(isObj(resolvedValue) ? { top_level_keys: Object.keys(resolvedValue) } : {}),
        ...(Array.isArray(resolvedValue) ? { length: resolvedValue.length } : {}),
        ...(slicedArrayRange ? { row_range: slicedArrayRange } : {}),
        value: resolvedValue,
      };
      emitOutput(out, asJson, (data) => {
        const header = `${str(data.file)} (json pointer="${str(data.pointer)}", type=${str(data.value_type)}, sha256=${str(data.sha256).slice(0, 12)})`;
        return `${header}\n${JSON.stringify(data.value, null, 2)}`;
      });
      return 0;
    }

    if (format === 'text' || format === 'jsonl') {
      const text = buf.toString('utf8');
      const pagesMap = splitPages(text);
      const availablePages = [...pagesMap.keys()].sort((a, b) => a - b);

      if (pageOpt !== undefined) {
        const pageContent = pagesMap.get(pageOpt);
        if (pageContent === undefined) {
          throw new Error(
            `Page ${pageOpt} not found in ${relFile} (available pages: ${availablePages.join(', ') || 'none'})`,
          );
        }
        const pageLines = pageContent.split(/\r?\n/);
        if (hasRowsOpt) {
          const startIdx = Math.max(1, rowRange.start);
          const endIdx = Math.min(pageLines.length, rowRange.end);
          const lines = pageLines.slice(startIdx - 1, endIdx).map((lineText, idx) => ({
            line_number: startIdx + idx,
            text: lineText,
          }));
          const out = {
            ...baseMeta,
            page: pageOpt,
            available_pages: availablePages,
            total_lines: pageLines.length,
            row_range: [startIdx, endIdx],
            lines,
          };
          emitOutput(out, asJson, (data) =>
            [`[${data.file} Page ${data.page} lines ${data.row_range[0]}-${data.row_range[1]}]`, ...data.lines.map((l) => `${l.line_number}: ${l.text}`)].join('\n'),
          );
          return 0;
        }
        const out = {
          ...baseMeta,
          page: pageOpt,
          available_pages: availablePages,
          total_lines: pageLines.length,
          content: pageContent,
        };
        emitOutput(out, asJson, (data) => `[${data.file} Page ${data.page}]\n\n${data.content}`);
        return 0;
      }

      const allLines = text.split(/\r?\n/);
      const defaultEnd = hasRowsOpt ? rowRange.end : Math.min(allLines.length, 80);
      const startIdx = Math.max(1, rowRange.start);
      const endIdx = Math.min(allLines.length, defaultEnd);
      const lines = allLines.slice(startIdx - 1, endIdx).map((lineText, idx) => ({
        line_number: startIdx + idx,
        text: lineText,
      }));
      const out = {
        ...baseMeta,
        available_pages: availablePages,
        total_lines: allLines.length,
        row_range: [startIdx, endIdx],
        lines,
        content: lines.map((l) => l.text).join('\n'),
      };
      emitOutput(out, asJson, (data) =>
        [
          `${data.file} (${data.format}, lines ${data.row_range[0]}-${data.row_range[1]}/${data.total_lines}, sha256=${data.sha256.slice(0, 12)})`,
          ...data.lines.map((l) => `${l.line_number}: ${l.text}`),
        ].join('\n'),
      );
      return 0;
    }

    if (format === 'xlsx') {
      const xlsxInfo = inspectXlsxBuffer(buf, sheetOpt, rowRange);
      const out = { ...baseMeta, ...xlsxInfo };
      emitOutput(out, asJson, (data) => {
        const lines = [
          `${str(data.file)} (xlsx, ${str(data.bytes)} bytes, sha256=${str(data.sha256).slice(0, 12)})`,
          `Sheets: ${(asArray(data.sheets) as string[]).join(', ') || '(none)'}`,
        ];
        if (data.active_sheet) lines.push(`Active sheet: ${str(data.active_sheet)}`);
        for (const r of asArray(data.rows)) {
          const rec = asObj(r);
          lines.push(`Row ${str(rec.row_number)}: ${(asArray(rec.values) as string[]).join(' | ')}`);
        }
        if (data.parse_note) lines.push(`Note: ${str(data.parse_note)}`);
        return lines.join('\n');
      });
      return 0;
    }

    if (format === 'pdf') {
      const pdfInfo = inspectPdfBuffer(buf, pageOpt);
      const out = { ...baseMeta, ...pdfInfo };
      emitOutput(out, asJson, (data) => {
        const lines = [
          `${str(data.file)} (pdf v${str(data.pdf_version || '?')}, ~${str(data.estimated_pages)} pages, ${str(data.bytes)} bytes, sha256=${str(data.sha256).slice(0, 12)})`,
          `Extractable text available: ${String(data.extractable_text_available)}`,
        ];
        if (typeof data.extracted_text_preview === 'string' && data.extracted_text_preview) {
          lines.push('', data.extracted_text_preview);
        } else {
          lines.push('No uncompressed/FlateDecode literal text extracted; use a local reader:');
          for (const rec of asArray(data.recommended_local_readers)) {
            lines.push(`  - ${str(rec)}`);
          }
        }
        return lines.join('\n');
      });
      return 0;
    }

    if (format.startsWith('image/')) {
      const imgInfo = inspectImageBuffer(buf, format);
      const out = { ...baseMeta, ...imgInfo };
      emitOutput(out, asJson, (data) => {
        const dims = isObj(data.dimensions) ? `${str(data.dimensions.width)}x${str(data.dimensions.height)}` : 'unknown';
        return `${str(data.file)} (${str(data.format)}, ${dims}, ${str(data.bytes)} bytes, sha256=${str(data.sha256).slice(0, 12)}) — binary image; use local OCR or visual inspection.`;
      });
      return 0;
    }

    const out = {
      ...baseMeta,
      extractable_text_available: false,
      recommended_local_readers: ['Inspect binary format with Python standard library or appropriate local reader'],
    };
    emitOutput(
      out,
      asJson,
      (data) => `${data.file} (${data.format}, ${data.bytes} bytes, sha256=${data.sha256.slice(0, 12)}) — binary file.`,
    );
    return 0;
  }

  if (sub === 'register') {
    const { values, positionals } = parseOptions(
      rest,
      ['file', 'doc-id', 'title', 'url', 'citation'],
      ['json'],
    );
    if (positionals.length > 0) throw new Error('evidence register takes no positional arguments');
    const asJson = values.json === true;
    const file = requireOpt(values.file, '--file');
    const res = registerEvidenceFile(root, {
      file,
      docId: typeof values['doc-id'] === 'string' ? values['doc-id'] : undefined,
      title: typeof values.title === 'string' ? values.title : undefined,
      url: typeof values.url === 'string' ? values.url : undefined,
      citation: typeof values.citation === 'string' ? values.citation : undefined,
    });
    const out = { ok: true, ...res };
    emitOutput(
      out,
      asJson,
      (data) =>
        `Registered ${data.entry.doc_id}: ${data.entry.file} (${data.entry.bytes} bytes, sha256=${data.entry.sha256})`,
    );
    return 0;
  }

  if (sub === 'verify') {
    const { values, positionals } = parseOptions(rest, [], ['json']);
    if (positionals.length > 0) throw new Error('evidence verify takes no positional arguments');
    const asJson = values.json === true;
    const report = verifyEvidenceRegistry(root);
    emitOutput(report, asJson, (data) => {
      if (data.ok) return `Evidence registry OK: ${data.checked} file(s) verified.`;
      const lines = [`Evidence verification FAILED: ${data.issues.length} issue(s) across ${data.checked} entry(ies):`];
      for (const issue of data.issues) {
        lines.push(`- [${issue.code}] ${issue.doc_id} (${issue.file}): ${issue.message}`);
      }
      return lines.join('\n');
    });
    return report.ok ? 0 : 1;
  }

  // sub === 'fetch'
  const { values, positionals } = parseOptions(rest, ['url', 'doc-id', 'title', 'query'], ['json']);
  if (positionals.length > 0) throw new Error('evidence fetch takes no positional arguments');
  const asJson = values.json === true;
  const rawUrl = requireOpt(values.url, '--url');
  const requestedUrl = validateHttpUrl(rawUrl);
  const requestedDocId = typeof values['doc-id'] === 'string' && values['doc-id'].trim() ? values['doc-id'].trim() : undefined;
  const requestedTitle = typeof values.title === 'string' && values.title.trim() ? values.title.trim() : undefined;
  const requestedQuery = typeof values.query === 'string' && values.query.trim() ? values.query.trim() : undefined;

  const proxyUrl = process.env.LCI_BENCH_RESEARCH_PROXY_URL?.trim();
  if (!proxyUrl) {
    const errPayload = {
      ok: false,
      code: 'research_proxy_unavailable',
      failure_class: 'technical_fetch_failure' as FetchFailureClass,
      url: requestedUrl,
      message: 'Research proxy is unavailable (LCI_BENCH_RESEARCH_PROXY_URL is not set).',
    };
    emitOutput(
      errPayload,
      asJson,
      (data) => `Evidence fetch FAILED [${data.code}]: ${data.message}`,
    );
    return 1;
  }

  const endpoint = `${proxyUrl.replace(/\/+$/, '')}/research/fetch`;
  const reqBody = {
    url: requestedUrl,
    ...(requestedDocId ? { doc_id: requestedDocId } : {}),
    ...(requestedTitle ? { title: requestedTitle } : {}),
    ...(requestedQuery ? { query: requestedQuery } : {}),
  };

  let response: Response;
  try {
    response = await fetch(endpoint, {
      method: 'POST',
      headers: {
        'content-type': 'application/json',
        accept: 'application/json, */*',
      },
      body: JSON.stringify(reqBody),
    });
  } catch (error) {
    const errPayload = {
      ok: false,
      code: 'research_proxy_error',
      failure_class: 'technical_fetch_failure' as FetchFailureClass,
      url: requestedUrl,
      message: `Failed to contact research proxy at ${endpoint}: ${error instanceof Error ? error.message : String(error)}`,
    };
    emitOutput(
      errPayload,
      asJson,
      (data) => `Evidence fetch FAILED [${data.code}]: ${data.message}`,
    );
    return 1;
  }

  const respContentType = response.headers.get('content-type') ?? '';
  if (respContentType.toLowerCase().includes('application/json')) {
    let payload: Obj;
    try {
      payload = asObj(await response.json());
    } catch {
      const errPayload = {
        ok: false,
        code: 'research_fetch_failed',
        failure_class: 'technical_fetch_failure' as FetchFailureClass,
        status: response.status,
        url: requestedUrl,
        message: `Research proxy returned invalid JSON (HTTP ${response.status}).`,
      };
      emitOutput(
        errPayload,
        asJson,
        (data) => `Evidence fetch FAILED [${data.code}] (HTTP ${data.status}): ${data.message}`,
      );
      return 1;
    }
    if (!response.ok || payload.ok === false) {
      const code = str(payload.code) || 'research_fetch_failed';
      const failureClass = normalizeFailureClass(payload.failure_class, response.status, code);
      const errPayload = {
        ok: false,
        code,
        failure_class: failureClass,
        status: response.status,
        status_code: typeof payload.status_code === 'number' ? payload.status_code : response.status,
        url: requestedUrl,
        final_url: typeof payload.final_url === 'string' ? payload.final_url : requestedUrl,
        redirects: Array.isArray(payload.redirects) ? payload.redirects : [],
        deny_reason: typeof payload.deny_reason === 'string' ? payload.deny_reason : null,
        message: str(payload.message || payload.error) || `Research proxy returned HTTP ${response.status}`,
      };
      emitOutput(
        errPayload,
        asJson,
        (data) => `Evidence fetch FAILED [${data.code}] (HTTP ${data.status}): ${data.message} [failure_class=${data.failure_class}]`,
      );
      return 1;
    }

    const effectiveDocId =
      requestedDocId || (typeof payload.doc_id === 'string' && payload.doc_id.trim() ? payload.doc_id.trim() : undefined);
    const effectiveContentType = str(payload.content_type) || 'application/octet-stream';
    const effectiveFinalUrl =
      typeof payload.final_url === 'string' && payload.final_url.trim() ? payload.final_url.trim() : requestedUrl;
    const effectiveRetrievedAt =
      typeof payload.retrieved_at_utc === 'string' && payload.retrieved_at_utc.trim()
        ? payload.retrieved_at_utc.trim()
        : new Date().toISOString();

    let savedRelPath: string;
    let fileSha256: string;
    if (typeof payload.content_base64 === 'string') {
      const data = Buffer.from(payload.content_base64, 'base64');
      const digest = sha256Bytes(data);
      const fileName = deriveFetchedFilename(
        effectiveFinalUrl,
        effectiveContentType,
        typeof payload.filename === 'string' ? payload.filename : undefined,
        digest,
        effectiveDocId,
      );
      const dest = workspacePath(root, join('evidence', 'fetched', fileName));
      fileSha256 = atomicWriteBytes(dest, data);
      savedRelPath = toPosixRelPath(root, dest);
    } else if (typeof payload.content === 'string') {
      const data = Buffer.from(payload.content, 'utf8');
      const digest = sha256Bytes(data);
      const fileName = deriveFetchedFilename(
        effectiveFinalUrl,
        str(payload.content_type) || 'text/plain',
        typeof payload.filename === 'string' ? payload.filename : undefined,
        digest,
        effectiveDocId,
      );
      const dest = workspacePath(root, join('evidence', 'fetched', fileName));
      fileSha256 = atomicWriteBytes(dest, data);
      savedRelPath = toPosixRelPath(root, dest);
    } else if (typeof payload.file === 'string' && payload.file.trim()) {
      const existing = workspacePath(root, payload.file.trim());
      if (!existsSync(existing) || !lstatSync(existing).isFile()) {
        throw new Error(`Research proxy returned missing file path: ${payload.file}`);
      }
      savedRelPath = toPosixRelPath(root, existing);
      fileSha256 = sha256File(existing);
    } else {
      throw new Error('Research proxy JSON response missing content, content_base64, or file');
    }

    if (typeof payload.sha256 === 'string' && SHA256_RE.test(payload.sha256) && payload.sha256 !== fileSha256) {
      throw new Error(`Evidence digest mismatch between research proxy (${payload.sha256}) and written file (${fileSha256})`);
    }

    const reg = registerEvidenceFile(root, {
      file: savedRelPath,
      docId: effectiveDocId,
      title: requestedTitle || (typeof payload.title === 'string' && payload.title.trim() ? payload.title.trim() : undefined),
      url: requestedUrl,
      finalUrl: effectiveFinalUrl,
      contentType: effectiveContentType,
      retrievedAtUtc: effectiveRetrievedAt,
      query: requestedQuery,
      citation: typeof payload.citation === 'string' ? payload.citation : undefined,
    });
    const out = {
      ok: true,
      fetched: true,
      failure_class: 'ok' as FetchFailureClass,
      proxy_status: response.status,
      status_code: typeof payload.status_code === 'number' ? payload.status_code : response.status,
      url: requestedUrl,
      final_url: effectiveFinalUrl,
      redirects: Array.isArray(payload.redirects) ? payload.redirects : [],
      content_type: effectiveContentType,
      retrieved_at_utc: effectiveRetrievedAt,
      cache_hit: payload.cache_hit === true,
      sha256: fileSha256,
      ...reg,
    };
    emitOutput(
      out,
      asJson,
      (data) => `Fetched and registered ${data.entry.doc_id}: ${data.entry.file} (sha256=${data.sha256})`,
    );
    return 0;
  }

  if (!response.ok) {
    const text = (await response.text()).slice(0, 300);
    const code = 'research_fetch_failed';
    const failureClass = normalizeFailureClass(undefined, response.status, code);
    const errPayload = {
      ok: false,
      code,
      failure_class: failureClass,
      status: response.status,
      url: requestedUrl,
      message: text || `Research proxy returned HTTP ${response.status}`,
    };
    emitOutput(
      errPayload,
      asJson,
      (data) => `Evidence fetch FAILED [${data.code}] (HTTP ${data.status}): ${data.message} [failure_class=${data.failure_class}]`,
    );
    return 1;
  }

  const data = Buffer.from(await response.arrayBuffer());
  const digest = sha256Bytes(data);
  const disposition = response.headers.get('content-disposition') ?? '';
  const filenameMatch = disposition.match(/filename="?([^";\r\n]+)"?/i);
  const fileName = deriveFetchedFilename(
    requestedUrl,
    respContentType,
    filenameMatch?.[1],
    digest,
    requestedDocId,
  );
  const dest = workspacePath(root, join('evidence', 'fetched', fileName));
  const fileSha256 = atomicWriteBytes(dest, data);
  const savedRelPath = toPosixRelPath(root, dest);
  const nowIso = new Date().toISOString();
  const reg = registerEvidenceFile(root, {
    file: savedRelPath,
    docId: requestedDocId,
    title: requestedTitle,
    url: requestedUrl,
    finalUrl: requestedUrl,
    contentType: respContentType || 'application/octet-stream',
    retrievedAtUtc: nowIso,
    query: requestedQuery,
  });
  const out = {
    ok: true,
    fetched: true,
    failure_class: 'ok' as FetchFailureClass,
    proxy_status: response.status,
    status_code: response.status,
    url: requestedUrl,
    final_url: requestedUrl,
    redirects: [],
    content_type: respContentType || 'application/octet-stream',
    retrieved_at_utc: nowIso,
    sha256: fileSha256,
    ...reg,
  };
  emitOutput(
    out,
    asJson,
    (d) => `Fetched and registered ${d.entry.doc_id}: ${d.entry.file} (sha256=${d.sha256})`,
  );
  return 0;
}
