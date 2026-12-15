#!/usr/bin/env -S node --no-warnings
import { realpathSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { commitCommand } from './commit.ts';
import { dbCommand } from './db.ts';
import { evidenceCommand } from './evidence.ts';
import { listStagedCommand, saveManifestCommand, stageCommand } from './stage.ts';
import { resolveWorkspaceRoot } from './types.ts';
import { validateCommand } from './validate.ts';

const USAGE = `Usage: lci-ws <command> [options]

Database commands:
  lci-ws db search --query <TEXT> [--kind <KIND>] [--limit <N>] [--json]
  lci-ws db list [--kind <KIND>] [--limit <N>] [--json]
  lci-ws db get --kind <KIND> --uuid <UUID> [--version <VER>] [--json]
  lci-ws db trace-refs --kind <KIND> --uuid <UUID> --version <VER> [--json]
  lci-ws db diff [--staging <DIR>] [--input <FILE>] [--json]

Validation, staging & commit commands:
  lci-ws validate [staging|<FILE>] [--manifest <FILE>] [--handoff <FILE>] [--json]
  lci-ws stage --input <FILE> [--json]
  lci-ws list-staged [--json]
  lci-ws save-manifest --input <FILE> [--json]
  lci-ws commit [--json]

Evidence commands:
  lci-ws evidence list [--json]
  lci-ws evidence search --query <TEXT> [--limit <N>] [--json]
  lci-ws evidence toc --doc-id <DOC_ID> [--json]
  lci-ws evidence read-page --doc-id <DOC_ID> --page <N> [--json]
  lci-ws evidence read (--file <RELPATH> | --doc-id <DOC_ID>) [--page <N>] [--sheet <NAME>] [--rows <START-END>] [--pointer <JSON_PTR>] [--json]
  lci-ws evidence register --file <RELPATH> [--doc-id <ID>] [--title <TITLE>] [--url <URL>] [--citation page|locator] [--json]
  lci-ws evidence verify [--json]
  lci-ws evidence fetch --url <URL> [--doc-id <ID>] [--title <TITLE>] [--query <QUERY>] [--json]
`;

export async function runCli(args: string[]): Promise<number> {
  if (args.length === 0 || args[0] === '--help' || args[0] === '-h') {
    process.stdout.write(USAGE);
    return 0;
  }

  const [command, ...rest] = args;
  const root = resolveWorkspaceRoot();

  switch (command) {
    case 'db':
      return dbCommand(root, rest);
    case 'validate':
      return validateCommand(root, rest);
    case 'stage':
      return stageCommand(root, rest);
    case 'list-staged':
      return listStagedCommand(root, rest);
    case 'save-manifest':
      return saveManifestCommand(root, rest);
    case 'commit':
      return commitCommand(root, rest);
    case 'evidence':
      return await evidenceCommand(root, rest);
    default:
      throw new Error(`Unknown command: "${command}". Run "lci-ws --help" for available commands.`);
  }
}

function isDirectExecution(): boolean {
  if (!process.argv[1]) return false;
  try {
    return realpathSync(process.argv[1]) === realpathSync(fileURLToPath(import.meta.url));
  } catch {
    return false;
  }
}

if (isDirectExecution()) {
  const args = process.argv.slice(2);
  try {
    process.exitCode = await runCli(args);
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    if (args.includes('--json')) {
      process.stderr.write(`${JSON.stringify({ ok: false, code: 'cli_error', message })}\n`);
    } else {
      process.stderr.write(`Error: ${message}\n`);
    }
    process.exitCode = 2;
  }
}
