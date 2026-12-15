import { existsSync, readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import {
  escapePointerToken,
  isObj,
  KIND_TO_SCHEMA_FILE,
  unescapePointerToken,
  UUID_RE,
} from './types.ts';
import type { DatasetKind, Obj } from './types.ts';

export type SchemaError = {
  keyword: string;
  pointer: string;
  message: string;
};

type SchemaNode = boolean | Obj;

type OneOfIndex =
  | { kind: 'const'; counts: Map<string, number> }
  | { kind: 'propConst'; propKeys: string[]; counts: Map<string, number> }
  | { kind: 'none' };

const ANNOTATION_KEYS = new Set([
  '$id',
  '$schema',
  '$comment',
  'title',
  'description',
  'default',
  'examples',
  'readOnly',
  'writeOnly',
  'deprecated',
]);

function isPrimitive(value: unknown): value is null | boolean | number | string {
  return value === null || typeof value === 'boolean' || typeof value === 'number' || typeof value === 'string';
}

export function deepEqual(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  if (typeof a !== typeof b || a === null || b === null) return false;
  if (Array.isArray(a)) {
    if (!Array.isArray(b) || a.length !== b.length) return false;
    for (let i = 0; i < a.length; i++) {
      if (!deepEqual(a[i], b[i])) return false;
    }
    return true;
  }
  if (Array.isArray(b)) return false;
  if (isObj(a) && isObj(b)) {
    const ka = Object.keys(a);
    const kb = Object.keys(b);
    if (ka.length !== kb.length) return false;
    for (const key of ka) {
      if (!Object.hasOwn(b, key) || !deepEqual(a[key], b[key])) return false;
    }
    return true;
  }
  return false;
}

function jsonTypeOf(value: unknown): string {
  if (value === null) return 'null';
  if (Array.isArray(value)) return 'array';
  if (typeof value === 'number') return Number.isInteger(value) ? 'integer' : 'number';
  return typeof value;
}

function matchesType(value: unknown, expected: string): boolean {
  if (expected === 'null') return value === null;
  if (expected === 'boolean') return typeof value === 'boolean';
  if (expected === 'string') return typeof value === 'string';
  if (expected === 'array') return Array.isArray(value);
  if (expected === 'object') return isObj(value);
  if (expected === 'number') return typeof value === 'number' && Number.isFinite(value);
  if (expected === 'integer') return typeof value === 'number' && Number.isInteger(value);
  return false;
}

function isLeapYear(year: number): boolean {
  return (year % 4 === 0 && year % 100 !== 0) || year % 400 === 0;
}

function isValidDateParts(year: number, month: number, day: number): boolean {
  if (month < 1 || month > 12 || day < 1) return false;
  const maxDays = [31, isLeapYear(year) ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
  return day <= maxDays[month - 1];
}

const DATE_RE = /^(\d{4})-(\d{2})-(\d{2})$/;
const DATE_TIME_RE =
  /^(\d{4})-(\d{2})-(\d{2})[Tt ](\d{2}):(\d{2}):(\d{2})(?:\.\d+)?(?:[Zz]|([+-])(\d{2}):(\d{2}))$/;
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const URI_SCHEME_RE = /^[A-Za-z][A-Za-z0-9+.-]*:/;
const CAS_RE = /^(\d{2,7})-(\d{2})-(\d)$/;

function checkFormat(format: string, value: string): boolean {
  switch (format) {
    case 'date': {
      const m = value.match(DATE_RE);
      if (!m) return false;
      return isValidDateParts(Number(m[1]), Number(m[2]), Number(m[3]));
    }
    case 'date-time': {
      const m = value.match(DATE_TIME_RE);
      if (!m) return false;
      if (!isValidDateParts(Number(m[1]), Number(m[2]), Number(m[3]))) return false;
      const hour = Number(m[4]);
      const minute = Number(m[5]);
      const second = Number(m[6]);
      if (hour > 23 || minute > 59 || second > 60) return false;
      if (m[8] !== undefined && m[9] !== undefined) {
        if (Number(m[8]) > 23 || Number(m[9]) > 59) return false;
      }
      return true;
    }
    case 'email':
      return EMAIL_RE.test(value);
    case 'uri': {
      if (!URI_SCHEME_RE.test(value) || /\s/.test(value)) return false;
      try {
        new URL(value);
        return true;
      } catch {
        return false;
      }
    }
    case 'uri-reference':
      return !/\s/.test(value);
    case 'uuid':
      return UUID_RE.test(value);
    case 'cas-number': {
      const m = value.match(CAS_RE);
      if (!m) return false;
      const digits = `${m[1]}${m[2]}`;
      const expectedCheck = Number(m[3]);
      let sum = 0;
      for (let i = 0; i < digits.length; i++) {
        sum += Number(digits[digits.length - 1 - i]) * (i + 1);
      }
      return sum % 10 === expectedCheck;
    }
    default:
      return true;
  }
}

function canonicalKey(value: unknown): string {
  if (value === null) return 'null';
  if (typeof value !== 'object') return `${typeof value}:${JSON.stringify(value)}`;
  if (Array.isArray(value)) return `[${value.map(canonicalKey).join(',')}]`;
  const obj = value as Obj;
  return `{${Object.keys(obj)
    .sort()
    .map((k) => `${JSON.stringify(k)}:${canonicalKey(obj[k])}`)
    .join(',')}}`;
}

function resolvePointer(doc: unknown, fragment: string): unknown {
  if (!fragment || fragment === '#') return doc;
  const clean = fragment.startsWith('#') ? fragment.slice(1) : fragment;
  if (!clean) return doc;
  const tokens = clean.startsWith('/') ? clean.slice(1).split('/') : clean.split('/');
  let cur: unknown = doc;
  for (const rawToken of tokens) {
    let decoded = rawToken;
    try {
      decoded = decodeURIComponent(rawToken);
    } catch {
      // keep raw token if percent-decoding fails
    }
    const key = unescapePointerToken(decoded);
    if (Array.isArray(cur)) {
      const idx = Number(key);
      if (!Number.isInteger(idx) || idx < 0 || idx >= cur.length) {
        throw new Error(`Unresolved JSON Pointer segment "${key}" in "${fragment}"`);
      }
      cur = cur[idx];
    } else if (isObj(cur) && Object.hasOwn(cur, key)) {
      cur = cur[key];
    } else {
      throw new Error(`Unresolved JSON Pointer segment "${key}" in "${fragment}"`);
    }
  }
  return cur;
}

function buildOneOfIndex(branches: unknown[]): OneOfIndex {
  if (branches.length <= 32) return { kind: 'none' };

  // Pattern A: every branch is { const: primitive, ...annotations }
  let allConst = true;
  const constCounts = new Map<string, number>();
  for (const branch of branches) {
    if (!isObj(branch) || !Object.hasOwn(branch, 'const') || !isPrimitive(branch.const)) {
      allConst = false;
      break;
    }
    const nonAnnot = Object.keys(branch).filter((k) => k !== 'const' && !ANNOTATION_KEYS.has(k));
    if (nonAnnot.length > 0) {
      allConst = false;
      break;
    }
    const key = canonicalKey(branch.const);
    constCounts.set(key, (constCounts.get(key) ?? 0) + 1);
  }
  if (allConst) {
    return { kind: 'const', counts: constCounts };
  }

  // Pattern B: every branch is { properties: { k1: { const: prim }, ... }, ...annotations }
  let propKeys: string[] | null = null;
  const propCounts = new Map<string, number>();
  let allPropConst = true;
  for (const branch of branches) {
    if (!isObj(branch) || !isObj(branch.properties)) {
      allPropConst = false;
      break;
    }
    const nonAnnot = Object.keys(branch).filter((k) => k !== 'properties' && !ANNOTATION_KEYS.has(k));
    if (nonAnnot.length > 0) {
      allPropConst = false;
      break;
    }
    const props = branch.properties;
    const keys = Object.keys(props).sort();
    if (keys.length === 0) {
      allPropConst = false;
      break;
    }
    if (propKeys === null) {
      propKeys = keys;
    } else if (keys.length !== propKeys.length || keys.some((k, idx) => k !== propKeys![idx])) {
      allPropConst = false;
      break;
    }
    const tupleParts: string[] = [];
    for (const k of propKeys) {
      const sub = props[k];
      if (!isObj(sub) || !Object.hasOwn(sub, 'const') || !isPrimitive(sub.const)) {
        allPropConst = false;
        break;
      }
      const subNonAnnot = Object.keys(sub).filter((sk) => sk !== 'const' && !ANNOTATION_KEYS.has(sk));
      if (subNonAnnot.length > 0) {
        allPropConst = false;
        break;
      }
      tupleParts.push(canonicalKey(sub.const));
    }
    if (!allPropConst) break;
    const tupleKey = tupleParts.join('\u0000');
    propCounts.set(tupleKey, (propCounts.get(tupleKey) ?? 0) + 1);
  }
  if (allPropConst && propKeys) {
    return { kind: 'propConst', propKeys, counts: propCounts };
  }

  return { kind: 'none' };
}

export function resolveTidasSchemaDir(workspaceRoot?: string, explicitDir?: string): string {
  const candidates: string[] = [];
  if (explicitDir) candidates.push(resolve(explicitDir));
  if (process.env.LCI_WS_SCHEMA_DIR?.trim()) candidates.push(resolve(process.env.LCI_WS_SCHEMA_DIR.trim()));
  if (workspaceRoot) candidates.push(join(workspaceRoot, 'schemas', 'tidas'));
  candidates.push(resolve(import.meta.dirname, '../../../domain/schemas/tidas'));

  for (const dir of candidates) {
    if (existsSync(join(dir, 'tidas_processes.json')) && existsSync(join(dir, 'tidas_data_types.json'))) {
      return dir;
    }
  }
  throw new Error(
    `Could not locate TIDAS JSON Schemas directory (checked: ${candidates.join(', ')})`,
  );
}

export class TidasSchemaValidator {
  readonly schemaDir: string;
  private readonly docs = new Map<string, Obj>();
  private readonly regexCache = new Map<string, RegExp>();
  private readonly oneOfCache = new WeakMap<unknown[], OneOfIndex>();

  constructor(schemaDir: string) {
    this.schemaDir = resolve(schemaDir);
  }

  private loadDoc(filePath: string): Obj {
    const abs = resolve(filePath);
    let doc = this.docs.get(abs);
    if (!doc) {
      if (!existsSync(abs)) {
        throw new Error(`Referenced schema file not found: ${abs}`);
      }
      const parsed: unknown = JSON.parse(readFileSync(abs, 'utf8'));
      if (!isObj(parsed)) {
        throw new Error(`Schema file is not a JSON object: ${abs}`);
      }
      doc = parsed;
      this.docs.set(abs, doc);
    }
    return doc;
  }

  private getRegex(pattern: string): RegExp {
    let re = this.regexCache.get(pattern);
    if (!re) {
      try {
        re = new RegExp(pattern, 'u');
      } catch {
        re = new RegExp(pattern);
      }
      this.regexCache.set(pattern, re);
    }
    return re;
  }

  private getOneOfIndex(branches: unknown[]): OneOfIndex {
    let index = this.oneOfCache.get(branches);
    if (!index) {
      index = buildOneOfIndex(branches);
      this.oneOfCache.set(branches, index);
    }
    return index;
  }

  private resolveRef(ref: string, currentFile: string): { schema: SchemaNode; file: string } {
    const hashIdx = ref.indexOf('#');
    const filePart = hashIdx === -1 ? ref : ref.slice(0, hashIdx);
    const fragment = hashIdx === -1 ? '' : ref.slice(hashIdx);
    const targetFile = filePart ? resolve(dirname(currentFile), filePart) : currentFile;
    const doc = this.loadDoc(targetFile);
    const resolved = resolvePointer(doc, fragment);
    if (typeof resolved !== 'boolean' && !isObj(resolved)) {
      throw new Error(`Resolved $ref "${ref}" is not a valid schema`);
    }
    return { schema: resolved as SchemaNode, file: targetFile };
  }

  validateKind(kind: DatasetKind, data: unknown, maxErrors = 50): SchemaError[] {
    const schemaFile = join(this.schemaDir, KIND_TO_SCHEMA_FILE[kind]);
    const rootSchema = this.loadDoc(schemaFile);
    return this.validateSchema(rootSchema, schemaFile, data, maxErrors);
  }

  validateSchema(rootSchema: SchemaNode, schemaFile: string, data: unknown, maxErrors = 50): SchemaError[] {
    const errors: SchemaError[] = [];
    this.validateNode(rootSchema, resolve(schemaFile), data, '', errors, maxErrors, new Set());
    return errors;
  }

  private validateNode(
    schema: SchemaNode,
    currentFile: string,
    value: unknown,
    pointer: string,
    errors: SchemaError[],
    maxErrors: number,
    activeRefs: Set<string>,
  ): void {
    if (errors.length >= maxErrors) return;

    if (typeof schema === 'boolean') {
      if (!schema) {
        errors.push({
          keyword: 'false',
          pointer: pointer || '/',
          message: `Value at ${pointer || '/'} is disallowed by schema`,
        });
      }
      return;
    }

    // $ref resolution (evaluate both $ref and any sibling keywords)
    if (typeof schema.$ref === 'string') {
      const { schema: targetSchema, file: targetFile } = this.resolveRef(schema.$ref, currentFile);
      const refGuard = `${targetFile}#${schema.$ref}@${pointer}`;
      if (!activeRefs.has(refGuard)) {
        activeRefs.add(refGuard);
        try {
          this.validateNode(targetSchema, targetFile, value, pointer, errors, maxErrors, activeRefs);
        } finally {
          activeRefs.delete(refGuard);
        }
      }
      if (errors.length >= maxErrors) return;
    }

    // type
    if (schema.type !== undefined) {
      const types = Array.isArray(schema.type) ? schema.type.map(String) : [String(schema.type)];
      if (!types.some((t) => matchesType(value, t))) {
        errors.push({
          keyword: 'type',
          pointer: pointer || '/',
          message: `Expected type ${types.join(' or ')} at ${pointer || '/'}, got ${jsonTypeOf(value)}`,
        });
        return;
      }
    }

    // const
    if (Object.hasOwn(schema, 'const')) {
      if (!deepEqual(value, schema.const)) {
        errors.push({
          keyword: 'const',
          pointer: pointer || '/',
          message: `Expected constant value ${JSON.stringify(schema.const)} at ${pointer || '/'}, got ${JSON.stringify(value)}`,
        });
      }
    }

    // enum
    if (Array.isArray(schema.enum)) {
      if (!schema.enum.some((allowed) => deepEqual(value, allowed))) {
        const preview =
          schema.enum.length <= 8
            ? schema.enum.map((v) => JSON.stringify(v)).join(', ')
            : `${schema.enum.slice(0, 6).map((v) => JSON.stringify(v)).join(', ')}, ... (${schema.enum.length} allowed)`;
        errors.push({
          keyword: 'enum',
          pointer: pointer || '/',
          message: `Value ${JSON.stringify(value)} at ${pointer || '/'} is not in allowed enum [${preview}]`,
        });
      }
    }

    // String constraints
    if (typeof value === 'string') {
      if (typeof schema.minLength === 'number' || typeof schema.maxLength === 'number') {
        const codePointLen = Array.from(value).length;
        if (typeof schema.minLength === 'number' && codePointLen < schema.minLength) {
          errors.push({
            keyword: 'minLength',
            pointer: pointer || '/',
            message: `String length ${codePointLen} at ${pointer || '/'} is shorter than minLength ${schema.minLength}`,
          });
        }
        if (typeof schema.maxLength === 'number' && codePointLen > schema.maxLength) {
          errors.push({
            keyword: 'maxLength',
            pointer: pointer || '/',
            message: `String length ${codePointLen} at ${pointer || '/'} exceeds maxLength ${schema.maxLength}`,
          });
        }
      }
      if (typeof schema.pattern === 'string') {
        const re = this.getRegex(schema.pattern);
        if (!re.test(value)) {
          errors.push({
            keyword: 'pattern',
            pointer: pointer || '/',
            message: `String ${JSON.stringify(value)} at ${pointer || '/'} does not match pattern /${schema.pattern}/`,
          });
        }
      }
      if (typeof schema.format === 'string') {
        if (!checkFormat(schema.format, value)) {
          errors.push({
            keyword: 'format',
            pointer: pointer || '/',
            message: `String ${JSON.stringify(value)} at ${pointer || '/'} does not match format "${schema.format}"`,
          });
        }
      }
    }

    // Number constraints
    if (typeof value === 'number' && Number.isFinite(value)) {
      if (typeof schema.minimum === 'number') {
        const exclusive = schema.exclusiveMinimum === true;
        if (exclusive ? value <= schema.minimum : value < schema.minimum) {
          errors.push({
            keyword: 'minimum',
            pointer: pointer || '/',
            message: `Number ${value} at ${pointer || '/'} must be ${exclusive ? '>' : '>='} ${schema.minimum}`,
          });
        }
      }
      if (typeof schema.exclusiveMinimum === 'number' && value <= schema.exclusiveMinimum) {
        errors.push({
          keyword: 'exclusiveMinimum',
          pointer: pointer || '/',
          message: `Number ${value} at ${pointer || '/'} must be > ${schema.exclusiveMinimum}`,
        });
      }
      if (typeof schema.maximum === 'number') {
        const exclusive = schema.exclusiveMaximum === true;
        if (exclusive ? value >= schema.maximum : value > schema.maximum) {
          errors.push({
            keyword: 'maximum',
            pointer: pointer || '/',
            message: `Number ${value} at ${pointer || '/'} must be ${exclusive ? '<' : '<='} ${schema.maximum}`,
          });
        }
      }
      if (typeof schema.exclusiveMaximum === 'number' && value >= schema.exclusiveMaximum) {
        errors.push({
          keyword: 'exclusiveMaximum',
          pointer: pointer || '/',
          message: `Number ${value} at ${pointer || '/'} must be < ${schema.exclusiveMaximum}`,
        });
      }
      if (typeof schema.multipleOf === 'number' && schema.multipleOf > 0) {
        const ratio = value / schema.multipleOf;
        if (Math.abs(ratio - Math.round(ratio)) > 1e-9) {
          errors.push({
            keyword: 'multipleOf',
            pointer: pointer || '/',
            message: `Number ${value} at ${pointer || '/'} must be a multiple of ${schema.multipleOf}`,
          });
        }
      }
    }

    // Array constraints
    if (Array.isArray(value)) {
      if (typeof schema.minItems === 'number' && value.length < schema.minItems) {
        errors.push({
          keyword: 'minItems',
          pointer: pointer || '/',
          message: `Array at ${pointer || '/'} has ${value.length} items, fewer than minItems ${schema.minItems}`,
        });
      }
      if (typeof schema.maxItems === 'number' && value.length > schema.maxItems) {
        errors.push({
          keyword: 'maxItems',
          pointer: pointer || '/',
          message: `Array at ${pointer || '/'} has ${value.length} items, exceeding maxItems ${schema.maxItems}`,
        });
      }
      if (schema.uniqueItems === true && value.length > 1) {
        const seen = new Set<string>();
        for (let i = 0; i < value.length; i++) {
          const k = canonicalKey(value[i]);
          if (seen.has(k)) {
            errors.push({
              keyword: 'uniqueItems',
              pointer: `${pointer}/${i}`,
              message: `Duplicate array item at ${pointer}/${i} violates uniqueItems`,
            });
            break;
          }
          seen.add(k);
        }
      }
      if (Array.isArray(schema.prefixItems)) {
        const prefixes = schema.prefixItems as SchemaNode[];
        for (let i = 0; i < Math.min(value.length, prefixes.length); i++) {
          this.validateNode(prefixes[i], currentFile, value[i], `${pointer}/${i}`, errors, maxErrors, activeRefs);
          if (errors.length >= maxErrors) return;
        }
        if (schema.items !== undefined && !Array.isArray(schema.items)) {
          for (let i = prefixes.length; i < value.length; i++) {
            this.validateNode(
              schema.items as SchemaNode,
              currentFile,
              value[i],
              `${pointer}/${i}`,
              errors,
              maxErrors,
              activeRefs,
            );
            if (errors.length >= maxErrors) return;
          }
        }
      } else if (Array.isArray(schema.items)) {
        const tupleSchemas = schema.items as SchemaNode[];
        for (let i = 0; i < Math.min(value.length, tupleSchemas.length); i++) {
          this.validateNode(tupleSchemas[i], currentFile, value[i], `${pointer}/${i}`, errors, maxErrors, activeRefs);
          if (errors.length >= maxErrors) return;
        }
        if (value.length > tupleSchemas.length && schema.additionalItems !== undefined) {
          if (schema.additionalItems === false) {
            errors.push({
              keyword: 'additionalItems',
              pointer: `${pointer}/${tupleSchemas.length}`,
              message: `Array at ${pointer || '/'} has ${value.length} items; at most ${tupleSchemas.length} tuple items allowed`,
            });
          } else if (typeof schema.additionalItems === 'object' && schema.additionalItems !== null) {
            for (let i = tupleSchemas.length; i < value.length; i++) {
              this.validateNode(
                schema.additionalItems as SchemaNode,
                currentFile,
                value[i],
                `${pointer}/${i}`,
                errors,
                maxErrors,
                activeRefs,
              );
              if (errors.length >= maxErrors) return;
            }
          }
        }
      } else if (schema.items !== undefined) {
        for (let i = 0; i < value.length; i++) {
          this.validateNode(
            schema.items as SchemaNode,
            currentFile,
            value[i],
            `${pointer}/${i}`,
            errors,
            maxErrors,
            activeRefs,
          );
          if (errors.length >= maxErrors) return;
        }
      }
      if (schema.contains !== undefined) {
        let matched = false;
        for (let i = 0; i < value.length; i++) {
          const probe: SchemaError[] = [];
          this.validateNode(schema.contains as SchemaNode, currentFile, value[i], `${pointer}/${i}`, probe, 1, activeRefs);
          if (probe.length === 0) {
            matched = true;
            break;
          }
        }
        if (!matched) {
          errors.push({
            keyword: 'contains',
            pointer: pointer || '/',
            message: `Array at ${pointer || '/'} does not contain a matching item`,
          });
        }
      }
    }

    // Object constraints
    if (isObj(value)) {
      const objKeys = Object.keys(value);
      if (typeof schema.minProperties === 'number' && objKeys.length < schema.minProperties) {
        errors.push({
          keyword: 'minProperties',
          pointer: pointer || '/',
          message: `Object at ${pointer || '/'} has ${objKeys.length} properties, fewer than minProperties ${schema.minProperties}`,
        });
      }
      if (typeof schema.maxProperties === 'number' && objKeys.length > schema.maxProperties) {
        errors.push({
          keyword: 'maxProperties',
          pointer: pointer || '/',
          message: `Object at ${pointer || '/'} has ${objKeys.length} properties, exceeding maxProperties ${schema.maxProperties}`,
        });
      }
      if (Array.isArray(schema.required)) {
        for (const reqProp of schema.required) {
          if (typeof reqProp === 'string' && !Object.hasOwn(value, reqProp)) {
            errors.push({
              keyword: 'required',
              pointer: pointer || '/',
              message: `Missing required property "${reqProp}" at ${pointer || '/'}`,
            });
            if (errors.length >= maxErrors) return;
          }
        }
      }

      const props = isObj(schema.properties) ? schema.properties : null;
      const patternProps = isObj(schema.patternProperties) ? schema.patternProperties : null;

      if (props) {
        for (const [propName, propSchema] of Object.entries(props)) {
          if (Object.hasOwn(value, propName)) {
            this.validateNode(
              propSchema as SchemaNode,
              currentFile,
              value[propName],
              `${pointer}/${escapePointerToken(propName)}`,
              errors,
              maxErrors,
              activeRefs,
            );
            if (errors.length >= maxErrors) return;
          }
        }
      }

      if (patternProps) {
        const compiledPatterns = Object.entries(patternProps).map(
          ([pat, sub]) => [this.getRegex(pat), sub as SchemaNode] as const,
        );
        for (const key of objKeys) {
          for (const [re, sub] of compiledPatterns) {
            if (re.test(key)) {
              this.validateNode(
                sub,
                currentFile,
                value[key],
                `${pointer}/${escapePointerToken(key)}`,
                errors,
                maxErrors,
                activeRefs,
              );
              if (errors.length >= maxErrors) return;
            }
          }
        }
      }

      if (schema.additionalProperties !== undefined) {
        const compiledPatterns = patternProps
          ? Object.keys(patternProps).map((pat) => this.getRegex(pat))
          : [];
        for (const key of objKeys) {
          if (props && Object.hasOwn(props, key)) continue;
          if (compiledPatterns.some((re) => re.test(key))) continue;
          const childPtr = `${pointer}/${escapePointerToken(key)}`;
          if (schema.additionalProperties === false) {
            errors.push({
              keyword: 'additionalProperties',
              pointer: childPtr,
              message: `Additional property "${key}" is not allowed at ${pointer || '/'}`,
            });
          } else {
            this.validateNode(
              schema.additionalProperties as SchemaNode,
              currentFile,
              value[key],
              childPtr,
              errors,
              maxErrors,
              activeRefs,
            );
          }
          if (errors.length >= maxErrors) return;
        }
      }

      if (schema.propertyNames !== undefined) {
        for (const key of objKeys) {
          this.validateNode(
            schema.propertyNames as SchemaNode,
            currentFile,
            key,
            `${pointer}/${escapePointerToken(key)}`,
            errors,
            maxErrors,
            activeRefs,
          );
          if (errors.length >= maxErrors) return;
        }
      }

      if (isObj(schema.dependencies)) {
        for (const [depKey, depSpec] of Object.entries(schema.dependencies)) {
          if (!Object.hasOwn(value, depKey)) continue;
          if (Array.isArray(depSpec)) {
            for (const reqKey of depSpec) {
              if (typeof reqKey === 'string' && !Object.hasOwn(value, reqKey)) {
                errors.push({
                  keyword: 'dependencies',
                  pointer: pointer || '/',
                  message: `Property "${depKey}" at ${pointer || '/'} requires property "${reqKey}"`,
                });
              }
            }
          } else if (typeof depSpec === 'boolean' || isObj(depSpec)) {
            this.validateNode(depSpec as SchemaNode, currentFile, value, pointer, errors, maxErrors, activeRefs);
          }
          if (errors.length >= maxErrors) return;
        }
      }

      if (isObj(schema.dependentRequired)) {
        for (const [depKey, reqKeys] of Object.entries(schema.dependentRequired)) {
          if (!Object.hasOwn(value, depKey) || !Array.isArray(reqKeys)) continue;
          for (const reqKey of reqKeys) {
            if (typeof reqKey === 'string' && !Object.hasOwn(value, reqKey)) {
              errors.push({
                keyword: 'dependentRequired',
                pointer: pointer || '/',
                message: `Property "${depKey}" at ${pointer || '/'} requires property "${reqKey}"`,
              });
            }
          }
        }
      }

      if (isObj(schema.dependentSchemas)) {
        for (const [depKey, depSchema] of Object.entries(schema.dependentSchemas)) {
          if (!Object.hasOwn(value, depKey)) continue;
          this.validateNode(depSchema as SchemaNode, currentFile, value, pointer, errors, maxErrors, activeRefs);
          if (errors.length >= maxErrors) return;
        }
      }
    }

    // Combinators: allOf
    if (Array.isArray(schema.allOf)) {
      for (const sub of schema.allOf) {
        this.validateNode(sub as SchemaNode, currentFile, value, pointer, errors, maxErrors, activeRefs);
        if (errors.length >= maxErrors) return;
      }
    }

    // Combinators: anyOf
    if (Array.isArray(schema.anyOf)) {
      let matched = false;
      let bestBranchErrors: SchemaError[] | null = null;
      let bestBranchScore = -1;
      for (const sub of schema.anyOf) {
        const branchErrors: SchemaError[] = [];
        this.validateNode(sub as SchemaNode, currentFile, value, pointer, branchErrors, 8, activeRefs);
        if (branchErrors.length === 0) {
          matched = true;
          break;
        }
        // Prefer branch whose top-level type matched the instance
        const typeMismatch = branchErrors.some((e) => e.keyword === 'type' && e.pointer === (pointer || '/'));
        const score = (typeMismatch ? 0 : 100) - branchErrors.length;
        if (score > bestBranchScore) {
          bestBranchScore = score;
          bestBranchErrors = branchErrors;
        }
      }
      if (!matched) {
        if (bestBranchErrors && bestBranchErrors.length > 0 && bestBranchScore > 0) {
          for (const err of bestBranchErrors) {
            errors.push(err);
            if (errors.length >= maxErrors) return;
          }
        } else {
          errors.push({
            keyword: 'anyOf',
            pointer: pointer || '/',
            message: `Value at ${pointer || '/'} does not match any allowed schema variant`,
          });
        }
      }
    }

    // Combinators: oneOf (with fast O(1) index for large category tables)
    if (Array.isArray(schema.oneOf)) {
      const branches = schema.oneOf;
      const index = this.getOneOfIndex(branches);
      let matchCount: number | null = null;

      if (index.kind === 'const' && isPrimitive(value)) {
        matchCount = index.counts.get(canonicalKey(value)) ?? 0;
      } else if (
        index.kind === 'propConst' &&
        isObj(value) &&
        index.propKeys.every((k) => Object.hasOwn(value, k) && isPrimitive(value[k]))
      ) {
        const tupleKey = index.propKeys.map((k) => canonicalKey(value[k])).join('\u0000');
        matchCount = index.counts.get(tupleKey) ?? 0;
      }

      if (matchCount === null) {
        matchCount = 0;
        for (const sub of branches) {
          const probe: SchemaError[] = [];
          this.validateNode(sub as SchemaNode, currentFile, value, pointer, probe, 1, activeRefs);
          if (probe.length === 0) {
            matchCount++;
            if (matchCount > 1) break;
          }
        }
      }

      if (matchCount !== 1) {
        errors.push({
          keyword: 'oneOf',
          pointer: pointer || '/',
          message:
            matchCount === 0
              ? `Value at ${pointer || '/'} does not match any allowed schema entry in oneOf`
              : `Value at ${pointer || '/'} matched multiple schema entries in oneOf (expected exactly 1)`,
        });
      }
    }

    // Combinators: not
    if (schema.not !== undefined) {
      const probe: SchemaError[] = [];
      this.validateNode(schema.not as SchemaNode, currentFile, value, pointer, probe, 1, activeRefs);
      if (probe.length === 0) {
        errors.push({
          keyword: 'not',
          pointer: pointer || '/',
          message: `Value at ${pointer || '/'} must not match disallowed subschema`,
        });
      }
    }

    // Conditional: if / then / else
    if (schema.if !== undefined) {
      const probe: SchemaError[] = [];
      this.validateNode(schema.if as SchemaNode, currentFile, value, pointer, probe, 1, activeRefs);
      if (probe.length === 0) {
        if (schema.then !== undefined) {
          this.validateNode(schema.then as SchemaNode, currentFile, value, pointer, errors, maxErrors, activeRefs);
        }
      } else if (schema.else !== undefined) {
        this.validateNode(schema.else as SchemaNode, currentFile, value, pointer, errors, maxErrors, activeRefs);
      }
    }
  }
}
