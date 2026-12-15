#!/usr/bin/env -S node --no-warnings
import { spawnSync } from 'node:child_process';
import { existsSync, readFileSync, realpathSync } from 'node:fs';
import { delimiter, dirname, join } from 'node:path';
import { forwardCommand } from './boundary.ts';

const usage = `Usage: tiangong-lci-tools <command> [arguments]
  flow {contract|build|update|validate}
  flow candidates --uuid <id> --version <version> [--direction Output|Input]
  closure [staging] [--flow-only] [--json]
  projection [staging] [--json]
  impact-probe [staging] [--json]
  evidence-table account <account.json> [--json]
  evidence-table <source.json> <pointers...> [--check <md>]
  evidence-pages <pdf> [--first N] [--last M]
  db {search|list|get|trace-refs}
  corpus {list|search|toc|read-page}
`;

function assertScientificFeedbackEnabled(root: string): void {
  const modePath = join(root, '.bench_mode.json');
  if (!existsSync(modePath)) return;
  const mode = JSON.parse(readFileSync(modePath, 'utf8'));
  if (mode?.mount_scientific_feedback !== true) {
    throw new Error(
      'Scientific feedback commands (closure/projection/impact-probe) are disabled in this benchmark profile (mount_scientific_feedback=false)',
    );
  }
}

function runBenchModule(root: string, moduleName: string, args: string[]): number {
  const venvPy = join(root, '.venv/bin/python');
  const python = existsSync(venvPy) ? venvPy : 'python3';
  const env = { ...process.env };
  if (existsSync(venvPy)) {
    const repo = dirname(dirname(dirname(realpathSync(venvPy))));
    if (existsSync(join(repo, 'lci_bench'))) {
      env.PYTHONPATH = env.PYTHONPATH ? `${env.PYTHONPATH}${delimiter}${repo}` : repo;
    }
  }
  const result = spawnSync(python, ['-B', '-m', moduleName, ...args], { stdio: 'inherit', env });
  if (result.error) throw result.error;
  if (result.signal) return 1;
  return result.status ?? 1;
}

async function run(args: string[]): Promise<number> {
  const forwarded = await forwardCommand(args);
  if (forwarded !== undefined) return forwarded;
  if (!args.length || args.includes('--help') || args.includes('-h')) {
    process.stdout.write(usage);
    return 0;
  }
  const [command, ...rest] = args;
  const root = realpathSync(process.env.LCI_BENCH_WORKSPACE || process.cwd());
  switch (command) {
    case 'flow': return (await import('./flow-tool.ts')).flowCommand(root, rest);
    case 'closure':
      assertScientificFeedbackEnabled(root);
      return (await import('./closure.ts')).closureCommand(root, rest);
    case 'projection':
      assertScientificFeedbackEnabled(root);
      return (await import('./projection.ts')).projectionCommand(root, rest);
    case 'impact-probe':
      assertScientificFeedbackEnabled(root);
      return runBenchModule(root, 'lci_bench.checks.science_probe', ['impact-probe', ...rest]);
    case 'evidence-table':
      if (rest[0] === 'account') assertScientificFeedbackEnabled(root);
      return (await import('./evidence-table.ts')).evidenceTable(root, rest);
    case 'evidence-pages': return runBenchModule(root, 'lci_bench.checks.evidence_pages', rest);
    case 'db': return (await import('./store-cli.ts')).dbCommand(root, rest);
    case 'corpus': return (await import('./store-cli.ts')).corpusCommand(root, rest);
    default: throw new Error(`Unknown command: ${command}`);
  }
}

try {
  process.exitCode = await run(process.argv.slice(2));
} catch (error) {
  process.stderr.write(`${JSON.stringify({ ok: false, error: error instanceof Error ? error.message : String(error) })}\n`);
  process.exitCode = 2;
}
