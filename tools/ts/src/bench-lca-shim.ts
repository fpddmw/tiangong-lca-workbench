#!/usr/bin/env -S node --no-warnings
import { realpathSync } from 'node:fs';
import { forwardCommand } from './boundary.ts';
import { lcaCowCommand } from './lca-cow.ts';

async function main(): Promise<number> {
  const args = process.argv.slice(2);
  const forwarded = await forwardCommand(args, 'tiangong-lca');
  if (forwarded !== undefined) return forwarded;
  const root = realpathSync(process.env.LCI_BENCH_WORKSPACE || process.cwd());
  return lcaCowCommand(root, args);
}

try {
  process.exitCode = await main();
} catch (error) {
  process.stderr.write(`${JSON.stringify({ ok: false, error: error instanceof Error ? error.message : String(error) })}\n`);
  process.exitCode = 2;
}
