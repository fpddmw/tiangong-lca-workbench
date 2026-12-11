import { existsSync, realpathSync } from 'node:fs';
import { dirname, isAbsolute, relative, resolve, sep } from 'node:path';
import { parseArgs } from 'node:util';

export type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
export type Obj = { [key: string]: unknown };
export type Finding = Obj & { code: string };
export type Hit = { key: string; kind: string; uuid: string; version: string; name_en: string; name_zh: string; location: string; qref_flow_keys: string[] };
export type Candidate = Hit & { payload: Obj; outgoing_refs: { target_key: string; pointer: string }[]; path: string };

export const obj = (value: unknown): Obj => value !== null && typeof value === 'object' && !Array.isArray(value) ? value as Obj : {};
export const isObj = (value: unknown): value is Obj => value !== null && typeof value === 'object' && !Array.isArray(value);
export const array = (value: unknown): unknown[] => value == null ? [] : Array.isArray(value) ? value : [value];
export const str = (value: unknown): string => value == null ? '' : String(value);
export const at = (value: unknown, ...fields: string[]): unknown => fields.reduce((parent, name) => obj(parent)[name], value);
export const lower = (value: unknown): string => str(value).trim().toLowerCase();
export const UUID = /^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i;
export const VERSION = /^\d{2}\.\d{2}\.\d{3}$/;

export function inside(root: string, path: string): boolean {
  const delta = relative(root, path);
  return !isAbsolute(delta) && delta !== '..' && !delta.startsWith(`..${sep}`);
}

export function resolveExistingPrefix(path: string): string {
  const absolute = resolve(path);
  if (existsSync(absolute)) return realpathSync(absolute);
  const parent = dirname(absolute);
  return resolve(resolveExistingPrefix(parent), relative(parent, absolute));
}

export function workspacePath(root: string, path: string, scope = root): string {
  const result = resolveExistingPrefix(path);
  if (!inside(root, result) || !inside(scope, result)) throw new Error('Path is outside the authorized workspace scope');
  return result;
}

export function options(args: string[], strings: string[] = [], flags: string[] = []) {
  return parseArgs({ args, allowPositionals: true, options: Object.fromEntries([
    ...strings.map(name => [name, { type: 'string' }] as const),
    ...flags.map(name => [name, { type: 'boolean' }] as const),
  ]) });
}

export function required(value: string | boolean | undefined, label: string): string {
  if (typeof value !== 'string' || !value) throw new Error(`${label} is required`);
  return value;
}

export function jsonOut(value: unknown): void {
  process.stdout.write(`${JSON.stringify(value)}\n`);
}
