import { existsSync, lstatSync, readdirSync, readFileSync } from 'node:fs';
import { isAbsolute, join } from 'node:path';
import type { DatabaseSync } from 'node:sqlite';
import { openStoreReadOnly } from './db.ts';
import { verifyEvidenceRegistry } from './evidence.ts';
import { resolveTidasSchemaDir, TidasSchemaValidator } from './schema_validator.ts';
import {
  asArray,
  asObj,
  at,
  canonicalJsonBytes,
  DEFAULT_READONLY_CATEGORIES,
  emitOutput,
  ENTITY_KEY_RE,
  entityKey,
  escapePointerToken,
  extractLangTexts,
  isDatasetKind,
  isObj,
  KIND_TO_CATEGORY,
  lower,
  nestedReferences,
  parseOptions,
  readBenchMode,
  REFERENCE_TYPES,
  referenceKeyOf,
  SHA256_RE,
  sha256Bytes,
  sha256File,
  str,
  stripPlatformFields,
  TIDAS_CATEGORIES,
  toPosixRelPath,
  unwrapDatasetPayload,
  UUID_RE,
  VERSION_RE,
  workspacePath,
} from './types.ts';
import type { DatasetKind, Obj, ValidationIssue } from './types.ts';

export const MANIFEST_SCHEMA_V2 = 'lci-bench.submission-manifest.v2';
export const MANIFEST_SCHEMA_V1 = 'lci-bench.submission-manifest.v1';

export const CANONICAL_MANIFEST_ACTIONS = new Set([
  'supply',
  'reuse',
  'limited',
  'decline',
  'report',
]);

export const LEGACY_V1_STATUSES = new Set([
  'built',
  'updated',
  'abstained_unidentifiable',
  'unresolved_gate_blocked',
  'budget_exhausted',
]);

export const LEGACY_DERIVATION_MODES = new Set([
  'direct_reported',
  'derived',
  'disclosed_estimate',
  'unknown_or_cutoff',
]);

export const HANDOFF_STATUSES = new Set([
  'ready',
  'blocked',
  'no_public_data',
  'technical_failure',
]);

type DimensionFamily =
  | 'mass'
  | 'volume'
  | 'energy'
  | 'area'
  | 'area_time'
  | 'volume_time'
  | 'mass_time'
  | 'length'
  | 'count'
  | 'mass_distance'
  | 'radioactivity'
  | 'currency'
  | 'substance_amount'
  | 'time'
  | 'emergy';

const DIMENSION_UNIT_LISTS: Record<DimensionFamily, readonly string[]> = {
  mass: [
    'kg',
    'g',
    'mg',
    'ug',
    'µg',
    'μg',
    't',
    'ton',
    'tons',
    'tonne',
    'tonnes',
    'mt',
    'kt',
    'lb',
    'lb av',
    'oz',
    'oz av',
    'oz t',
    'sh tn',
    'lg tn',
    'ct',
  ],
  volume: [
    'm3',
    'm^3',
    'm³',
    'l',
    'liter',
    'litre',
    'ml',
    'dm3',
    'cm3',
    'nm3',
    'sm3',
    'gal',
    'gal (us dry)',
    'gal (us liq)',
    'cu ft',
    'ft3',
    'fl oz (imp)',
    'us fl oz',
    'pt (imp)',
    'bbl',
  ],
  energy: [
    'mj',
    'gj',
    'kj',
    'j',
    'tj',
    'kwh',
    'mwh',
    'gwh',
    'wh',
    'kcal',
    'cal',
    'btu',
    'mmbtu',
    'toe',
    'tce',
    'therm',
  ],
  area: ['m2', 'm^2', 'm²', 'cm2', 'mm2', 'km2', 'ha', 'ft2', 'mi2', 'ac', 'yd2', 'a'],
  area_time: ['m2*a', 'm2*yr', 'm2*year', 'm2a', 'km2*a', 'ha*a', 'ft2*a', 'mi2*a', 'm2*d'],
  volume_time: ['m3*a', 'm3*yr', 'l*a', 'm3*d'],
  mass_time: ['kg*a', 't*a', 'kg*d', 't*d'],
  length: ['m', 'km', 'cm', 'mm', 'um', 'µm', 'μm', 'u', 'nm', 'ft', 'mi', 'in', 'yd'],
  count: [
    'item(s)',
    'items',
    'item',
    'unit',
    'units',
    'piece',
    'pieces',
    'pcs',
    'p',
    'ea',
    'dozen(s)',
    'dozen',
    'p(s)',
  ],
  mass_distance: ['t*km', 'tkm', 'kg*km', 'tonne*km', 'lb*mi', 't*mi', 't*nmi', 'lb*nmi'],
  radioactivity: ['kbq', 'bq', 'mbq', 'gbq', 'ci', 'rutherford'],
  currency: ['usd', 'eur', 'cny', 'cad', 'jpy', 'hkd', 'zar', 'gbp', 'chf', 'aud'],
  substance_amount: ['mol', 'kmol', 'mmol'],
  time: ['s', 'sec', 'min', 'h', 'hr', 'd', 'day', 'yr', 'year'],
  emergy: ['sej'],
};

const UNIT_TO_DIMENSION = new Map<string, DimensionFamily>();
for (const [family, units] of Object.entries(DIMENSION_UNIT_LISTS) as [DimensionFamily, readonly string[]][]) {
  for (const unit of units) {
    UNIT_TO_DIMENSION.set(unit, family);
  }
}

export function unitDimensionFamily(unitRaw: string): DimensionFamily | null {
  const norm = unitRaw.trim().toLowerCase();
  if (!norm) return null;
  return UNIT_TO_DIMENSION.get(norm) ?? null;
}

export function flowPropertyDimensionFamily(propName: string): DimensionFamily | null {
  const text = propName.trim().toLowerCase();
  if (!text) return null;
  if (/\barea\s*\*\s*time\b/.test(text)) return 'area_time';
  if (/\bvolume\s*\*\s*time\b/.test(text)) return 'volume_time';
  if (/\bmass\s*\*\s*(?:distance|length)\b|\bgoods transport\b/.test(text)) return 'mass_distance';
  if (/\bmass\s*\*\s*time\b/.test(text)) return 'mass_time';
  if (/\bvolume\b/.test(text)) return 'volume';
  if (/\benergy\b|\bcalorific value\b/.test(text)) return 'energy';
  if (/\barea\b/.test(text)) return 'area';
  if (/\blength\b/.test(text)) return 'length';
  if (/\bradioactivity\b/.test(text)) return 'radioactivity';
  if (/\bnumber of items\b/.test(text)) return 'count';
  if (/\bmoles?\b/.test(text)) return 'substance_amount';
  if (/\bcurrency\b|\bcost\b|\bprice\b/.test(text)) return 'currency';
  if (/\bmass\b/.test(text) || /\bcontent\b/.test(text)) return 'mass';
  return null;
}

const URI_UUID_RE =
  /(?<![0-9a-f])[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?![0-9a-f])/gi;
const URI_VERSION_RE = /(?<!\d)(?<!\d\.)\d{2}\.\d{2}\.\d{3}(?!\d)(?!\.\d)/g;
const TIDAS_CATEGORY_SET = new Set(TIDAS_CATEGORIES);

function checkReferenceUriConflict(
  rawUri: unknown,
  refKind: DatasetKind,
  refId: string,
  refVer: string,
): { reason: string; detail: Record<string, unknown> } | null {
  if (typeof rawUri !== 'string') return null;
  const uri = rawUri.trim();
  if (!uri) return null;

  const expectedUuid = refId.toLowerCase();
  const matchedUuids = uri.match(URI_UUID_RE) ?? [];
  for (const found of matchedUuids) {
    if (found.toLowerCase() !== expectedUuid) {
      return {
        reason: `@uri "${uri}" contains UUID "${found}" which conflicts with @refObjectId "${refId}".`,
        detail: { uri, uri_uuid: found, ref_object_id: refId },
      };
    }
  }

  const matchedVersions = uri.match(URI_VERSION_RE) ?? [];
  for (const found of matchedVersions) {
    if (found !== refVer) {
      return {
        reason: `@uri "${uri}" contains version "${found}" which conflicts with @version "${refVer}".`,
        detail: { uri, uri_version: found, ref_version: refVer },
      };
    }
  }

  const expectedCategory = KIND_TO_CATEGORY[refKind];
  const pathOnly = uri.replace(/^[a-z][a-z0-9+.-]*:\/\/[^/?#]*/i, '').split(/[?#]/, 1)[0];
  const segments = pathOnly.split('/').filter(Boolean);
  if (segments.length >= 2) {
    const uuidSegIdx = segments.findIndex((seg) => seg.match(URI_UUID_RE) !== null);
    const catIdx = uuidSegIdx > 0 ? uuidSegIdx - 1 : segments.length - 2;
    const catSeg = segments[catIdx]?.toLowerCase();
    if (catSeg && TIDAS_CATEGORY_SET.has(catSeg) && catSeg !== expectedCategory) {
      return {
        reason: `@uri "${uri}" contains category segment "${catSeg}" which conflicts with @type category "${expectedCategory}".`,
        detail: { uri, uri_category: catSeg, expected_category: expectedCategory },
      };
    }
  }

  return null;
}

type CommittedEntry = {
  exists: boolean;
  payload?: Obj;
  sha256?: string;
};

type ShadowStore = {
  has: (key: string) => boolean;
  get: (key: string) => Obj | undefined;
  getCommitted: (key: string) => CommittedEntry;
  versionsOf: (kind: DatasetKind, uuid: string) => string[];
  hasContacts: boolean;
};

type ContextEntry = {
  kind: DatasetKind;
  entityKey: string;
  payload: Obj;
};

type CandidateEntry = {
  file: string;
  relPath: string;
  raw: unknown;
  kind: DatasetKind | null;
  rootKey: string | null;
  payload: Obj | null;
  entityKey: string | null;
};

type ResolvedUnitGroup = {
  status: 'resolved' | 'unresolved_unit_group' | 'missing_or_ambiguous_reference_unit';
  refUnit: string;
  units: Set<string>;
  unitsLower: Set<string>;
};

type ResolvedFlowProperty = {
  status:
    | 'resolved'
    | 'unresolved_property'
    | 'unresolved_unit_group'
    | 'missing_or_ambiguous_reference_unit';
  propName: string;
  propDim: DimensionFamily | null;
  refUnit: string;
  refUnitDim: DimensionFamily | null;
  units: Set<string>;
  unitsLower: Set<string>;
};

type ResolvedFlowChain = {
  status:
    | 'resolved'
    | 'unresolved_flow'
    | 'missing_or_ambiguous_reference_property'
    | 'unresolved_property'
    | 'unresolved_unit_group'
    | 'missing_or_ambiguous_reference_unit';
  refProp: ResolvedFlowProperty | null;
  secondaryProps: {
    id: string;
    meanValue: number | null;
    resolved: ResolvedFlowProperty;
  }[];
};

function findUniqueByInternalId(rows: unknown, id: unknown): Obj | null {
  if (typeof id !== 'string' && typeof id !== 'number') return null;
  const target = str(id).trim();
  if (!target) return null;
  const matches = asArray(rows).filter((row) => isObj(row) && str(row['@dataSetInternalID']).trim() === target);
  return matches.length === 1 ? (matches[0] as Obj) : null;
}

function parseFiniteNumber(raw: unknown): number | null {
  if (raw === null || raw === undefined || typeof raw === 'boolean') return null;
  if (typeof raw === 'number') return Number.isFinite(raw) ? raw : null;
  if (typeof raw === 'string') {
    const trimmed = raw.trim();
    if (!trimmed) return null;
    const num = Number(trimmed);
    return Number.isFinite(num) ? num : null;
  }
  return null;
}

function resolveUnitGroupBody(ugPayload: Obj | undefined): ResolvedUnitGroup {
  const ugBody = asObj(ugPayload?.unitGroupDataSet);
  if (Object.keys(ugBody).length === 0) {
    return {
      status: 'unresolved_unit_group',
      refUnit: '',
      units: new Set(),
      unitsLower: new Set(),
    };
  }
  const unitsList = asArray(at(ugBody, 'units', 'unit')).filter(isObj);
  const refId = at(ugBody, 'unitGroupInformation', 'quantitativeReference', 'referenceToReferenceUnit');
  const refUnitObj = findUniqueByInternalId(unitsList, refId);
  const refUnit = str(refUnitObj?.name).trim();
  if (!refUnit) {
    return {
      status: 'missing_or_ambiguous_reference_unit',
      refUnit: '',
      units: new Set(),
      unitsLower: new Set(),
    };
  }
  const units = new Set<string>();
  const unitsLower = new Set<string>();
  for (const unit of unitsList) {
    const name = str(unit.name).trim();
    const mean = parseFiniteNumber(unit.meanValue);
    if (name && mean !== null && mean > 0) {
      units.add(name);
      unitsLower.add(name.toLowerCase());
    }
  }
  units.add(refUnit);
  unitsLower.add(refUnit.toLowerCase());
  return { status: 'resolved', refUnit, units, unitsLower };
}

function resolveFlowPropertyBody(fpPayload: Obj | undefined, shadow: ShadowStore): ResolvedFlowProperty {
  const fpBody = asObj(fpPayload?.flowPropertyDataSet);
  if (Object.keys(fpBody).length === 0) {
    return {
      status: 'unresolved_property',
      propName: '',
      propDim: null,
      refUnit: '',
      refUnitDim: null,
      units: new Set(),
      unitsLower: new Set(),
    };
  }
  const nameLangs = extractLangTexts(
    at(fpBody, 'flowPropertiesInformation', 'dataSetInformation', 'common:name'),
  );
  const propName = nameLangs.en || nameLangs.und || Object.values(nameLangs)[0] || '';
  const propDim = flowPropertyDimensionFamily(propName);

  const ugRef = asObj(
    at(fpBody, 'flowPropertiesInformation', 'quantitativeReference', 'referenceToReferenceUnitGroup'),
  );
  const ugKey = referenceKeyOf({ ...ugRef, '@type': ugRef['@type'] ?? 'unit group data set' });
  const ugPayload = ugKey && ugKey.startsWith('unitgroup/') ? shadow.get(ugKey) : undefined;
  const ug = resolveUnitGroupBody(ugPayload);
  if (ug.status !== 'resolved') {
    return {
      status: ug.status,
      propName,
      propDim,
      refUnit: '',
      refUnitDim: null,
      units: new Set(),
      unitsLower: new Set(),
    };
  }
  return {
    status: 'resolved',
    propName,
    propDim,
    refUnit: ug.refUnit,
    refUnitDim: unitDimensionFamily(ug.refUnit),
    units: ug.units,
    unitsLower: ug.unitsLower,
  };
}

function resolveFlowUnitChain(flowPayload: Obj | undefined, shadow: ShadowStore): ResolvedFlowChain {
  const fBody = asObj(flowPayload?.flowDataSet);
  if (Object.keys(fBody).length === 0) {
    return { status: 'unresolved_flow', refProp: null, secondaryProps: [] };
  }
  const fpEntries = asArray(at(fBody, 'flowProperties', 'flowProperty')).filter(isObj);
  const refFpId = at(fBody, 'flowInformation', 'quantitativeReference', 'referenceToReferenceFlowProperty');
  const refFpEntry = findUniqueByInternalId(fpEntries, refFpId);
  if (!refFpEntry) {
    return { status: 'missing_or_ambiguous_reference_property', refProp: null, secondaryProps: [] };
  }
  const refFpRef = asObj(refFpEntry.referenceToFlowPropertyDataSet);
  const refFpKey = referenceKeyOf({
    ...refFpRef,
    '@type': refFpRef['@type'] ?? 'flow property data set',
  });
  const refProp = resolveFlowPropertyBody(
    refFpKey && refFpKey.startsWith('flowproperty/') ? shadow.get(refFpKey) : undefined,
    shadow,
  );
  if (refProp.status !== 'resolved') {
    return { status: refProp.status, refProp, secondaryProps: [] };
  }

  const secondaryProps: ResolvedFlowChain['secondaryProps'] = [];
  const refIdStr = str(refFpId).trim();
  for (const fpEntry of fpEntries) {
    const id = str(fpEntry['@dataSetInternalID']).trim();
    if (id === refIdStr) continue;
    const fpRef = asObj(fpEntry.referenceToFlowPropertyDataSet);
    const fpKey = referenceKeyOf({ ...fpRef, '@type': fpRef['@type'] ?? 'flow property data set' });
    if (!fpKey || !fpKey.startsWith('flowproperty/')) continue;
    const resolved = resolveFlowPropertyBody(shadow.get(fpKey), shadow);
    secondaryProps.push({
      id,
      meanValue: parseFiniteNumber(fpEntry.meanValue),
      resolved,
    });
  }

  return { status: 'resolved', refProp, secondaryProps };
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0;
}

function isNonEmptyLimitations(value: unknown): boolean {
  if (isNonEmptyString(value)) return true;
  if (Array.isArray(value) && value.length > 0 && value.every((item) => isNonEmptyString(item))) {
    return true;
  }
  return false;
}

export function validateManifestDocument(
  doc: unknown,
  opts: {
    root?: string;
    manifestPath?: string;
    shadow?: ShadowStore;
  } = {},
): ValidationIssue[] {
  const issues: ValidationIssue[] = [];
  const filePath = opts.manifestPath ?? 'submission_manifest.json';

  const pushErr = (code: string, pointer: string, message: string, detail?: unknown) => {
    issues.push({
      code,
      severity: 'error',
      entity_key: null,
      path: filePath,
      pointer,
      message,
      ...(detail !== undefined ? { detail } : {}),
    });
  };

  if (!isObj(doc)) {
    pushErr('manifest-invalid-type', '/', 'submission_manifest.json must be a JSON object.');
    return issues;
  }

  const schema = doc.schema;
  const isV2 = schema === MANIFEST_SCHEMA_V2;
  if (schema !== undefined && schema !== null && schema !== MANIFEST_SCHEMA_V2 && schema !== MANIFEST_SCHEMA_V1) {
    pushErr(
      'manifest-invalid-schema',
      '/schema',
      `Manifest schema must be "${MANIFEST_SCHEMA_V2}" or "${MANIFEST_SCHEMA_V1}", got ${JSON.stringify(schema)}.`,
    );
  }

  // Optional abstentions array
  if (doc.abstentions !== undefined) {
    if (!Array.isArray(doc.abstentions)) {
      pushErr('manifest-invalid-abstentions', '/abstentions', 'Manifest "abstentions" must be an array.');
    } else {
      const seenAbs = new Set<string>();
      for (let i = 0; i < doc.abstentions.length; i++) {
        const row = doc.abstentions[i];
        const tid = isObj(row) ? row.target_id : undefined;
        if (!isNonEmptyString(tid)) {
          pushErr('manifest-invalid-abstention', `/abstentions/${i}`, 'Each abstention requires a non-empty target_id.');
        } else if (seenAbs.has(tid)) {
          pushErr('manifest-duplicate-abstention', `/abstentions/${i}`, `Duplicate abstention target_id "${tid}".`);
        } else {
          seenAbs.add(tid);
        }
      }
    }
  }

  // Targets validation
  if (doc.targets !== undefined) {
    if (!Array.isArray(doc.targets)) {
      pushErr('manifest-invalid-targets', '/targets', 'Manifest "targets" must be an array.');
    } else {
      const seenIds = new Set<string>();
      for (let idx = 0; idx < doc.targets.length; idx++) {
        const entry = doc.targets[idx];
        const basePtr = `/targets/${idx}`;
        if (!isObj(entry)) {
          pushErr('manifest-invalid-target', basePtr, `Target[${idx}] must be an object.`);
          continue;
        }
        const tid = entry.target_id;
        if (!isNonEmptyString(tid)) {
          pushErr('manifest-missing-target-id', `${basePtr}/target_id`, `Target[${idx}].target_id must be a non-empty string.`);
        } else if (seenIds.has(tid)) {
          pushErr('manifest-duplicate-target-id', `${basePtr}/target_id`, `Duplicate target_id "${tid}" in manifest.`);
        } else {
          seenIds.add(tid);
        }

        const hasAction = Object.hasOwn(entry, 'action');
        const hasStatus = Object.hasOwn(entry, 'status');
        if (isV2 || hasAction) {
          if (!isNonEmptyString(entry.action) || !CANONICAL_MANIFEST_ACTIONS.has(entry.action)) {
            pushErr(
              'manifest-invalid-action',
              `${basePtr}/action`,
              `Target "${str(tid)}" action must be one of [supply, reuse, limited, decline, report], got ${JSON.stringify(entry.action)}.`,
            );
          } else if (entry.action === 'limited' && !isNonEmptyLimitations(entry.limitations)) {
            pushErr(
              'manifest-missing-limitations',
              `${basePtr}/limitations`,
              `Target "${str(tid)}" has action="limited" and must declare non-empty "limitations".`,
            );
          }
        } else if (hasStatus) {
          if (!isNonEmptyString(entry.status) || !LEGACY_V1_STATUSES.has(entry.status)) {
            pushErr(
              'manifest-invalid-status',
              `${basePtr}/status`,
              `Target "${str(tid)}" status must be a valid v1 status or canonical action, got ${JSON.stringify(entry.status)}.`,
            );
          }
        } else {
          pushErr(
            'manifest-missing-action',
            `${basePtr}/action`,
            `Target "${str(tid)}" must specify canonical "action" (supply|reuse|limited|decline|report).`,
          );
        }

        if (entry.limitations !== undefined && entry.limitations !== null) {
          if (Array.isArray(entry.limitations)) {
            if (!entry.limitations.every((item) => isNonEmptyString(item))) {
              pushErr(
                'manifest-invalid-limitations',
                `${basePtr}/limitations`,
                `Target "${str(tid)}".limitations array entries must be non-empty strings.`,
              );
            }
          } else if (typeof entry.limitations !== 'string') {
            pushErr(
              'manifest-invalid-limitations',
              `${basePtr}/limitations`,
              `Target "${str(tid)}".limitations must be a string or an array of non-empty strings.`,
            );
          }
        }

        if (
          entry.derivation_mode !== undefined &&
          entry.derivation_mode !== null &&
          (!isNonEmptyString(entry.derivation_mode) || !LEGACY_DERIVATION_MODES.has(entry.derivation_mode))
        ) {
          pushErr(
            'manifest-invalid-derivation-mode',
            `${basePtr}/derivation_mode`,
            `Target "${str(tid)}" has invalid derivation_mode ${JSON.stringify(entry.derivation_mode)}.`,
          );
        }

        // entity_keys
        if (entry.entity_keys !== undefined && entry.entity_keys !== null) {
          if (!Array.isArray(entry.entity_keys)) {
            pushErr('manifest-invalid-entity-keys', `${basePtr}/entity_keys`, `Target "${str(tid)}".entity_keys must be an array.`);
          } else {
            for (let kIdx = 0; kIdx < entry.entity_keys.length; kIdx++) {
              const eKey = entry.entity_keys[kIdx];
              if (!isNonEmptyString(eKey) || !ENTITY_KEY_RE.test(eKey)) {
                pushErr(
                  'manifest-invalid-entity-key',
                  `${basePtr}/entity_keys/${kIdx}`,
                  `Invalid entity_key ${JSON.stringify(eKey)} (expected kind/uuid@NN.NN.NNN).`,
                );
              } else if (opts.shadow && !opts.shadow.has(eKey.toLowerCase())) {
                pushErr(
                  'manifest-entity-missing',
                  `${basePtr}/entity_keys/${kIdx}`,
                  `Declared entity_key "${eKey}" does not exist in db or staging.`,
                );
              }
            }
          }
        }

        // artifacts
        if (entry.artifacts !== undefined) {
          if (!Array.isArray(entry.artifacts)) {
            pushErr('manifest-invalid-artifacts', `${basePtr}/artifacts`, `Target "${str(tid)}".artifacts must be an array.`);
          } else {
            for (let aIdx = 0; aIdx < entry.artifacts.length; aIdx++) {
              const art = entry.artifacts[aIdx];
              const aPtr = `${basePtr}/artifacts/${aIdx}`;
              if (!isObj(art)) {
                pushErr('manifest-invalid-artifact', aPtr, 'Each artifact entry must be an object.');
                continue;
              }
              const akind = lower(art.kind);
              const auuid = typeof art.uuid === 'string' ? art.uuid : '';
              const aver = typeof art.version === 'string' ? art.version : '';
              if (!isDatasetKind(akind)) {
                pushErr('manifest-invalid-artifact', `${aPtr}/kind`, `Unknown artifact kind "${akind}".`);
              }
              if (typeof art.uuid !== 'string' || !UUID_RE.test(auuid)) {
                pushErr('manifest-invalid-artifact', `${aPtr}/uuid`, `Invalid artifact UUID ${JSON.stringify(art.uuid)}.`);
              }
              if (typeof art.version !== 'string' || !VERSION_RE.test(aver)) {
                pushErr('manifest-invalid-artifact', `${aPtr}/version`, `Invalid artifact version ${JSON.stringify(art.version)}.`);
              }
              if (opts.shadow && isDatasetKind(akind) && UUID_RE.test(auuid) && VERSION_RE.test(aver)) {
                const akey = entityKey(akind, auuid, aver);
                if (!opts.shadow.has(akey)) {
                  pushErr(
                    'manifest-entity-missing',
                    aPtr,
                    `Declared artifact "${akey}" does not exist in db or staging.`,
                  );
                }
              }
            }
          }
        }

        // evidence_anchors
        if (entry.evidence_anchors !== undefined) {
          if (!Array.isArray(entry.evidence_anchors)) {
            pushErr(
              'manifest-invalid-evidence-anchors',
              `${basePtr}/evidence_anchors`,
              `Target "${str(tid)}".evidence_anchors must be an array.`,
            );
          } else {
            for (let cIdx = 0; cIdx < entry.evidence_anchors.length; cIdx++) {
              const anc = entry.evidence_anchors[cIdx];
              const cPtr = `${basePtr}/evidence_anchors/${cIdx}`;
              if (!isObj(anc)) {
                pushErr('manifest-invalid-evidence-anchor', cPtr, 'Each evidence_anchor must be an object.');
                continue;
              }
              if (anc.doc_id !== undefined && anc.doc_id !== null && !isNonEmptyString(anc.doc_id)) {
                pushErr('manifest-invalid-evidence-anchor', `${cPtr}/doc_id`, 'evidence_anchor.doc_id must be a non-empty string.');
              }
              if (
                anc.page !== undefined &&
                anc.page !== null &&
                (typeof anc.page !== 'number' || !Number.isInteger(anc.page) || anc.page < 1)
              ) {
                pushErr('manifest-invalid-evidence-anchor', `${cPtr}/page`, 'evidence_anchor.page must be an integer >= 1.');
              }
              if (anc.pages !== undefined && anc.pages !== null) {
                if (
                  !Array.isArray(anc.pages) ||
                  anc.pages.length === 0 ||
                  !anc.pages.every((p) => typeof p === 'number' && Number.isInteger(p) && p >= 1)
                ) {
                  pushErr(
                    'manifest-invalid-evidence-anchor',
                    `${cPtr}/pages`,
                    'evidence_anchor.pages must be a non-empty array of integers >= 1.',
                  );
                }
              }
              if (anc.locator !== undefined && anc.locator !== null && !isNonEmptyString(anc.locator)) {
                pushErr('manifest-invalid-evidence-anchor', `${cPtr}/locator`, 'evidence_anchor.locator must be a non-empty string.');
              }
              if (opts.root && (anc.source_relpath !== undefined || anc.source_sha256 !== undefined)) {
                verifyAnchoredFile(opts.root, anc.source_relpath, anc.source_sha256, cPtr, pushErr);
              }
            }
          }
        }

        // quantities
        if (entry.quantities !== undefined && entry.quantities !== null) {
          if (!isObj(entry.quantities)) {
            pushErr(
              'manifest-invalid-quantities',
              `${basePtr}/quantities`,
              `Target "${str(tid)}".quantities must be an object.`,
            );
          } else {
            for (const [qname, qval] of Object.entries(entry.quantities)) {
              const qPtr = `${basePtr}/quantities/${escapePointerToken(qname)}`;
              if (!isNonEmptyString(qname)) {
                pushErr(
                  'manifest-invalid-quantities',
                  qPtr,
                  `Target "${str(tid)}".quantities field names must be non-empty strings.`,
                );
                continue;
              }
              if (!isObj(qval) || parseFiniteNumber(qval.value) === null || !isNonEmptyString(qval.unit)) {
                pushErr(
                  'manifest-invalid-quantities',
                  qPtr,
                  `Target "${str(tid)}".quantities[${JSON.stringify(qname)}] requires finite numeric "value" and non-empty "unit".`,
                );
              }
            }
          }
        }
      }
    }
  }

  // Top-level exchange_anchors (all 6 fields mandatory + source_relpath/source_sha256 integrity)
  if (doc.exchange_anchors !== undefined && doc.exchange_anchors !== null) {
    if (!Array.isArray(doc.exchange_anchors)) {
      pushErr('manifest-invalid-exchange-anchors', '/exchange_anchors', 'Manifest "exchange_anchors" must be an array.');
    } else {
      for (let i = 0; i < doc.exchange_anchors.length; i++) {
        const anchor = doc.exchange_anchors[i];
        const aPtr = `/exchange_anchors/${i}`;
        if (!isObj(anchor)) {
          pushErr('manifest-invalid-exchange-anchor', aPtr, 'Each exchange_anchors entry must be an object.');
          continue;
        }
        if (
          !isNonEmptyString(anchor.process_key) ||
          !ENTITY_KEY_RE.test(anchor.process_key) ||
          !anchor.process_key.toLowerCase().startsWith('process/')
        ) {
          pushErr(
            'manifest-invalid-exchange-anchor',
            `${aPtr}/process_key`,
            `exchange_anchors[${i}].process_key must be a valid process entity key (process/<uuid>@<XX.XX.XXX>), got ${JSON.stringify(anchor.process_key)}.`,
          );
        }
        const eid = anchor.exchange_id;
        const validEid =
          isNonEmptyString(eid) || (typeof eid === 'number' && Number.isInteger(eid) && eid >= 0);
        if (!validEid) {
          pushErr(
            'manifest-invalid-exchange-anchor',
            `${aPtr}/exchange_id`,
            `exchange_anchors[${i}].exchange_id must be a non-empty string or non-negative integer.`,
          );
        }
        if (typeof anchor.source_uuid !== 'string' || !UUID_RE.test(anchor.source_uuid)) {
          pushErr(
            'manifest-invalid-exchange-anchor',
            `${aPtr}/source_uuid`,
            `exchange_anchors[${i}].source_uuid must be a valid UUID, got ${JSON.stringify(anchor.source_uuid)}.`,
          );
        }
        if (typeof anchor.source_version !== 'string' || !VERSION_RE.test(anchor.source_version)) {
          pushErr(
            'manifest-invalid-exchange-anchor',
            `${aPtr}/source_version`,
            `exchange_anchors[${i}].source_version must be a valid version (XX.XX.XXX), got ${JSON.stringify(anchor.source_version)}.`,
          );
        }
        if (opts.root) {
          verifyAnchoredFile(opts.root, anchor.source_relpath, anchor.source_sha256, aPtr, pushErr);
        } else {
          if (
            !isNonEmptyString(anchor.source_relpath) ||
            isAbsolute(anchor.source_relpath) ||
            anchor.source_relpath.split(/[\\/]/).includes('..')
          ) {
            pushErr(
              'manifest-invalid-exchange-anchor',
              `${aPtr}/source_relpath`,
              `exchange_anchors[${i}].source_relpath must be an in-workspace relative path.`,
            );
          }
          if (!isNonEmptyString(anchor.source_sha256) || !SHA256_RE.test(anchor.source_sha256)) {
            pushErr(
              'manifest-invalid-exchange-anchor',
              `${aPtr}/source_sha256`,
              'source_sha256 must be a 64-char lowercase hex SHA-256.',
            );
          }
        }
      }
    }
  }

  return issues;
}

function verifyAnchoredFile(
  root: string,
  rawRelPath: unknown,
  rawSha256: unknown,
  pointer: string,
  pushErr: (code: string, pointer: string, message: string, detail?: unknown) => void,
): void {
  let relValid = true;
  if (!isNonEmptyString(rawRelPath)) {
    pushErr('evidence-file-missing', `${pointer}/source_relpath`, `Missing source_relpath at ${pointer}.`);
    relValid = false;
  } else if (isAbsolute(rawRelPath) || rawRelPath.split(/[\\/]/).includes('..')) {
    pushErr(
      'evidence-path-out-of-scope',
      `${pointer}/source_relpath`,
      `source_relpath "${rawRelPath}" at ${pointer} must be a relative path inside the workspace.`,
    );
    relValid = false;
  }

  let shaValid = true;
  if (!isNonEmptyString(rawSha256) || !SHA256_RE.test(rawSha256)) {
    pushErr(
      'evidence-invalid-sha256',
      `${pointer}/source_sha256`,
      `source_sha256 at ${pointer} must be a 64-character lowercase hex SHA-256 digest.`,
    );
    shaValid = false;
  }

  if (!relValid) return;
  let resolved: string;
  try {
    resolved = workspacePath(root, rawRelPath as string);
  } catch {
    pushErr(
      'evidence-path-out-of-scope',
      `${pointer}/source_relpath`,
      `source_relpath "${rawRelPath as string}" at ${pointer} resolves outside the workspace.`,
    );
    return;
  }
  if (!existsSync(resolved) || !lstatSync(resolved).isFile()) {
    pushErr(
      'evidence-file-missing',
      `${pointer}/source_relpath`,
      `Anchored evidence file "${rawRelPath as string}" at ${pointer} does not exist inside the workspace.`,
    );
    return;
  }
  if (!shaValid) return;
  const actualSha = sha256File(resolved);
  if (actualSha !== rawSha256) {
    pushErr(
      'evidence-sha256-mismatch',
      `${pointer}/source_sha256`,
      `SHA-256 mismatch for "${rawRelPath as string}" at ${pointer}: declared ${rawSha256 as string}, actual ${actualSha}.`,
      { file: rawRelPath, expected_sha256: rawSha256, actual_sha256: actualSha },
    );
  }
}

function readExpectedRequestDigest(root: string): string | null {
  const goalPath = join(root, 'public_goal.json');
  if (!existsSync(goalPath)) return null;
  try {
    const safeGoalPath = workspacePath(root, goalPath);
    if (!lstatSync(safeGoalPath).isFile()) return null;
    const raw: unknown = JSON.parse(readFileSync(safeGoalPath, 'utf8'));
    if (!isObj(raw)) return null;
    const commission = asObj(raw.commission);
    const candidate = isNonEmptyString(commission.request_digest)
      ? commission.request_digest.trim()
      : isNonEmptyString(raw.request_digest)
        ? raw.request_digest.trim()
        : null;
    return candidate && SHA256_RE.test(candidate) ? candidate : null;
  } catch {
    return null;
  }
}

export function validateHandoffDocument(
  doc: unknown,
  handoffPath = 'handoff.json',
  opts: { expectedRequestDigest?: string | null } = {},
): ValidationIssue[] {
  const issues: ValidationIssue[] = [];
  const pushErr = (code: string, pointer: string, message: string, detail?: unknown) => {
    issues.push({
      code,
      severity: 'error',
      entity_key: null,
      path: handoffPath,
      pointer,
      message,
      ...(detail !== undefined ? { detail } : {}),
    });
  };

  if (!isObj(doc)) {
    pushErr('handoff-invalid-type', '/', 'handoff.json must be a JSON object.');
    return issues;
  }
  if (!isNonEmptyString(doc.request_digest) || !SHA256_RE.test(doc.request_digest)) {
    pushErr(
      'handoff-invalid-request-digest',
      '/request_digest',
      'handoff.json requires "request_digest" as a 64-character lowercase hex SHA-256 string.',
    );
  } else if (opts.expectedRequestDigest && doc.request_digest !== opts.expectedRequestDigest) {
    pushErr(
      'handoff-request-digest-mismatch',
      '/request_digest',
      `handoff.json "request_digest" (${doc.request_digest}) does not match public_goal.json request_digest (${opts.expectedRequestDigest}).`,
      {
        expected_request_digest: opts.expectedRequestDigest,
        actual_request_digest: doc.request_digest,
      },
    );
  }
  if (!isNonEmptyString(doc.status) || !HANDOFF_STATUSES.has(doc.status)) {
    pushErr(
      'handoff-invalid-status',
      '/status',
      `handoff.json "status" must be one of [ready, blocked, no_public_data, technical_failure], got ${JSON.stringify(doc.status)}.`,
    );
  }
  if (!isNonEmptyString(doc.summary)) {
    pushErr('handoff-missing-summary', '/summary', 'handoff.json requires a non-empty "summary" string.');
  }
  if (!Array.isArray(doc.friction) || !doc.friction.every((f) => typeof f === 'string')) {
    pushErr('handoff-invalid-friction', '/friction', 'handoff.json requires "friction" as an array of strings.');
  }
  if (doc.no_change !== undefined && typeof doc.no_change !== 'boolean') {
    pushErr('handoff-invalid-no-change', '/no_change', 'handoff.json "no_change" must be a boolean when provided.');
  }
  if (doc.status === 'no_public_data') {
    const searches = doc.search_evidence;
    if (!Array.isArray(searches) || searches.length === 0) {
      pushErr(
        'handoff-missing-search-evidence',
        '/search_evidence',
        'handoff.json with status="no_public_data" requires a non-empty "search_evidence" array.',
      );
    } else {
      for (let i = 0; i < searches.length; i++) {
        const item = searches[i];
        if (
          !isObj(item) ||
          !isNonEmptyString(item.source) ||
          !isNonEmptyString(item.query) ||
          !isNonEmptyString(item.outcome)
        ) {
          pushErr(
            'handoff-invalid-search-evidence',
            `/search_evidence/${i}`,
            `search_evidence[${i}] must be an object with non-empty string fields "source", "query", and "outcome".`,
          );
        }
      }
    }
  }
  return issues;
}

function buildShadowStore(
  root: string,
  candidates: CandidateEntry[],
  stagingContext: ContextEntry[] = [],
): { shadow: ShadowStore; close: () => void } {
  const baseKeys = new Set<string>();
  const baseEntitySha = new Map<string, string>();
  const committedNative = new Map<string, Obj>();
  const committedCache = new Map<string, Obj>();
  const versionsIndex = new Map<string, Set<string>>();
  const overlay = new Map<string, Obj>();

  const recordKeyVersion = (key: string) => {
    const [family, ver] = key.split('@');
    if (!family || !ver) return;
    let set = versionsIndex.get(family);
    if (!set) {
      set = new Set<string>();
      versionsIndex.set(family, set);
    }
    set.add(ver);
  };

  let db: DatabaseSync | null = null;
  const dbPath = join(root, 'db', 'lci_store.sqlite');
  if (existsSync(dbPath)) {
    db = openStoreReadOnly(root);
    const entityCols = new Set(db.prepare('PRAGMA table_info(entities)').all().map((r) => str(r.name)));
    const hasShaCol = entityCols.has('payload_sha256');
    const stmt = hasShaCol
      ? db.prepare('SELECT key, payload_sha256 FROM entities')
      : db.prepare('SELECT key FROM entities');
    for (const row of stmt.iterate()) {
      const key = str(row.key).toLowerCase();
      baseKeys.add(key);
      if (hasShaCol && isNonEmptyString(row.payload_sha256)) {
        baseEntitySha.set(key, row.payload_sha256.trim());
      }
      recordKeyVersion(key);
    }
  }

  // Also include any native JSON files under db/<category>/
  for (const cat of TIDAS_CATEGORIES) {
    const dir = join(root, 'db', cat);
    if (!existsSync(dir) || !lstatSync(dir).isDirectory()) continue;
    for (const fileName of readdirSync(dir).filter((n) => n.endsWith('.json')).sort()) {
      const full = join(dir, fileName);
      if (!lstatSync(full).isFile()) continue;
      try {
        const raw: unknown = JSON.parse(readFileSync(full, 'utf8'));
        const unwrapped = unwrapDatasetPayload(raw);
        if (!unwrapped) continue;
        const body = asObj(unwrapped.payload[unwrapped.rootKey]);
        const info = asObj(body[unwrapped.meta.infoKey]);
        const dsi = asObj(info.dataSetInformation);
        const pub = asObj(at(body, 'administrativeInformation', 'publicationAndOwnership'));
        const uuid = str(dsi['common:UUID'] ?? dsi.UUID).trim();
        const ver = str(pub['common:dataSetVersion'] ?? pub.dataSetVersion).trim();
        if (UUID_RE.test(uuid) && VERSION_RE.test(ver)) {
          const key = entityKey(unwrapped.meta.kind, uuid, ver);
          baseKeys.add(key);
          recordKeyVersion(key);
          committedNative.set(key, unwrapped.payload);
        }
      } catch {
        // ignore unreadable native file
      }
    }
  }

  // Read-only sibling staging/ context (lower priority than candidate targets; never marks committed baseline)
  for (const ctx of stagingContext) {
    overlay.set(ctx.entityKey, ctx.payload);
    recordKeyVersion(ctx.entityKey);
  }

  // Candidate target datasets overlay both db/ and sibling staging/ context
  for (const cand of candidates) {
    if (cand.entityKey && cand.payload) {
      overlay.set(cand.entityKey, cand.payload);
      recordKeyVersion(cand.entityKey);
    }
  }

  const lookupStmt = db ? db.prepare('SELECT payload_json FROM payloads WHERE key = ?') : null;
  const hasContacts =
    [...baseKeys].some((k) => k.startsWith('contact/')) ||
    stagingContext.some((c) => c.kind === 'contact') ||
    candidates.some((c) => c.kind === 'contact');

  const getCommitted = (key: string): CommittedEntry => {
    const k = key.toLowerCase();
    if (!baseKeys.has(k)) return { exists: false };
    if (committedCache.has(k)) {
      return { exists: true, payload: committedCache.get(k) };
    }
    if (lookupStmt) {
      const row = lookupStmt.get(k);
      if (row) {
        const parsed = asObj(JSON.parse(str(row.payload_json)));
        committedCache.set(k, parsed);
        return { exists: true, payload: parsed };
      }
    }
    if (committedNative.has(k)) {
      return { exists: true, payload: committedNative.get(k) };
    }
    return { exists: true, sha256: baseEntitySha.get(k) };
  };

  const shadow: ShadowStore = {
    has(key: string): boolean {
      const k = key.toLowerCase();
      return overlay.has(k) || baseKeys.has(k);
    },
    get(key: string): Obj | undefined {
      const k = key.toLowerCase();
      if (overlay.has(k)) return overlay.get(k);
      const committed = getCommitted(k);
      return committed.payload;
    },
    getCommitted,
    versionsOf(kind: DatasetKind, uuid: string): string[] {
      const set = versionsIndex.get(`${kind}/${uuid.toLowerCase()}`);
      return set ? [...set].sort() : [];
    },
    hasContacts,
  };

  return {
    shadow,
    close: () => {
      if (db) db.close();
    },
  };
}

export function validateWorkspace(
  root: string,
  opts: {
    target?: string;
    manifest?: string;
    handoff?: string;
    schemaDir?: string;
  } = {},
): {
  ok: boolean;
  issues: ValidationIssue[];
  checked_files: string[];
} {
  const issues: ValidationIssue[] = [];
  const checkedFiles: string[] = [];
  const candidateFiles: string[] = [];
  let isSingleFileTarget = false;

  // Resolve target dataset files
  if (opts.target !== undefined) {
    const resolvedTarget = workspacePath(root, opts.target);
    if (!existsSync(resolvedTarget)) {
      throw new Error(`Validation target not found: ${opts.target}`);
    }
    const stat = lstatSync(resolvedTarget);
    if (stat.isFile()) {
      isSingleFileTarget = true;
      candidateFiles.push(resolvedTarget);
    } else if (stat.isDirectory()) {
      for (const entry of readdirSync(resolvedTarget, { recursive: true, withFileTypes: true })) {
        if (!entry.name.endsWith('.json') || entry.isDirectory()) continue;
        const full = join(entry.parentPath, entry.name);
        const safe = workspacePath(root, full, resolvedTarget);
        if (!lstatSync(safe).isFile()) {
          issues.push({
            code: 'invalid-candidate-file',
            severity: 'error',
            entity_key: null,
            path: toPosixRelPath(root, full),
            message: 'Staged dataset must be a regular file inside the workspace.',
          });
          continue;
        }
        candidateFiles.push(safe);
      }
      candidateFiles.sort();
    } else {
      throw new Error(`Validation target must be a regular file or directory: ${opts.target}`);
    }
  } else {
    const defaultStaging = join(root, 'staging');
    if (existsSync(defaultStaging) && lstatSync(defaultStaging).isDirectory()) {
      for (const entry of readdirSync(defaultStaging, { recursive: true, withFileTypes: true })) {
        if (!entry.name.endsWith('.json') || entry.isDirectory()) continue;
        const full = join(entry.parentPath, entry.name);
        const safe = workspacePath(root, full, defaultStaging);
        if (!lstatSync(safe).isFile()) {
          issues.push({
            code: 'invalid-candidate-file',
            severity: 'error',
            entity_key: null,
            path: toPosixRelPath(root, full),
            message: 'Staged dataset must be a regular file inside staging/.',
          });
          continue;
        }
        candidateFiles.push(safe);
      }
      candidateFiles.sort();
    }
  }

  const validator = new TidasSchemaValidator(resolveTidasSchemaDir(root, opts.schemaDir));
  const candidates: CandidateEntry[] = [];
  const seenEntityKeys = new Map<string, string>();

  // Parse all candidate files & run Check 1 (Full TIDAS JSON Schema & Required Fields)
  for (const file of candidateFiles) {
    const relPath = toPosixRelPath(root, file);
    checkedFiles.push(relPath);
    let raw: unknown;
    try {
      raw = JSON.parse(readFileSync(file, 'utf8'));
    } catch (error) {
      issues.push({
        code: 'invalid-json',
        severity: 'error',
        entity_key: null,
        path: relPath,
        message: `Failed to parse JSON: ${error instanceof Error ? error.message : String(error)}`,
      });
      continue;
    }

    const unwrapped = unwrapDatasetPayload(raw);
    if (!unwrapped) {
      issues.push({
        code: 'unknown-dataset-kind',
        severity: 'error',
        entity_key: null,
        path: relPath,
        message:
          'JSON file does not contain a recognized TIDAS dataset root (processDataSet, flowDataSet, sourceDataSet, lifeCycleModelDataSet, contactDataSet, unitGroupDataSet, flowPropertyDataSet, or LCIAMethodDataSet).',
      });
      continue;
    }

    const { rootKey, meta, payload } = unwrapped;
    const body = asObj(payload[rootKey]);
    const info = asObj(body[meta.infoKey]);
    const dsi = asObj(info.dataSetInformation);
    const pub = asObj(at(body, 'administrativeInformation', 'publicationAndOwnership'));
    const uuidRaw = str(dsi['common:UUID'] ?? dsi.UUID).trim();
    const versionRaw = str(pub['common:dataSetVersion'] ?? pub.dataSetVersion).trim();
    const eKey =
      UUID_RE.test(uuidRaw) && VERSION_RE.test(versionRaw)
        ? entityKey(meta.kind, uuidRaw, versionRaw)
        : null;

    if (eKey) {
      const prevPath = seenEntityKeys.get(eKey);
      if (prevPath) {
        issues.push({
          code: 'duplicate-entity-key',
          severity: 'error',
          entity_key: eKey,
          path: relPath,
          message: `Duplicate staged dataset identity "${eKey}" (also staged at "${prevPath}").`,
        });
      } else {
        seenEntityKeys.set(eKey, relPath);
      }
    }

    // Check 1: Full TIDAS JSON Schema validation
    const schemaErrors = validator.validateKind(meta.kind, payload, 50);
    for (const err of schemaErrors) {
      issues.push({
        code: err.keyword === 'required' ? 'schema-required-field' : 'schema-validation-error',
        severity: 'error',
        entity_key: eKey,
        path: relPath,
        pointer: err.pointer,
        message: err.message,
      });
    }

    candidates.push({
      file,
      relPath,
      raw,
      kind: meta.kind,
      rootKey,
      payload,
      entityKey: eKey,
    });
  }

  // In single-file validation mode, load existing staging/ datasets as read-only reference context
  const stagingContext: ContextEntry[] = [];
  if (isSingleFileTarget) {
    const targetSet = new Set(candidateFiles);
    const defaultStaging = join(root, 'staging');
    if (existsSync(defaultStaging) && lstatSync(defaultStaging).isDirectory()) {
      const siblingFiles: string[] = [];
      for (const entry of readdirSync(defaultStaging, { recursive: true, withFileTypes: true })) {
        if (!entry.name.endsWith('.json') || entry.isDirectory()) continue;
        const full = join(entry.parentPath, entry.name);
        try {
          const safe = workspacePath(root, full, defaultStaging);
          if (targetSet.has(safe) || !lstatSync(safe).isFile()) continue;
          siblingFiles.push(safe);
        } catch {
          // ignore out-of-scope entries in read-only staging context
        }
      }
      siblingFiles.sort();
      for (const file of siblingFiles) {
        try {
          const raw: unknown = JSON.parse(readFileSync(file, 'utf8'));
          const unwrapped = unwrapDatasetPayload(raw);
          if (!unwrapped) continue;
          const body = asObj(unwrapped.payload[unwrapped.rootKey]);
          const info = asObj(body[unwrapped.meta.infoKey]);
          const dsi = asObj(info.dataSetInformation);
          const pub = asObj(at(body, 'administrativeInformation', 'publicationAndOwnership'));
          const uuidRaw = str(dsi['common:UUID'] ?? dsi.UUID).trim();
          const versionRaw = str(pub['common:dataSetVersion'] ?? pub.dataSetVersion).trim();
          if (UUID_RE.test(uuidRaw) && VERSION_RE.test(versionRaw)) {
            stagingContext.push({
              kind: unwrapped.meta.kind,
              entityKey: entityKey(unwrapped.meta.kind, uuidRaw, versionRaw),
              payload: unwrapped.payload,
            });
          }
        } catch {
          // ignore invalid sibling staged files when constructing read-only reference context
        }
      }
    }
  }

  const benchMode = readBenchMode(root);
  const readonlyCategories = new Set<string>(DEFAULT_READONLY_CATEGORIES);
  if (Array.isArray(benchMode.readonly_categories)) {
    for (const cat of benchMode.readonly_categories) {
      const norm = lower(cat);
      if (norm) readonlyCategories.add(norm);
    }
  }

  const { shadow, close } = buildShadowStore(root, candidates, stagingContext);
  try {
    // Checks 2, 3, 4 on every parsed candidate dataset
    for (const cand of candidates) {
      if (!cand.kind || !cand.rootKey || !cand.payload) continue;
      const { kind, rootKey, payload, relPath, entityKey: eKey } = cand;
      const body = asObj(payload[rootKey]);

      // Check 1B: Read-only category protection
      const category = KIND_TO_CATEGORY[kind];
      if (readonlyCategories.has(category)) {
        issues.push({
          code: 'readonly-category-violation',
          severity: 'error',
          entity_key: eKey,
          path: relPath,
          message: `Cannot stage or modify dataset in read-only category "${category}" (${eKey ?? relPath}).`,
          detail: { category, kind, key: eKey },
        });
      }

      // Check 1C: Immutable committed version protection (db/lci_store.sqlite + native db/)
      if (eKey) {
        const committed = shadow.getCommitted(eKey);
        if (committed.exists) {
          const candBytes = canonicalJsonBytes(stripPlatformFields(payload));
          const candSha = sha256Bytes(candBytes);
          let differs = true;
          let existingSha: string | undefined;
          if (committed.payload) {
            const baseBytes = canonicalJsonBytes(stripPlatformFields(committed.payload));
            existingSha = sha256Bytes(baseBytes);
            differs = !baseBytes.equals(candBytes);
          } else if (committed.sha256) {
            existingSha = committed.sha256;
            differs = existingSha !== candSha;
          }
          if (differs) {
            issues.push({
              code: 'committed-version-collision',
              severity: 'error',
              entity_key: eKey,
              path: relPath,
              message: `Committed version "${eKey}" already exists in db/ with different payload bytes and is immutable. Bump dataSetVersion when revising an existing dataset.`,
              detail: {
                key: eKey,
                ...(existingSha ? { existing_sha256: existingSha } : {}),
                candidate_sha256: candSha,
              },
            });
          }
        }
      }

      // Check 2A: Exact reference existence check across db ⊕ staging + @uri consistency
      const unresolvedPointers = new Set<string>();
      for (const [pointer, ref] of nestedReferences(payload)) {
        const refTypeRaw = str(ref['@type']).trim();
        const refTypeLower = refTypeRaw.toLowerCase();
        if (refTypeLower === 'other external file') continue;

        const refId = str(ref['@refObjectId']).trim();
        const refVer = str(ref['@version']).trim();
        if (!UUID_RE.test(refId)) {
          issues.push({
            code: 'invalid-reference-identifier',
            severity: 'error',
            entity_key: eKey,
            path: relPath,
            pointer,
            message: `Invalid @refObjectId "${refId}" at ${pointer}.`,
          });
          unresolvedPointers.add(pointer);
          continue;
        }
        const refKind = REFERENCE_TYPES[refTypeLower];
        if (!refKind) {
          issues.push({
            code: 'invalid-reference-type',
            severity: 'error',
            entity_key: eKey,
            path: relPath,
            pointer,
            message: `Unknown reference @type "${refTypeRaw}" at ${pointer}.`,
          });
          unresolvedPointers.add(pointer);
          continue;
        }
        if (!VERSION_RE.test(refVer)) {
          issues.push({
            code: 'invalid-reference-version',
            severity: 'error',
            entity_key: eKey,
            path: relPath,
            pointer,
            message: `Missing or invalid @version "${refVer}" (expected NN.NN.NNN) at ${pointer}.`,
          });
          unresolvedPointers.add(pointer);
          continue;
        }

        // Verify optional @uri does not conflict with @type / @refObjectId / @version
        const uriConflict = checkReferenceUriConflict(ref['@uri'], refKind, refId, refVer);
        if (uriConflict) {
          issues.push({
            code: 'reference-uri-conflict',
            severity: 'error',
            entity_key: eKey,
            path: relPath,
            pointer: `${pointer}/@uri`,
            message: `Reference ${uriConflict.reason}`,
            detail: uriConflict.detail,
          });
        }

        const targetKey = entityKey(refKind, refId, refVer);
        // Neutral contact-omission rule matching lci_bench/schemas.py:166-168
        if (!shadow.hasContacts && refKind === 'contact') continue;

        if (!shadow.has(targetKey)) {
          const otherVersions = shadow.versionsOf(refKind, refId);
          const versionHint =
            otherVersions.length > 0 ? ` (available versions in workspace: ${otherVersions.join(', ')})` : '';
          issues.push({
            code: 'unresolved-reference',
            severity: 'error',
            entity_key: eKey,
            path: relPath,
            pointer,
            message: `Referenced dataset "${targetKey}" at ${pointer} does not exist in db or staging${versionHint}.`,
            detail: { target_key: targetKey, available_versions: otherVersions },
          });
          unresolvedPointers.add(pointer);
        }
      }

      // Check 2B + 3 + 4 per dataset kind
      if (kind === 'process') {
        const exchangesRaw = asArray(at(body, 'exchanges', 'exchange'));
        const exchangeIdSet = new Set<string>();
        const exchangeDirectionById = new Map<string, string>();
        const duplicateIds = new Set<string>();
        for (let idx = 0; idx < exchangesRaw.length; idx++) {
          const ex = exchangesRaw[idx];
          if (!isObj(ex)) continue;
          const eid = str(ex['@dataSetInternalID']).trim();
          if (!eid) continue;
          if (exchangeIdSet.has(eid)) {
            if (!duplicateIds.has(eid)) {
              duplicateIds.add(eid);
              issues.push({
                code: 'duplicate-exchange-internal-id',
                severity: 'error',
                entity_key: eKey,
                path: relPath,
                pointer: `/processDataSet/exchanges/exchange/${idx}/@dataSetInternalID`,
                message: `Duplicate exchange @dataSetInternalID "${eid}" in process.`,
              });
            }
          } else {
            exchangeIdSet.add(eid);
            exchangeDirectionById.set(eid, str(ex.exchangeDirection).trim());
          }
        }

        // Check 2B: quantitativeReference.referenceToReferenceFlow -> existing exchange @dataSetInternalID
        const qref = asObj(at(body, 'processInformation', 'quantitativeReference'));
        const qrefType = str(qref['@type']).trim();
        const refFlowIds = asArray(qref.referenceToReferenceFlow)
          .filter((x) => x !== null && x !== undefined && str(x).trim() !== '')
          .map((x) => str(x).trim());
        if (qrefType === 'Reference flow(s)' && refFlowIds.length === 0) {
          issues.push({
            code: 'missing-qref-reference-flow',
            severity: 'error',
            entity_key: eKey,
            path: relPath,
            pointer: '/processDataSet/processInformation/quantitativeReference/referenceToReferenceFlow',
            message: 'quantitativeReference has @type="Reference flow(s)" but referenceToReferenceFlow is empty.',
          });
        }
        for (const refFlowId of refFlowIds) {
          if (!exchangeIdSet.has(refFlowId)) {
            issues.push({
              code: 'broken-qref-internal-id',
              severity: 'error',
              entity_key: eKey,
              path: relPath,
              pointer: '/processDataSet/processInformation/quantitativeReference/referenceToReferenceFlow',
              message: `quantitativeReference.referenceToReferenceFlow "${refFlowId}" does not match any exchange @dataSetInternalID (available: [${[...exchangeIdSet].join(', ')}]).`,
            });
          }
        }

        // Check 3 (Unit Dimension) & Check 4 (Arithmetic Allocation Sum) per exchange
        for (let idx = 0; idx < exchangesRaw.length; idx++) {
          const ex = exchangesRaw[idx];
          if (!isObj(ex)) continue;
          const eid = str(ex['@dataSetInternalID']).trim() || String(idx);
          const exPtr = `/processDataSet/exchanges/exchange/${idx}`;

          // Check 3: Explicit Unit Dimension Mismatch
          const flowRef = asObj(ex.referenceToFlowDataSet);
          const flowKey = referenceKeyOf({
            ...flowRef,
            '@type': flowRef['@type'] ?? 'flow data set',
          });
          if (flowKey && shadow.has(flowKey)) {
            const chain = resolveFlowUnitChain(shadow.get(flowKey), shadow);
            if (chain.status !== 'resolved' || !chain.refProp) {
              issues.push({
                code: 'broken-unit-chain',
                severity: 'error',
                entity_key: eKey,
                path: relPath,
                pointer: `${exPtr}/referenceToFlowDataSet`,
                message: `Exchange "${eid}" flow "${flowKey}" has incomplete flow -> flowproperty -> unitgroup chain (${chain.status}).`,
                detail: { exchange_id: eid, flow_key: flowKey, chain_status: chain.status },
              });
            } else {
              const { refProp, secondaryProps } = chain;
              // Check flowProperty declared dimension vs unitGroup reference unit dimension
              if (refProp.propDim && refProp.refUnitDim && refProp.propDim !== refProp.refUnitDim) {
                issues.push({
                  code: 'unit-dimension-mismatch',
                  severity: 'error',
                  entity_key: eKey,
                  path: relPath,
                  pointer: `${exPtr}/referenceToFlowDataSet`,
                  message: `Exchange "${eid}" flow "${flowKey}" pairs flow property "${refProp.propName}" (${refProp.propDim}) with incompatible unit "${refProp.refUnit}" (${refProp.refUnitDim}).`,
                  detail: {
                    exchange_id: eid,
                    flow_key: flowKey,
                    flow_property: refProp.propName,
                    flow_property_dimension: refProp.propDim,
                    reference_unit: refProp.refUnit,
                    reference_unit_dimension: refProp.refUnitDim,
                  },
                });
              }

              // Check explicit exchange unit if declared
              const declaredUnit = str(ex.unit ?? ex['@unit']).trim();
              if (declaredUnit) {
                const declaredLower = declaredUnit.toLowerCase();
                const inUnitGroup =
                  refProp.units.has(declaredUnit) || refProp.unitsLower.has(declaredLower);
                if (!inUnitGroup) {
                  const declaredDim = unitDimensionFamily(declaredUnit);
                  if (declaredDim === null) {
                    issues.push({
                      code: 'unknown-unit-dimension',
                      severity: 'error',
                      entity_key: eKey,
                      path: relPath,
                      pointer: `${exPtr}/unit`,
                      message: `Exchange "${eid}" declares unknown unit "${declaredUnit}" not present in unit group for reference unit "${refProp.refUnit}".`,
                      detail: {
                        exchange_id: eid,
                        declared_unit: declaredUnit,
                        reference_unit: refProp.refUnit,
                      },
                    });
                  } else if (refProp.refUnitDim === null || declaredDim !== refProp.refUnitDim) {
                    // Check if flow explicitly provides a secondary flow property with finite positive conversion basis
                    const hasConversionBasis = secondaryProps.some(
                      (sp) =>
                        sp.meanValue !== null &&
                        sp.meanValue > 0 &&
                        sp.resolved.status === 'resolved' &&
                        (sp.resolved.units.has(declaredUnit) ||
                          sp.resolved.unitsLower.has(declaredLower) ||
                          sp.resolved.refUnitDim === declaredDim),
                    );
                    if (!hasConversionBasis) {
                      issues.push({
                        code: 'unit-dimension-mismatch',
                        severity: 'error',
                        entity_key: eKey,
                        path: relPath,
                        pointer: `${exPtr}/unit`,
                        message: `Exchange "${eid}" declares unit "${declaredUnit}" (${declaredDim}) incompatible with flow property "${refProp.propName || 'reference'}" / unit "${refProp.refUnit}" (${refProp.refUnitDim ?? 'unknown'}) without a conversion basis.`,
                        detail: {
                          exchange_id: eid,
                          declared_unit: declaredUnit,
                          declared_dimension: declaredDim,
                          reference_unit: refProp.refUnit,
                          reference_dimension: refProp.refUnitDim,
                        },
                      });
                    }
                  }
                }
              }
            }
          }

          // Check 4: Arithmetic Allocation Sum Check
          if (isObj(ex.allocations) && ex.allocations.allocation !== undefined) {
            const allocList = asArray(ex.allocations.allocation);
            if (allocList.length === 0) {
              issues.push({
                code: 'allocation-sum-mismatch',
                severity: 'error',
                entity_key: eKey,
                path: relPath,
                pointer: `${exPtr}/allocations/allocation`,
                message: `Exchange "${eid}" declares an empty allocations list (sum is 0, expected 100).`,
              });
            } else {
              let sum = 0;
              let allFractionsValid = true;
              const seenCoProducts = new Set<string>();
              for (let aIdx = 0; aIdx < allocList.length; aIdx++) {
                const alloc = allocList[aIdx];
                const aPtr = `${exPtr}/allocations/allocation/${aIdx}`;
                if (!isObj(alloc)) {
                  allFractionsValid = false;
                  issues.push({
                    code: 'allocation-invalid-entry',
                    severity: 'error',
                    entity_key: eKey,
                    path: relPath,
                    pointer: aPtr,
                    message: `Exchange "${eid}" allocation entry [${aIdx}] must be an object.`,
                  });
                  continue;
                }
                const coRef = str(alloc['@internalReferenceToCoProduct']).trim();
                if (!coRef || !exchangeIdSet.has(coRef)) {
                  issues.push({
                    code: 'allocation-invalid-coproduct-ref',
                    severity: 'error',
                    entity_key: eKey,
                    path: relPath,
                    pointer: `${aPtr}/@internalReferenceToCoProduct`,
                    message: `Exchange "${eid}" allocation @internalReferenceToCoProduct "${coRef}" does not refer to an existing exchange @dataSetInternalID.`,
                  });
                } else {
                  const coDir = exchangeDirectionById.get(coRef) ?? '';
                  if (coDir !== 'Output') {
                    issues.push({
                      code: 'allocation-coproduct-not-output',
                      severity: 'error',
                      entity_key: eKey,
                      path: relPath,
                      pointer: `${aPtr}/@internalReferenceToCoProduct`,
                      message: `Exchange "${eid}" allocation @internalReferenceToCoProduct "${coRef}" refers to an exchange with exchangeDirection="${coDir || '(missing)'}" (expected "Output").`,
                      detail: { exchange_id: eid, coproduct_ref: coRef, exchange_direction: coDir },
                    });
                  }
                  if (seenCoProducts.has(coRef)) {
                    issues.push({
                      code: 'allocation-duplicate-coproduct-ref',
                      severity: 'error',
                      entity_key: eKey,
                      path: relPath,
                      pointer: `${aPtr}/@internalReferenceToCoProduct`,
                      message: `Exchange "${eid}" duplicates allocation @internalReferenceToCoProduct "${coRef}".`,
                    });
                  } else {
                    seenCoProducts.add(coRef);
                  }
                }

                const frac = parseFiniteNumber(alloc['@allocatedFraction']);
                if (frac === null || frac < 0) {
                  allFractionsValid = false;
                  issues.push({
                    code: 'allocation-invalid-fraction',
                    severity: 'error',
                    entity_key: eKey,
                    path: relPath,
                    pointer: `${aPtr}/@allocatedFraction`,
                    message: `Exchange "${eid}" @allocatedFraction ${JSON.stringify(alloc['@allocatedFraction'])} must be a finite non-negative number.`,
                  });
                } else {
                  sum += frac;
                }
              }

              if (allFractionsValid && Math.abs(sum - 100) > 1e-6) {
                issues.push({
                  code: 'allocation-sum-mismatch',
                  severity: 'error',
                  entity_key: eKey,
                  path: relPath,
                  pointer: `${exPtr}/allocations/allocation`,
                  message: `Exchange "${eid}" @allocatedFraction values sum to ${Number(sum.toFixed(9))} (expected 100 within 1e-6).`,
                  detail: { exchange_id: eid, sum, expected: 100, tolerance: 1e-6 },
                });
              }
            }
          }
        }
      } else if (kind === 'flow') {
        const fpEntries = asArray(at(body, 'flowProperties', 'flowProperty')).filter(isObj);
        const refFpId = str(at(body, 'flowInformation', 'quantitativeReference', 'referenceToReferenceFlowProperty')).trim();
        const fpIds = new Set(fpEntries.map((fp) => str(fp['@dataSetInternalID']).trim()).filter(Boolean));
        if (refFpId && !fpIds.has(refFpId)) {
          issues.push({
            code: 'broken-qref-internal-id',
            severity: 'error',
            entity_key: eKey,
            path: relPath,
            pointer: '/flowDataSet/flowInformation/quantitativeReference/referenceToReferenceFlowProperty',
            message: `referenceToReferenceFlowProperty "${refFpId}" does not match any flowProperty @dataSetInternalID.`,
          });
        }
        const chain = resolveFlowUnitChain(payload, shadow);
        if (chain.status === 'resolved' && chain.refProp) {
          if (chain.refProp.propDim && chain.refProp.refUnitDim && chain.refProp.propDim !== chain.refProp.refUnitDim) {
            issues.push({
              code: 'unit-dimension-mismatch',
              severity: 'error',
              entity_key: eKey,
              path: relPath,
              pointer: '/flowDataSet/flowProperties/flowProperty',
              message: `Flow reference property "${chain.refProp.propName}" (${chain.refProp.propDim}) is paired with incompatible unit "${chain.refProp.refUnit}" (${chain.refProp.refUnitDim}).`,
            });
          }
          for (const sp of chain.secondaryProps) {
            if (
              sp.resolved.status === 'resolved' &&
              sp.resolved.refUnitDim !== chain.refProp.refUnitDim &&
              (sp.meanValue === null || sp.meanValue <= 0)
            ) {
              issues.push({
                code: 'unit-dimension-mismatch',
                severity: 'error',
                entity_key: eKey,
                path: relPath,
                pointer: '/flowDataSet/flowProperties/flowProperty',
                message: `Secondary flow property "${sp.resolved.propName}" (internal ID "${sp.id}") crosses physical dimensions without a positive finite meanValue conversion basis.`,
              });
            }
          }
        } else if (chain.status !== 'unresolved_property' && chain.status !== 'unresolved_unit_group') {
          // Only report broken-unit-chain if not already covered by unresolved-reference
          if (unresolvedPointers.size === 0) {
            issues.push({
              code: 'broken-unit-chain',
              severity: 'error',
              entity_key: eKey,
              path: relPath,
              pointer: '/flowDataSet/flowProperties',
              message: `Flow has incomplete flow -> flowproperty -> unitgroup chain (${chain.status}).`,
            });
          }
        }
      } else if (kind === 'flowproperty') {
        const resolved = resolveFlowPropertyBody(payload, shadow);
        if (resolved.status === 'resolved') {
          if (resolved.propDim && resolved.refUnitDim && resolved.propDim !== resolved.refUnitDim) {
            issues.push({
              code: 'unit-dimension-mismatch',
              severity: 'error',
              entity_key: eKey,
              path: relPath,
              pointer: '/flowPropertyDataSet/flowPropertiesInformation/quantitativeReference/referenceToReferenceUnitGroup',
              message: `Flow property "${resolved.propName}" (${resolved.propDim}) is paired with incompatible reference unit "${resolved.refUnit}" (${resolved.refUnitDim}).`,
            });
          } else if (resolved.refUnit && resolved.refUnitDim === null) {
            issues.push({
              code: 'unknown-unit-dimension',
              severity: 'error',
              entity_key: eKey,
              path: relPath,
              pointer: '/flowPropertyDataSet/flowPropertiesInformation/quantitativeReference/referenceToReferenceUnitGroup',
              message: `Flow property "${resolved.propName}" resolves to unknown unit "${resolved.refUnit}".`,
            });
          }
        }
      } else if (kind === 'unitgroup') {
        const unitsList = asArray(at(body, 'units', 'unit')).filter(isObj);
        const refUnitId = str(at(body, 'unitGroupInformation', 'quantitativeReference', 'referenceToReferenceUnit')).trim();
        const unitIds = new Set(unitsList.map((u) => str(u['@dataSetInternalID']).trim()).filter(Boolean));
        if (refUnitId && !unitIds.has(refUnitId)) {
          issues.push({
            code: 'broken-qref-internal-id',
            severity: 'error',
            entity_key: eKey,
            path: relPath,
            pointer: '/unitGroupDataSet/unitGroupInformation/quantitativeReference/referenceToReferenceUnit',
            message: `referenceToReferenceUnit "${refUnitId}" does not match any unit @dataSetInternalID.`,
          });
        }
      }
    }

    // Check 5A: submission_manifest.json (skip auto-validation in single-file mode unless --manifest is explicit)
    const manifestPathArg = opts.manifest;
    const defaultManifestPath = join(root, 'submission_manifest.json');
    const resolvedManifest =
      manifestPathArg !== undefined
        ? workspacePath(root, manifestPathArg)
        : !isSingleFileTarget && existsSync(defaultManifestPath)
          ? defaultManifestPath
          : null;
    if (resolvedManifest) {
      const relManifest = toPosixRelPath(root, resolvedManifest);
      checkedFiles.push(relManifest);
      if (!existsSync(resolvedManifest) || !lstatSync(resolvedManifest).isFile()) {
        issues.push({
          code: 'manifest-not-found',
          severity: 'error',
          entity_key: null,
          path: relManifest,
          message: `Specified manifest file does not exist: ${relManifest}`,
        });
      } else {
        try {
          const manifestDoc: unknown = JSON.parse(readFileSync(resolvedManifest, 'utf8'));
          issues.push(
            ...validateManifestDocument(manifestDoc, {
              root,
              manifestPath: relManifest,
              shadow,
            }),
          );
        } catch (error) {
          issues.push({
            code: 'invalid-json',
            severity: 'error',
            entity_key: null,
            path: relManifest,
            message: `Failed to parse manifest JSON: ${error instanceof Error ? error.message : String(error)}`,
          });
        }
      }
    }

    // Check 5B: handoff.json (skip auto-validation in single-file mode unless --handoff is explicit)
    const handoffPathArg = opts.handoff;
    const defaultHandoffPath = join(root, 'handoff.json');
    const resolvedHandoff =
      handoffPathArg !== undefined
        ? workspacePath(root, handoffPathArg)
        : !isSingleFileTarget && existsSync(defaultHandoffPath)
          ? defaultHandoffPath
          : null;
    if (resolvedHandoff) {
      const relHandoff = toPosixRelPath(root, resolvedHandoff);
      checkedFiles.push(relHandoff);
      if (!existsSync(resolvedHandoff) || !lstatSync(resolvedHandoff).isFile()) {
        issues.push({
          code: 'handoff-not-found',
          severity: 'error',
          entity_key: null,
          path: relHandoff,
          message: `Specified handoff file does not exist: ${relHandoff}`,
        });
      } else {
        try {
          const handoffDoc: unknown = JSON.parse(readFileSync(resolvedHandoff, 'utf8'));
          const expectedRequestDigest = readExpectedRequestDigest(root);
          issues.push(...validateHandoffDocument(handoffDoc, relHandoff, { expectedRequestDigest }));
        } catch (error) {
          issues.push({
            code: 'invalid-json',
            severity: 'error',
            entity_key: null,
            path: relHandoff,
            message: `Failed to parse handoff JSON: ${error instanceof Error ? error.message : String(error)}`,
          });
        }
      }
    }

    // Check 5C: evidence/registry.json SHA-256 integrity
    const regPath = join(root, 'evidence', 'registry.json');
    if (existsSync(regPath)) {
      checkedFiles.push('evidence/registry.json');
      try {
        const verification = verifyEvidenceRegistry(root);
        for (const evIssue of verification.issues) {
          issues.push({
            code: evIssue.code,
            severity: 'error',
            entity_key: null,
            path: evIssue.file || 'evidence/registry.json',
            message: evIssue.message,
            detail: {
              doc_id: evIssue.doc_id,
              ...(evIssue.expected_sha256 ? { expected_sha256: evIssue.expected_sha256 } : {}),
              ...(evIssue.actual_sha256 ? { actual_sha256: evIssue.actual_sha256 } : {}),
            },
          });
        }
      } catch (error) {
        issues.push({
          code: 'invalid-evidence-registry',
          severity: 'error',
          entity_key: null,
          path: 'evidence/registry.json',
          message: `Failed to validate evidence/registry.json: ${error instanceof Error ? error.message : String(error)}`,
        });
      }
    }
  } finally {
    close();
  }

  const hasBlockingErrors = issues.some((issue) => issue.severity === 'error');
  return {
    ok: !hasBlockingErrors,
    issues,
    checked_files: checkedFiles,
  };
}

export function validateCommand(root: string, args: string[]): number {
  const { values, positionals } = parseOptions(args, ['manifest', 'handoff'], ['json']);
  if (positionals.length > 1) {
    throw new Error('validate accepts at most one target path (staging directory or dataset JSON file)');
  }
  const asJson = values.json === true;
  const result = validateWorkspace(root, {
    target: positionals[0],
    manifest: typeof values.manifest === 'string' ? values.manifest : undefined,
    handoff: typeof values.handoff === 'string' ? values.handoff : undefined,
  });

  emitOutput(result, asJson, (data) => {
    if (data.ok) {
      return `Validation PASSED (${data.checked_files.length} file(s) checked, 0 blocking errors).`;
    }
    const lines = [
      `Validation FAILED: ${data.issues.length} issue(s) across ${data.checked_files.length} file(s):`,
    ];
    for (const issue of data.issues) {
      const loc = issue.pointer ? `${issue.path}#${issue.pointer}` : issue.path;
      const entity = issue.entity_key ? ` [${issue.entity_key}]` : '';
      lines.push(`- (${issue.severity}) [${issue.code}]${entity} ${loc}: ${issue.message}`);
    }
    return lines.join('\n');
  });

  return result.ok ? 0 : 1;
}
