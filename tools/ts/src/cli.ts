#!/usr/bin/env -S node --no-warnings
import { realpathSync } from 'node:fs';
import { forwardCommand } from './boundary.ts';

const usage = `Usage: tiangong-lci-tools <command> [arguments]
  flow {contract|build|update|validate}
  closure [staging] [--flow-only] [--json]
  projection [staging] [--json]
  evidence-table <source.json> <pointers...> [--check <md>]
  db {search|list|get|trace-refs}
  corpus {list|search|toc|read-page}
`;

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
    case 'closure': return (await import('./closure.ts')).closureCommand(root, rest);
    case 'projection': return (await import('./projection.ts')).projectionCommand(root, rest);
    case 'evidence-table': return (await import('./evidence-table.ts')).evidenceTable(root, rest);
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
