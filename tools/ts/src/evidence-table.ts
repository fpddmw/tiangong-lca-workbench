import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { isObj, jsonOut, options, required, workspacePath } from './types.ts';

class NumberToken {
  text: string;
  constructor(text: string) { this.text = text; }
}

export function decimalText(token: string): string {
  if (!/[.eE]/.test(token)) return BigInt(token).toString();
  const parsed = /^(-?)(\d+)(?:\.(\d+))?(?:[eE]([+-]?\d+))?$/.exec(token);
  if (!parsed) throw new Error('Invalid decimal number');
  const [, sign, integer, fractional = '', power = '0'] = parsed;
  const digits = (integer + fractional).replace(/^0+(?=.)/, '');
  const exponent = BigInt(power) - BigInt(fractional.length);
  const adjusted = exponent + BigInt(digits.length - 1);
  if (exponent > 0n || adjusted < -6n) {
    return `${sign}${digits[0]}${digits.length > 1 ? '.' + digits.slice(1) : ''}E${adjusted >= 0n ? '+' : ''}${adjusted}`;
  }
  const dot = digits.length + Number(exponent);
  if (dot <= 0) return `${sign}0.${'0'.repeat(-dot)}${digits}`;
  return sign + digits.slice(0, dot) + (dot < digits.length ? '.' + digits.slice(dot) : '');
}

const cell = (value: string) => value.replaceAll('\\', '\\\\').replaceAll('|', '\\|').replaceAll('\r', ' ').replaceAll('\n', ' ');

export function renderEvidence(raw: Buffer, pointers: string[]): string {
  const reviver = (_key: string, value: unknown, context?: { source?: string }) =>
    typeof value === 'number' && context?.source ? new NumberToken(context.source) : value;
  const doc: unknown = JSON.parse(raw.toString('utf8'), reviver);
  const rows = pointers.map(pointer => {
    if (!pointer.startsWith('/')) throw new Error(`Expected a JSON Pointer starting with /: ${pointer}`);
    let value = doc;
    for (const rawToken of pointer.slice(1).split('/')) {
      const token = rawToken.replaceAll('~1', '/').replaceAll('~0', '~');
      if (Array.isArray(value) && /^(?:0|[1-9][0-9]*)$/.test(token) && Number(token) < value.length) value = value[Number(token)];
      else if (!(value instanceof NumberToken) && isObj(value) && Object.hasOwn(value, token)) value = value[token];
      else throw new Error(`Cannot resolve ${pointer}`);
    }
    let text: string;
    if (value instanceof NumberToken) text = decimalText(value.text);
    else if (typeof value === 'boolean') text = value ? 'True' : 'False';
    else if (typeof value === 'string') text = value;
    else throw new Error(`Select a scalar result with its unit or basis: ${pointer}`);
    return `| ${cell(pointer)} | ${cell(text)} |`;
  });
  return [`Source SHA-256 \`${createHash('sha256').update(raw).digest('hex')}\``, '', '| JSON Pointer | Value |', '| --- | --- |', ...rows, ''].join('\n');
}

export async function evidenceTable(root: string, args: string[]): Promise<number> {
  if (args[0] === 'account') {
    const { positionals } = options(args.slice(1), [], ['json']);
    if (positionals.length !== 1) throw new Error('Provide a single production account JSON file');
    const raw = readFileSync(workspacePath(root, positionals[0]));
    const { reconcileAccount } = await import('./joint-account.ts');
    const result = reconcileAccount(JSON.parse(raw.toString('utf8')));
    jsonOut({ ...result, source_sha256: createHash('sha256').update(raw).digest('hex') });
    return result.ok ? 0 : 1;
  }
  const { values, positionals: [source, ...pointers] } = options(args, ['check']);
  if (!pointers.length) throw new Error('At least one JSON Pointer is required');
  const rendered = renderEvidence(readFileSync(workspacePath(root, required(source, 'source'))), pointers);
  if (!values.check) process.stdout.write(rendered);
  else if (!readFileSync(workspacePath(root, required(values.check, '--check'))).equals(Buffer.from(rendered))) {
    process.stderr.write('Downstream table differs from the selected calculation output. Regenerate it.\n');
    return 1;
  }
  return 0;
}
