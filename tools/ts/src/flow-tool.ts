import { spawnSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { basename, dirname, join, resolve } from 'node:path';
import { checkFlowMethodologyAndBilingual, checkNativeDatasetHygiene } from './content-hygiene.ts';
import { candidateRedlines, loadGuardrails } from './guardrails.ts';
import type { Guardrails } from './guardrails.ts';
import { keyOf, nestedReferences, REFERENCE_TYPES, summarize } from './references.ts';
import { dataset, openStore } from './store-cli.ts';
import { array, at, isObj, jsonOut, lower, obj, options, required, resolveExistingPrefix, str, UUID, VERSION, workspacePath } from './types.ts';
import type { Obj } from './types.ts';

const schema = 'tiangong-lca-workbench.flow-tool.v1';
const cliVersion = '0.4.6';
const cliRelative = 'node_modules/@tiangong-lca/cli/bin/tiangong-lca.js';
type SDKAdapter = {
  loadSdk(entry: string): { sdk: unknown; sdkRoot: string };
  buildFlowFromSpec(sdk: unknown, sdkRoot: string, spec: Obj): Obj;
  normalizeUpdateFlow(sdk: unknown, sdkRoot: string, input: Obj): Obj;
  validateFlowDocument(sdk: unknown, doc: Obj, label: string): Obj;
};

function findFallbackCliEntry(): string | undefined {
  const roots = [
    resolve(import.meta.dirname, '../../..'),
    resolve(import.meta.dirname, '../../../../tiangong-lca-workbench'),
  ];
  const rels = [
    join(`.toolchain/cli/${cliVersion}`, cliRelative),
    join(`.toolchain/package-tools/cli-${cliVersion}`, cliRelative),
    join('installation/cli', cliRelative),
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

function runtime(root: string) {
  const mounted = join(root, '.toolchain/tiangong-lca');
  const local = join(mounted, cliRelative);
  const sandboxEnv = process.env.LCI_BENCH_SCIENCE_SANDBOX;
  const inSandbox = Boolean(sandboxEnv && resolveExistingPrefix(sandboxEnv) === root);
  const explicit = process.env.LCI_BENCH_TIANGONG_CLI_ENTRY;
  const entry = existsSync(local) ? local : (!inSandbox ? explicit || findFallbackCliEntry() : undefined);
  if (!entry || !existsSync(entry)) throw new Error(`The offline Flow tool requires @tiangong-lca/cli@${cliVersion}`);
  const metadata = obj(JSON.parse(readFileSync(join(dirname(entry), '../package.json'), 'utf8')));
  if (metadata.name !== '@tiangong-lca/cli' || metadata.version !== cliVersion) {
    throw new Error(`The offline Flow tool requires @tiangong-lca/cli@${cliVersion}`);
  }
  const mountedNode = join(mounted, 'bin/node');
  const node = existsSync(mountedNode)
    ? mountedNode
    : findFallbackNodeBinary(root, inSandbox) ?? process.execPath;
  return { node, entry, metadata, cwd: existsSync(mounted) ? mounted : dirname(entry) };
}

type Runtime = ReturnType<typeof runtime>;

function official(rt: Runtime, args: string[]) {
  const temp = tmpdir();
  const result = spawnSync(rt.node, ['--no-warnings', rt.entry, ...args, '--json'], { cwd: rt.cwd,
    env: { PATH: '/usr/bin:/bin', HOME: temp, TMPDIR: temp, NO_NETWORK: '1' }, encoding: 'utf8', timeout: 30_000, maxBuffer: 16 * 1024 * 1024 });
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
  for (const value of [
    raw, raw.json_ordered, raw.jsonOrdered, raw.content,
    at(raw, 'data', 'json_ordered'), at(raw, 'data', 'jsonOrdered'),
    at(raw, 'data', 'content'), at(raw, 'data', 'record', 'content'),
  ]) {
    if (isObj(at(value, 'flowDataSet'))) return obj(value);
  }
  throw new Error('Input JSON does not contain a valid flowDataSet body.');
}

function cliValidate(rt: Runtime, root: string, path: string, doc: Obj, requested: string[], scratch: string) {
  const checks = [...new Set(requested)].filter(check => check !== 'references');
  if (!checks.length) checks.push('schema', 'business');
  const fullOut = join(scratch, `val-${randomUUID()}.json`);
  const { result, body } = official(rt, ['dataset', 'flow', 'validate', '--input', path, '--checks', checks.join(','), '--output', fullOut, '--force']);
  const preview = obj(at(body, 'data', 'validation'));
  let validation = preview;
  if (existsSync(fullOut)) {
    try {
      const parsed: unknown = JSON.parse(readFileSync(fullOut, 'utf8'));
      const keys = ['id', 'version', 'type', 'status', 'issue_count', 'payload_sha256'] as const;
      if (isObj(parsed) && keys.every(key => parsed[key] === preview[key])) validation = parsed;
    } catch {
      // Keep preview if artifact cannot be parsed.
    }
  }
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
    const sdkResult = adapter.validateFlowDocument(sdk, doc, file);
    const input = raw === doc ? file : join(scratch, `unwrapped-${index}.json`);
    if (input !== file) writeFileSync(input, JSON.stringify(doc));
    const cli = cliValidate(rt, root, input, doc, checks, scratch);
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

function candidateProcesses(root: string, args: string[]): number {
  const { values, positionals } = options(args, ['uuid', 'version', 'direction'], ['json']);
  const id = lower(values.uuid), version = str(values.version), direction = str(values.direction || 'Output');
  if (!UUID.test(id) || !VERSION.test(version) || !['Input', 'Output'].includes(direction) || positionals.length)
    throw new Error('Supply --uuid, --version and optionally --direction Input|Output');
  const requested = keyOf('flow', id, version);
  const db = openStore(root);
  try {
    const flow = dataset(db, 'flow', id, version, root);
    const kind = lower(at(flow, 'flowDataSet', 'modellingAndValidation', 'LCIMethod', 'typeOfDataSet'));
    const compatible = direction === 'Input' ? kind === 'waste flow' : kind === 'product flow';
    const rows = db.prepare(`
      SELECT DISTINCT e.key, e.name_zh, e.name_en, e.location, p.payload_json
      FROM edges x JOIN entities e ON e.key=x.src_key JOIN payloads p ON p.key=e.key
      WHERE x.target_key LIKE ? AND e.kind='process' ORDER BY e.key`
    ).all('flow/' + id + '@%');
    const candidates: Obj[] = [];
    for (const row of rows) {
      const body = obj(JSON.parse(str(row.payload_json)).processDataSet);
      const info = obj(body.processInformation);
      const qrefs = array(at(info,'quantitativeReference','referenceToReferenceFlow')).map(str);
      const ports = array(at(body, 'exchanges', 'exchange')).map(obj);
      const refCount = ports.filter(p => qrefs.includes(str(p['@dataSetInternalID']))).length;
      const matches = ports.filter(p => lower(at(p,'referenceToFlowDataSet','@refObjectId')) === id);
      const metadata = obj(at(info, 'dataSetInformation', 'name'));
      for (const p of matches) {
        const v = str(at(p,'referenceToFlowDataSet','@version'));
        const portId = str(p['@dataSetInternalID']);
        const ref = portId !== '' && qrefs.includes(portId);
        const raw = p.resultingAmount;
        const positive = (typeof raw === 'number' || typeof raw === 'string') &&
          /^\+?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/.test(str(raw).trim()) &&
          Number.isFinite(Number(raw)) && Number(raw) > 0;
        const duplicateId = ports.filter(x => str(x['@dataSetInternalID']) === portId).length !== 1;
        const allocationLinks = !portId || duplicateId || p.exchangeDirection !== 'Output' ? [] :
          ports.flatMap(x => array(at(x,'allocations','allocation')).map(obj)
            .filter(a => str(a['@internalReferenceToCoProduct']) === portId)
            .map(a => ({
              exchange_id: str(x['@dataSetInternalID']), exchange_direction: x.exchangeDirection,
              flow_uuid: at(x,'referenceToFlowDataSet','@refObjectId'),
              flow_version: at(x,'referenceToFlowDataSet','@version'),
              percent_as_recorded: a['@allocatedFraction'] ?? null,
            })));
        const reasons = [
          ...(duplicateId || !portId ? ['unresolved_exchange_id'] : []),
          ...(!flow ? ['missing_exact_flow'] : []),
          ...(version !== v ? ['different_flow_version'] : []),
          ...(p.exchangeDirection !== direction ? ['different_direction'] : []),
          ...(!ref ? ['occurrence_only'] : []),
          ...(!positive ? ['unverified_positive_quantity'] : []),
          ...(ref && (refCount !== 1 || qrefs.length !== 1) ? ['inspect_joint_reference'] : []),
          ...(!compatible ? ['verify_flow_type'] : []),
        ];
        const role = !ref ? (p.exchangeDirection === 'Output' ? 'other_output' : 'ordinary_input')
          : p.exchangeDirection === 'Input' ? 'input_reference' : 'output_reference';
        candidates.push({
          process: row.key, name: row.name_zh || row.name_en, geography: row.location,
          period: info.time ?? null, route: metadata.treatmentStandardsRoutes ?? metadata.technicalPurposeOfProductOrProcess
                 ?? at(info,'technology','technologyDescriptionAndIncludedProcesses') ?? null,
          state: metadata.mixAndLocationTypes ?? null, specification: metadata.functionalUnitFlowProperties ?? null,
          exchange_id: portId, flow_version: v, direction: p.exchangeDirection, amount: raw ?? null,
          unit: p.unit ?? p['@unit'] ?? null, role, sources: array(at(p,'referencesToDataSource','referenceToDataSource'))
            .map(s => ({ uuid: at(s,'@refObjectId'), version: at(s,'@version') })),
          allocation_links: allocationLinks, candidate: reasons.length === 0, reasons,
        });
      }
    }
    const count = candidates.filter(c => c.candidate).length;
    jsonOut({ schema: 'lci-bench.visible-function.v1', requested, direction, flow_type: kind,
      exact_flow_available: Boolean(flow), candidates, candidate_count: count,
      scope: 'visible indexed process exchanges only',
      verify: ['sale_or_internal_use', 'quality_and_route', 'period_and_geography', 'unit_basis', 'allocation', 'explicit_supplier_locks'] });
    return 0;
  } finally { db.close(); }
}

export async function flowCommand(root: string, args: string[]): Promise<number> {
  const [command, ...argv] = args;
  if (command === 'candidates') return candidateProcesses(root, argv);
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
  const adapter = await import(new URL('./tidas-flow-sdk.mjs', import.meta.url).href) as SDKAdapter;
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
