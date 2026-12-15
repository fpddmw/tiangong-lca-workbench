import { existsSync, lstatSync, readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { validateManifestDocument } from './validate.ts';
import {
  atomicWriteJson,
  emitOutput,
  extractDatasetSummary,
  KIND_TO_CATEGORY,
  parseOptions,
  requireOpt,
  sha256File,
  stripPlatformFields,
  toPosixRelPath,
  workspacePath,
} from './types.ts';

export function stageCommand(root: string, args: string[]): number {
  const { values, positionals } = parseOptions(args, ['input'], ['json']);
  if (positionals.length > 0) {
    throw new Error(`Unexpected positional arguments for stage: ${positionals.join(' ')}`);
  }
  const asJson = values.json === true;
  const inputArg = requireOpt(values.input, '--input');
  const inputPath = workspacePath(root, inputArg);
  if (!existsSync(inputPath) || !lstatSync(inputPath).isFile()) {
    throw new Error(`Input dataset file not found: ${inputArg}`);
  }

  const raw: unknown = JSON.parse(readFileSync(inputPath, 'utf8'));
  const cleaned = stripPlatformFields(raw);
  const summary = extractDatasetSummary(cleaned, toPosixRelPath(root, inputPath));
  const category = KIND_TO_CATEGORY[summary.kind];
  const dest = workspacePath(
    root,
    join('staging', category, `${summary.uuid}_${summary.version}.json`),
    join(root, 'staging'),
  );
  const sha256 = atomicWriteJson(dest, summary.payload);
  const relDest = toPosixRelPath(root, dest);

  const out = {
    ok: true,
    staged: true,
    key: summary.key,
    path: relDest,
    sha256,
  };
  emitOutput(out, asJson, (data) => `Staged ${data.key} -> ${data.path} (sha256=${data.sha256})`);
  return 0;
}

export function listStagedCommand(root: string, args: string[]): number {
  const { values, positionals } = parseOptions(args, [], ['json']);
  if (positionals.length > 0) {
    throw new Error(`Unexpected positional arguments for list-staged: ${positionals.join(' ')}`);
  }
  const asJson = values.json === true;
  const stagingDir = join(root, 'staging');
  const staged: {
    key: string;
    kind: string;
    uuid: string;
    version: string;
    path: string;
    sha256: string;
  }[] = [];

  if (existsSync(stagingDir) && lstatSync(stagingDir).isDirectory()) {
    const files: string[] = [];
    for (const entry of readdirSync(stagingDir, { recursive: true, withFileTypes: true })) {
      if (!entry.name.endsWith('.json') || entry.isDirectory()) continue;
      const full = join(entry.parentPath, entry.name);
      const safe = workspacePath(root, full, stagingDir);
      if (!lstatSync(safe).isFile()) continue;
      files.push(safe);
    }
    files.sort();
    for (const file of files) {
      const rel = toPosixRelPath(root, file);
      const raw: unknown = JSON.parse(readFileSync(file, 'utf8'));
      const summary = extractDatasetSummary(raw, rel);
      staged.push({
        key: summary.key,
        kind: summary.kind,
        uuid: summary.uuid,
        version: summary.version,
        path: rel,
        sha256: sha256File(file),
      });
    }
  }

  const out = { ok: true, count: staged.length, staged };
  emitOutput(out, asJson, (data) => {
    if (data.staged.length === 0) return 'No staged datasets.';
    return data.staged.map((s) => `${s.key}  ${s.path}  sha256=${s.sha256.slice(0, 12)}`).join('\n');
  });
  return 0;
}

export function saveManifestCommand(root: string, args: string[]): number {
  const { values, positionals } = parseOptions(args, ['input'], ['json']);
  if (positionals.length > 0) {
    throw new Error(`Unexpected positional arguments for save-manifest: ${positionals.join(' ')}`);
  }
  const asJson = values.json === true;
  const inputArg = requireOpt(values.input, '--input');
  const inputPath = workspacePath(root, inputArg);
  if (!existsSync(inputPath) || !lstatSync(inputPath).isFile()) {
    throw new Error(`Manifest input file not found: ${inputArg}`);
  }

  const raw: unknown = JSON.parse(readFileSync(inputPath, 'utf8'));
  const issues = validateManifestDocument(raw, {
    root,
    manifestPath: toPosixRelPath(root, inputPath),
  });
  if (issues.length > 0) {
    const errOut = { ok: false, saved: false, issues };
    emitOutput(errOut, asJson, (data) => {
      const lines = [`Invalid submission_manifest.json (${data.issues.length} error(s)):`];
      for (const issue of data.issues) {
        lines.push(`- [${issue.code}] ${issue.pointer ?? '/'}: ${issue.message}`);
      }
      return lines.join('\n');
    });
    return 1;
  }

  const dest = workspacePath(root, 'submission_manifest.json');
  const sha256 = atomicWriteJson(dest, raw);
  const out = {
    ok: true,
    saved: true,
    path: 'submission_manifest.json',
    sha256,
  };
  emitOutput(out, asJson, (data) => `Saved ${data.path} (sha256=${data.sha256})`);
  return 0;
}
