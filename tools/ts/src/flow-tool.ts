import { spawnSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { basename, dirname, join, resolve } from 'node:path';
import { checkFlowMethodologyAndBilingual, checkNativeDatasetHygiene } from './content-hygiene.ts';
import { candidateRedlines, loadGuardrails } from './guardrails.ts';
import type { Guardrails } from './guardrails.ts';
import { keyOf, nestedReferences, REFERENCE_TYPES, summarize } from './references.ts';
import { dataset, openStore } from './store-cli.ts';
import { array, at, isObj, jsonOut, lower, obj, options, required, str, UUID, VERSION, workspacePath } from './types.ts';
import type { Obj } from './types.ts';

const schema = 'tiangong-lca-workbench.flow-tool.v1';
const cliRelative = 'node_modules/@tiangong-lca/cli/bin/tiangong-lca.js';
type SDKAdapter = {
  loadSdk(entry: string): { sdk: unknown; sdkRoot: string };
  buildFlowFromSpec(sdk: unknown, sdkRoot: string, spec: Obj): Obj;
  normalizeUpdateFlow(sdk: unknown, sdkRoot: string, input: Obj): Obj;
  validateFlowDocument(sdk: unknown, doc: Obj, label: string): Obj;
};

function runtime(root: string) {
  const mounted = join(root, '.toolchain/tiangong-lca');
  const local = join(mounted, cliRelative);
  const explicit = process.env.LCI_BENCH_TIANGONG_CLI_ENTRY;
  const sibling = resolve(import.meta.dirname, '../../../../tiangong-lca-workbench/installation/cli', cliRelative);
  const entry = existsSync(local) ? local : explicit || sibling;
  const metadata = obj(JSON.parse(readFileSync(join(dirname(entry), '../package.json'), 'utf8')));
  if (metadata.name !== '@tiangong-lca/cli' || metadata.version !== '0.4.5') throw new Error('The offline Flow tool requires @tiangong-lca/cli@0.4.5');
  const node = existsSync(join(mounted, 'bin/node')) ? join(mounted, 'bin/node') : process.execPath;
  return { node, entry, metadata, cwd: existsSync(mounted) ? mounted : dirname(entry) };
}

type Runtime = ReturnType<typeof runtime>;

function official(rt: Runtime, args: string[]) {
  const temp = tmpdir();
  const result = spawnSync(rt.node, ['--no-warnings', rt.entry, ...args, '--json'], { cwd: rt.cwd,
    env: { PATH: '/usr/bin:/bin', HOME: temp, TMPDIR: temp }, encoding: 'utf8', timeout: 30_000, maxBuffer: 16 * 1024 * 1024 });
  if (result.error) throw result.error;
  if (result.status === null) throw new Error(`Official CLI stopped: ${result.signal}`);
  let body: Obj = {};
  if (result.stdout.trim().startsWith('{')) body = obj(JSON.parse(result.stdout));
  return { result, body };
}

function auditReferences(root: string, doc: Obj) {
  const db = openStore(root);
  try {
    const candidate = summarize(doc, "<candidate>");
    const latestVersion = db.prepare('SELECT MAX(version) AS version FROM entities WHERE kind=? AND uuid=?');
    const checks: Obj[] = [];
    const blockers: Obj[] = [];
    for (const [path, ref] of nestedReferences(doc)) {
      const kind = REFERENCE_TYPES[lower(ref['@type'])];
      const id = lower(ref['@refObjectId']), version = str(ref['@version']).trim();
      const table = kind ? kind === 'flowproperty' ? 'flowproperties' : `${kind}s` : null;
      let status: string;
      let latest_version: unknown = null, exact_version: string | null = null;
      if (!kind || !UUID.test(id)) status = 'unsupported_type';
      else if (!VERSION.test(version)) status = version ? 'missing_version' : 'version_missing';
      else {
        const exact = keyOf(kind, id, version) === candidate.key ? doc : dataset(db, kind, id, version, root);
        latest_version = [latestVersion.get(kind, id)?.version, exact ? version : null].filter(v => typeof v === 'string').sort().at(-1) ?? null;
        exact_version = exact ? version : null;
        status = exact ? 'ok' : latest_version ? 'missing_version' : 'missing_dataset';
      }
      const subject = `${table || 'unknown'}:${id}@${version || '?'}`;
      const message = status === 'ok' ? `Exact local reference resolved: ${subject}.` : `Local reference ${status}: ${subject}.`;
      const shared = { row_index: 0, role: 'reference', path, table, id, version: version || null, latest_version, message };
      const description = ref['common:shortDescription'];
      const label = Array.isArray(description) ? description.find(row => isObj(row) && row['#text']) : description;
      checks.push({ ...shared, type: ref['@type'] ?? null, exact_version, exact_source_url: null, latest_source_url: null,
        short_description: typeof label === 'string' ? label : at(label, '#text') ?? null, status });
      if (status !== 'ok') blockers.push({ ...shared, code: status, severity: 'error' });
    }
    const count = (field: string) => checks.reduce<Record<string, number>>((counts, check) => {
      const key = str(check[field]);
      if (key) counts[key] = (counts[key] ?? 0) + 1;
      return counts;
    }, {});
    return { status: blockers.length ? 'failed' : 'passed', rootPolicy: 'candidate', blockers, checks,
      observedAt: new Date().toISOString(), counts: { rows: 1, references: checks.length, checked: checks.length, blockers: blockers.length,
        by_status: count('status'), by_table: count('table') } };
  } finally { db.close(); }
}

function unwrap(raw: Obj): Obj {
  for (const value of [raw, raw.content, at(raw, 'data', 'content'), at(raw, 'data', 'record', 'content')]) {
    if (isObj(at(value, 'flowDataSet'))) return obj(value);
  }
  throw new Error('Input JSON does not contain a valid flowDataSet body.');
}

function cliValidate(rt: Runtime, root: string, path: string, doc: Obj, requested: string[]) {
  const checks = [...new Set(requested)].filter(check => check !== 'references');
  if (!checks.length) checks.push('schema', 'business');
  const { result, body } = official(rt, ['dataset', 'flow', 'validate', '--input', path, '--checks', checks.join(',')]);
  const validation = obj(at(body, 'data', 'validation'));
  const native = checkNativeDatasetHygiene(doc, basename(path));
  const issues = [...array(validation.issues), ...native];
  let status = str(validation.status ?? body.status ?? 'error');
  let outcome = body.outcome ?? null;
  const references = requested.includes('references') ? auditReferences(root, doc) : undefined;
  if (native.length || references?.status === 'failed') { status = 'failed'; outcome = 'validation_failed'; }
  const passed = result.status === 0 && body.status === 'completed' && outcome === 'validation_passed' && status === 'passed' && !issues.length && Number(validation.issue_count) === 0;
  return { passed, exit_code: result.status || (passed ? 0 : 1), status, outcome,
    issue_count: native.length ? issues.length : validation.issue_count ?? issues.length, issues,
    validation_layers: obj(validation.validation_layers), stderr: result.stderr.trim(), ...(references ? { references } : {}) };
}

function runValidation(rt: Runtime, sdk: unknown, adapter: SDKAdapter, root: string, rules: Guardrails,
  paths: string[], mode: string, checks: string[], scratch: string) {
  const files = paths.map((file, index) => {
    const raw = obj(JSON.parse(readFileSync(file, 'utf8')));
    const doc = unwrap(raw);
    const sdkResult = adapter.validateFlowDocument(sdk, raw, file);
    const input = raw === doc ? file : join(scratch, `unwrapped-${index}.json`);
    if (input !== file) writeFileSync(input, JSON.stringify(doc));
    const cli = cliValidate(rt, root, input, doc, checks);
    const hygiene = checkFlowMethodologyAndBilingual(doc, file, mode);
    const redline_issues = candidateRedlines(summarize(doc, file), rules);
    const ok = sdkResult.ok === true && cli.passed && !hygiene.issues.length && !redline_issues.length;
    return { file, ok, sdk: sdkResult, cli, hygiene_issues: hygiene.issues, hygiene_warnings: hygiene.warnings, redline_issues };
  });
  const passed = files.filter(file => file.ok).length;
  return { schema, action: 'validate', mode, runtime: { package: rt.metadata.name, version: rt.metadata.version },
    ok: passed === files.length, total: files.length, passed, failed: files.length - passed, files };
}

function writeOutput(output: string, doc: Obj): void {
  mkdirSync(dirname(output), { recursive: true });
  const temp = join(dirname(output), `.${basename(output)}.${randomUUID()}.tmp`);
  try {
    writeFileSync(temp, `${JSON.stringify(doc, null, 2)}\n`, { flag: 'wx', flush: true });
    renameSync(temp, output);
  } finally { rmSync(temp, { force: true }); }
}

export async function flowCommand(root: string, args: string[]): Promise<number> {
  const [command, ...argv] = args;
  if (!['contract', 'build', 'update', 'validate'].includes(command)) throw new Error('Expected flow contract, build, update or validate');
  const flowOptions: Record<string, string[]> = { contract: ['role'], build: ['role', 'spec', 'output'],
    update: ['role', 'input', 'patch', 'output', 'mode'], validate: ['role', 'mode', 'checks'] };
  const { values, positionals } = options(argv, flowOptions[command], ['json']);
  if (values.role && !['research', 'editor', 'manager'].includes(str(values.role))) throw new Error('Unknown CLI role');
  const mode = str(values.mode) || 'authoring';
  if (!['authoring', 'in_place_update'].includes(mode)) throw new Error(`Unsupported mode: ${mode}`);
  if ((command === 'validate') !== (positionals.length > 0)) throw new Error('Flow validate requires one or more input paths');
  const rt = runtime(root);
  if (command === 'contract') {
    const { result } = official(rt, ['dataset', 'flow', 'contract', '--include', 'schema,methodology,ruleset']);
    process.stdout.write(result.stdout);
    process.stderr.write(result.stderr);
    return result.status ?? 2;
  }
  const adapter = await import(new URL('../../dataset_checks/tidas_flow_sdk.mjs', import.meta.url).href) as SDKAdapter;
  const { sdk, sdkRoot } = adapter.loadSdk(rt.entry);
  const rules = loadGuardrails(root);
  const scratch = mkdtempSync(join(tmpdir(), 'lci-flow-'));
  try {
    if (command === 'validate') {
      const report = runValidation(rt, sdk, adapter, root, rules, positionals.map(path => workspacePath(root, path)), mode,
        str(values.checks || 'schema,business').split(',').map(token => token.trim()).filter(Boolean), scratch);
      jsonOut(report);
      return report.ok ? 0 : 1;
    }
    const output = workspacePath(root, required(values.output, '--output'), join(root, 'staging'));
    const load = (value: string | boolean | undefined, label: string) => obj(JSON.parse(readFileSync(workspacePath(root, required(value, label)), 'utf8')));
    const doc = command === 'build' ? adapter.buildFlowFromSpec(sdk, sdkRoot, load(values.spec, '--spec'))
      : adapter.normalizeUpdateFlow(sdk, sdkRoot, { existing: unwrap(load(values.input, '--input')), patch: load(values.patch, '--patch') });
    const candidate = join(scratch, 'candidate.json');
    writeFileSync(candidate, JSON.stringify(doc));
    const report = runValidation(rt, sdk, adapter, root, rules, [candidate], mode, ['schema', 'business'], scratch);
    if (report.ok) writeOutput(output, doc);
    jsonOut(report.ok ? { ...report, action: command, output } : report);
    return report.ok ? 0 : 1;
  } finally { rmSync(scratch, { recursive: true, force: true }); }
}
