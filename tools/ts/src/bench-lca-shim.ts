#!/usr/bin/env -S node --no-warnings
import { spawnSync } from 'node:child_process';
import { existsSync, realpathSync } from 'node:fs';
import { delimiter, dirname, join } from 'node:path';
import { forwardCommand } from './boundary.ts';

async function main(): Promise<number> {
  const args = process.argv.slice(2);
  const forwarded = await forwardCommand(args, 'tiangong-lca');
  if (forwarded !== undefined) return forwarded;
  const root = realpathSync(process.env.LCI_BENCH_WORKSPACE || process.cwd());
  const venvPy = join(root, '.venv/bin/python');
  const python = existsSync(venvPy) ? venvPy : 'python3';
  const env = { ...process.env };
  if (existsSync(venvPy)) {
    const repo = dirname(dirname(dirname(realpathSync(venvPy))));
    if (existsSync(join(repo, 'lci_bench'))) {
      env.PYTHONPATH = env.PYTHONPATH ? `${env.PYTHONPATH}${delimiter}${repo}` : repo;
    }
  }
  const result = spawnSync(python, ['-B', '-m', 'lci_bench.cli_tools', ...args], { stdio: 'inherit', env });
  if (result.error) throw result.error;
  if (result.signal) return 1;
  return result.status ?? 1;
}

try {
  process.exitCode = await main();
} catch (error) {
  process.stderr.write(`${JSON.stringify({ ok: false, error: error instanceof Error ? error.message : String(error) })}\n`);
  process.exitCode = 2;
}
