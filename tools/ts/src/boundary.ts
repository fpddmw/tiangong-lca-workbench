import { randomUUID } from 'node:crypto';
import { existsSync, readFileSync, renameSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { setTimeout } from 'node:timers/promises';

export async function forwardCommand(args: string[], command = 'tiangong-lci-tools'): Promise<number | undefined> {
  const queue = process.env.LCI_BENCH_COMMAND_QUEUE;
  if (!queue) return;
  const base = join(queue, randomUUID().replaceAll('-', ''));
  let cwd: string | undefined;
  try { cwd = process.cwd(); } catch { cwd = process.env.PWD; }
  writeFileSync(`${base}.incoming`, JSON.stringify({ command, args, cwd }), { flag: 'wx' });
  renameSync(`${base}.incoming`, `${base}.request`);
  const response = `${base}.response`;
  const deadline = Date.now() + 120_000;
  while (!existsSync(response)) {
    if (Date.now() > deadline) throw new Error('Science command response timed out');
    await setTimeout(25);
  }
  const result = JSON.parse(readFileSync(response, 'utf8'));
  process.stdout.write(result.stdout);
  process.stderr.write(result.stderr);
  return result.returncode;
}
