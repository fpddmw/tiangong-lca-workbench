import * as rules from './hygiene-rules.ts';
import { nestedReferences, KINDS } from './references.ts';
import { array, at, isObj, lower, obj, str, VERSION } from './types.ts';
import type { Finding, Obj } from './types.ts';

const compact = (text: string) => text.trim().replace(/\s+/g, ' ');
const length = (text: string) => Array.from(text).length;
const usable = (text: string) => text && text !== '-';
const initialVersion = '01.01.000';

function entries(value: unknown, pointer = ''): [string, string, string][] {
  return array(value).flatMap((entry, index) => {
    const raw = isObj(entry) ? entry['#text'] : entry;
    const text = typeof raw === 'string' ? raw.trim() : '';
    return usable(text) ? [[Array.isArray(value) ? `${pointer}/${index}` : pointer, str(at(entry, '@xml:lang')).trim(), text]] : [];
  });
}

function languages(value: unknown): Record<string, string> {
  const result: Record<string, string> = {};
  for (const [, language, text] of entries(value)) {
    const lang = lower(language);
    if (lang && !Object.hasOwn(result, lang)) result[lang] = text;
  }
  return result;
}

const allTexts = (value: unknown) => entries(value).map(row => row[2]).join(' ');
const missingBilingual = (langs: Record<string, string>) => ['en', 'zh'].filter(lang => !langs[lang]);

export function checkCandidateVersion(version: string, path: string, predecessors: Iterable<string> = []): Finding[] {
  const ver = version.trim();
  if (!VERSION.test(ver)) return [];
  if (ver.startsWith('00.')) return [{ code: 'forbidden-dataset-version', path, version: ver,
    detail: `Dataset version '${ver}' is forbidden; use canonical initial version '${initialVersion}' for new datasets or increment an existing 01.xx.xxx predecessor.` }];
  const latest = [...predecessors].map(value => value.trim()).filter(value => VERSION.test(value)).sort().at(-1);
  if (!latest && ver !== initialVersion) return [{ code: 'non-canonical-initial-version', path, version: ver, expected: initialVersion,
    detail: `Net-new candidate dataset must use canonical initial version '${initialVersion}' (got '${ver}'); if revising an existing version, declare common:referenceToPrecedingDataSetVersion.` }];
  if (latest && ver <= latest) return [{ code: 'version-not-greater-than-predecessor', path, version: ver, predecessor_version: latest,
    detail: `Revision version '${ver}' must be strictly greater than declared predecessor '${latest}'.` }];
  return [];
}

function localized(node: unknown, pointer: string, path: string, localFlows: Set<string>, issues: Finding[], external = false): void {
  if (Array.isArray(node)) {
    const seen = new Set<string>(), reported = new Set<string>();
    for (const child of node) {
      const lang = at(child, '@xml:lang');
      if (typeof lang !== 'string') continue;
      const normalized = lower(lang);
      if (seen.has(normalized) && !reported.has(normalized)) {
        reported.add(normalized);
        issues.push({ code: 'duplicate-language-entry', path, json_path: pointer, language: lang.trim() });
      }
      seen.add(normalized);
    }
    node.forEach((child, index) => localized(child, `${pointer}/${index}`, path, localFlows, issues, external));
  } else if (isObj(node)) {
    const lang = lower(node['@xml:lang']), text = node['#text'];
    if (typeof text === 'string' && usable(text.trim())) {
      const chinese = rules.CJK_IDEOGRAPH_RE.test(text);
      let code: string | undefined;
      if (lang === 'en') {
        if (chinese) code = 'en-contains-chinese';
        else if (!external && rules.CJK_FULLWIDTH_PUNCT_RE.test(text)) code = 'en-contains-fullwidth-punctuation';
      } else if (lang === 'zh') {
        if (!chinese) code = 'zh-missing-chinese';
        else if (rules.UNTRANSLATED_EN_BOILERPLATE_RE.test(text)) code = 'zh-contains-untranslated-english';
      }
      if (code) issues.push({ code, path, json_path: pointer, detail: text.slice(0, 120) });
    }
    const externalRef = /^\/processDataSet\/exchanges\/exchange.*\/referenceToFlowDataSet(?:\/\d+)?$/.test(pointer) &&
      !!node['@refObjectId'] && !!node['@version'] && !localFlows.has(`${lower(node['@refObjectId'])}@${node['@version']}`);
    for (const [key, child] of Object.entries(node)) {
      localized(child, `${pointer}/${key.replaceAll('~', '~0').replaceAll('/', '~1')}`, path, localFlows, issues, externalRef && key === 'common:shortDescription');
    }
  }
}

function propertyDimensions(text: string, source: 'reference' | 'name'): string[] {
  const dimensions: string[] = [];
  const unitMap: Record<string, string> = rules.UNIT_TOKEN_TO_DIMENSION;
  const standalone: Record<string, string> = rules.STANDALONE_SEGMENT_TO_DIMENSION;
  const ncv = rules.NCV_HINT_RE.test(text), gcv = rules.GCV_HINT_RE.test(text);
  for (const match of text.matchAll(new RegExp(rules.PAREN_UNIT_RE.source, 'g'))) {
    let dimension = unitMap[match[1].replace(/\s+/g, '').toLowerCase()];
    if (dimension === 'energy_mj' && ncv !== gcv) dimension = ncv ? 'net_calorific_value' : 'gross_calorific_value';
    if (dimension) dimensions.push(dimension);
  }
  let rest = text.replace(new RegExp(rules.NON_TARGET_COMPOUND_RE.source, 'gi'), ' ').toLowerCase();
  if (source === 'name') rest = rest.replace(/\s+/g, ' ');
  for (const [dim, expression] of source === 'reference' ? rules.SHORT_DESC_DIMENSION_PATTERNS : rules.BASIS_DIMENSION_PATTERNS) {
    if (expression.test(rest)) { dimensions.push(dim); rest = rest.replace(new RegExp(expression.source, 'g'), ' '); }
  }
  if (source === 'reference') dimensions.push(unitMap[rest.replace(/\s+/g, '')]);
  else if (!dimensions.length) for (const segment of rest.split(/[,;，；]/).map(compact)) dimensions.push(standalone[segment] || unitMap[segment.replaceAll(' ', '')]);
  return [...new Set(dimensions.filter(Boolean))];
}

function propertyIssues(body: Obj, path: string): Finding[] {
  const properties = at(body, 'flowProperties', 'flowProperty');
  const fps = array(properties).filter(isObj);
  const refId = str(at(body, 'flowInformation', 'quantitativeReference', 'referenceToReferenceFlowProperty')).trim();
  const selected = fps.find(fp => refId && str(fp['@dataSetInternalID']).trim() === refId) ?? fps[0];
  const issues: Finding[] = [];
  const known: Record<string, { label: string; unit: string }> = rules.KNOWN_ILCD_FLOW_PROPERTIES;
  const expectations: Record<string, readonly [string, string, readonly string[]]> = rules.FLOW_PROPERTY_EXPECTATIONS;
  function check(id: string, text: unknown, pointer: string, source: 'reference' | 'name') {
    const actual = known[id];
    if (!actual) return;
    for (const [json_path, language, declared_text] of entries(text, pointer)) {
      for (const declared_dimension of propertyDimensions(declared_text, source)) {
        const [label, declared_unit, expected_uuids] = expectations[declared_dimension];
        if (expected_uuids.includes(id)) continue;
        const source_field = source === 'reference' ? 'referenceToFlowPropertyDataSet.common:shortDescription' : 'name.flowProperties';
        issues.push({ code: 'flow-property-semantic-mismatch', path, json_path, source_field, language, declared_text, declared_dimension,
          declared_unit, expected_uuids, actual_uuid: id, actual_property: actual.label, actual_unit: actual.unit,
          detail: `Flow property semantic mismatch at ${source_field}: ${declared_text} (${label}) differs from ${actual.label}.` });
      }
    }
  }
  for (const [index, fp] of fps.entries()) {
    const ref = obj(fp.referenceToFlowPropertyDataSet);
    check(lower(ref['@refObjectId']), ref['common:shortDescription'], `/flowDataSet/flowProperties/flowProperty${Array.isArray(properties) ? '/' + index : ''}/referenceToFlowPropertyDataSet/common:shortDescription`, 'reference');
  }
  check(lower(at(selected, 'referenceToFlowPropertyDataSet', '@refObjectId')),
    at(body, 'flowInformation', 'dataSetInformation', 'name', 'flowProperties'), '/flowDataSet/flowInformation/dataSetInformation/name/flowProperties', 'name');
  return issues;
}

function nameSegments(name: Obj, root: string, path: string): Finding[] {
  const fields = ['baseName', 'treatmentStandardsRoutes', 'mixAndLocationTypes', root === 'flowDataSet' ? 'flowProperties' : 'functionalUnitFlowProperties'];
  const bySegment = Object.fromEntries(fields.map(field => [field, languages(name[field])]));
  const langs = [...new Set(Object.values(bySegment).flatMap(Object.keys))].sort();
  const issues: Finding[] = [];
  for (const [field, texts] of Object.entries(bySegment)) {
    if (!Object.keys(texts).length && field !== 'baseName') continue;
    for (const lang of langs) if (!texts[lang]) issues.push({ code: 'name-segment-language-mismatch', path, field, missing_language: lang });
  }
  const routes = bySegment.treatmentStandardsRoutes, mixes = bySegment.mixAndLocationTypes;
  for (const lang of Object.keys(routes).sort()) {
    if (mixes[lang] && compact(routes[lang]).toLowerCase() === compact(mixes[lang]).toLowerCase()) {
      issues.push({ code: 'duplicate-name-segment', path, language: lang });
    }
  }
  return issues;
}

function narrative(root: string, body: Obj, info: Obj, path: string): Finding[] {
  const issues: Finding[] = [];
  const information = KINDS[root][1];
  const meta = obj(info.dataSetInformation), tech = obj(info.technology), qref = obj(info.quantitativeReference);
  const dstr = obj(at(body, 'modellingAndValidation', 'dataSourcesTreatmentAndRepresentativeness'));
  const cg = obj(at(body, 'administrativeInformation', 'common:commissionerAndGoal'));
  const techPointer = `/${root}/${information}/technology/technologyDescriptionAndIncludedProcesses`;
  const fuPointer = `/${root}/${information}/quantitativeReference/functionalUnitOrOther`;
  const scan: [string, unknown][] = [
    [`/${root}/${information}/dataSetInformation/common:generalComment`, meta['common:generalComment']],
    [techPointer, tech.technologyDescriptionAndIncludedProcesses],
    [`/${root}/${information}/technology/technologicalApplicability`, tech.technologicalApplicability],
    [fuPointer, qref.functionalUnitOrOther],
    ...['dataCutOffAndCompletenessPrinciples', 'dataTreatmentAndExtrapolationsPrinciples', 'dataSelectionAndCombinationPrinciples', 'useAdviceForDataSet']
      .map(field => [`/${root}/modellingAndValidation/dataSourcesTreatmentAndRepresentativeness/${field}`, dstr[field]] as [string, unknown]),
    [`/${root}/administrativeInformation/common:commissionerAndGoal/common:intendedApplications`, cg['common:intendedApplications']],
  ];
  const exchangeRows = at(body, 'exchanges', 'exchange');
  if (root === 'processDataSet') for (const [i, exchange] of array(exchangeRows).entries()) {
    const pointer = `/processDataSet/exchanges/exchange${Array.isArray(exchangeRows) ? '/' + i : ''}/generalComment`;
    const comment = at(exchange, 'generalComment');
    scan.push([pointer, comment]);
    for (const [index, item] of array(comment).entries()) {
      const text = at(item, '#text');
      if (typeof text === 'string' && length(text) > 500) issues.push({ code: 'exchange-general-comment-too-long', path,
        json_path: `/processDataSet/exchanges/exchange/${i}/generalComment${Array.isArray(comment) ? '/' + index : ''}`,
        language: str(at(item, '@xml:lang')).trim(), length: length(text), maximum: 500 });
    }
  }
  for (const [pointer, value] of scan) for (const [json_path, language, text] of entries(value, pointer)) {
    if (rules.PROCESS_PIPELINE_ARTIFACT_RE.test(text)) issues.push({ code: 'internal-pipeline-artifact-leak', path, json_path, language });
  }
  for (const [json_path, language, text] of entries(qref.functionalUnitOrOther, fuPointer)) {
    if ((lower(language) === 'en' && rules.FUNCTIONAL_UNIT_DUP_OF_EN_RE.test(text)) ||
        (lower(language) === 'zh' && rules.FUNCTIONAL_UNIT_GENERIC_ZH_RE.test(text))) {
      issues.push({ code: 'functional-unit-template-defect', path, json_path, language });
    }
  }
  const fu = languages(qref.functionalUnitOrOther), baseName = languages(at(meta, 'name', 'baseName'));
  const missing = missingBilingual(fu);
  if (Object.keys(fu).length && baseName.en && baseName.zh && missing.length) {
    issues.push({ code: 'functional-unit-language-mismatch', path, json_path: fuPointer, missing_languages: missing });
  }
  if (root === 'processDataSet') {
    const gc = languages(meta['common:generalComment']), technology = languages(tech.technologyDescriptionAndIncludedProcesses);
    const applications = languages(cg['common:intendedApplications']);
    for (const lang of ['en', 'zh']) {
      const prose = compact(gc[lang] || ''), included = compact(technology[lang] || '');
      const offset = included.indexOf(prose.slice(0, lang === 'en' ? 60 : 30));
      const prefix = included.slice(0, offset);
      if (prose.length >= (lang === 'en' ? 40 : 20) && offset > 0 && (lang === 'en' ? /;/ : /[;；]/).test(prefix) &&
          prefix.replace(/^[ ;；]+|[ ;；]+$/g, '').length >= (lang === 'en' ? 25 : 12)) {
        issues.push({ code: 'technology-chain-prefix-leak', path, json_path: techPointer, language: lang });
      }
      if (at(body, 'modellingAndValidation', 'LCIMethodAndAllocation', 'typeOfDataSet') === 'Unit process, single operation' &&
          rules.UNIT_PROCESS_EXCLUDING_DOWNSTREAM_RE.test(`${gc[lang] || ''}\n${applications[lang] || ''}`) &&
          rules.DOWNSTREAM_CHAIN_INCLUSION_RE.test(included.split(/[;；]/, 1)[0])) {
        issues.push({ code: 'unit-process-scope-contradiction', path, json_path: techPointer, language: lang });
      }
    }
  }
  return issues;
}

export function checkNativeDatasetHygiene(raw: Obj, path: string, localFlows = new Set<string>()): Finding[] {
  const root = ['processDataSet', 'flowDataSet', 'lifeCycleModelDataSet', 'sourceDataSet', 'contactDataSet'].find(key => isObj(raw[key]));
  if (!root) return [];
  const body = obj(raw[root]), info = obj(body[KINDS[root][1]]), meta = obj(info.dataSetInformation);
  const admin = obj(body.administrativeInformation), entry = obj(admin.dataEntryBy), pub = obj(admin.publicationAndOwnership);
  const version = str(pub['common:dataSetVersion']);
  const predecessors = array(pub['common:referenceToPrecedingDataSetVersion']).filter(isObj).map(ref => str(ref['@version']).trim());
  const issues = checkCandidateVersion(version, path, predecessors);
  const finding = (code: string, section: string, extra: Obj = {}) => issues.push({ code, path, json_path: `/${root}/${section}`, ...extra });
  if (str(entry['common:timeStamp']).trim().startsWith('1900-')) finding('sentinel-timestamp', 'administrativeInformation/dataEntryBy/common:timeStamp');
  const uri = str(pub['common:permanentDataSetURI']);
  if (uri.trim()) {
    const locator = new URL(uri, 'https://workspace.invalid');
    const uriVersion = locator.searchParams.get('version')?.trim();
    const uriId = lower(locator.searchParams.get('uuid'));
    const uriPointer = 'administrativeInformation/publicationAndOwnership/common:permanentDataSetURI';
    if (version && uriVersion && uriVersion !== version.trim()) finding('permanent-uri-version-mismatch', uriPointer);
    if (root === 'flowDataSet' && lower(meta['common:UUID']) && uriId && uriId !== lower(meta['common:UUID'])) finding('permanent-uri-uuid-mismatch', uriPointer);
  }
  if (root === 'flowDataSet') {
    const prefix = 'flowInformation/dataSetInformation';
    for (const field of ['common:name', 'common:shortName']) if (Object.hasOwn(meta, field)) finding('flow-extraneous-name-field', `${prefix}/${field}`, { field });
    const name = obj(meta.name);
    for (const field of ['baseName', 'treatmentStandardsRoutes', 'mixAndLocationTypes', 'flowProperties']) {
      if (Array.isArray(name[field]) && name[field].length === 0) finding('empty-multilang-array', `${prefix}/name/${field}`, { field });
    }
    for (const [pointer, language, text] of entries(name.baseName, `${prefix}/name/baseName`)) {
      if (/[;；]/.test(text)) finding('flow-basename-contains-semicolon', pointer, { language });
    }
    for (const [pointer, language, text] of entries(meta['common:generalComment'], `${prefix}/common:generalComment`)) {
      if (rules.INTERNAL_TRACKING_LEAK_RE.test(text)) finding('internal-tracking-tag-leak', pointer, { language });
    }
    function scan(node: unknown, pointer: string) {
      if (Array.isArray(node)) node.forEach((child, i) => scan(child, `${pointer}/${i}`));
      else for (const [key, child] of Object.entries(obj(node))) {
        const next = `${pointer}/${key}`;
        if (key === 'tidasimport:conversionGap' || (typeof child === 'string' && rules.INTERNAL_TRACKING_LEAK_RE.test(child))) finding('internal-tracking-tag-leak', next);
        else scan(child, next);
      }
    }
    scan(meta['common:other'], `${prefix}/common:other`);
    scan(at(meta, 'classificationInformation', 'common:classification', 'common:other'), `${prefix}/classificationInformation/common:classification/common:other`);
  }
  if (['processDataSet', 'flowDataSet', 'lifeCycleModelDataSet'].includes(root)) issues.push(...nameSegments(obj(meta.name), root, path));
  localized(body, `/${root}`, path, localFlows, issues);
  if (root === 'flowDataSet') issues.push(...propertyIssues(body, path));
  if (root === 'processDataSet' || root === 'lifeCycleModelDataSet') issues.push(...narrative(root, body, info, path));
  return issues;
}

export function checkFlowMethodologyAndBilingual(raw: Obj, path: string, mode = 'authoring') {
  if (!['authoring', 'in_place_update'].includes(mode)) throw new Error(`Unsupported mode: ${mode}`);
  const issues: Finding[] = [], warnings: Finding[] = [];
  const body = raw.flowDataSet;
  if (!isObj(body)) return { issues: [{ code: 'missing-flow-root', path, detail: 'Expected top-level flowDataSet object.' }], warnings };
  for (const issue of checkNativeDatasetHygiene(raw, path)) {
    (mode === 'in_place_update' && ['forbidden-dataset-version', 'non-canonical-initial-version'].includes(issue.code) ? warnings : issues).push(issue);
  }
  const add = (code: string, pointer: string, extra: Obj = {}) => issues.push({ code, path, json_path: `/flowDataSet/${pointer}`, ...extra });
  const flowType = str(at(body, 'modellingAndValidation', 'LCIMethod', 'typeOfDataSet')).trim();
  if (!['Elementary flow', 'Product flow', 'Waste flow'].includes(flowType)) add('invalid-flow-type', 'modellingAndValidation/LCIMethod/typeOfDataSet');
  if (!array(at(body, 'modellingAndValidation', 'complianceDeclarations', 'compliance')).some(isObj)) add('flow-compliance-missing', 'modellingAndValidation/complianceDeclarations/compliance');
  const info = obj(body.flowInformation), meta = obj(info.dataSetInformation), name = obj(meta.name);
  const prefix = 'flowInformation/dataSetInformation';
  for (const field of flowType === 'Elementary flow' ? ['baseName'] : ['baseName', 'treatmentStandardsRoutes', 'mixAndLocationTypes']) {
    const langs = languages(name[field]);
    if (!Object.keys(langs).length) add('flow-required-field-missing', `${prefix}/name/${field}`, { field });
    else if (missingBilingual(langs).length) add('flow-bilingual-missing', `${prefix}/name/${field}`, { field, missing_languages: missingBilingual(langs) });
  }
  const fpLangs = languages(name.flowProperties);
  if (Object.keys(fpLangs).length) {
    if (missingBilingual(fpLangs).length) add('flow-bilingual-missing', `${prefix}/name/flowProperties`, { field: 'flowProperties', missing_languages: missingBilingual(fpLangs) });
    for (const [language, text] of Object.entries(fpLangs)) {
      const value = compact(text);
      if ((language !== 'zh' && rules.REDUNDANT_NAME_FLOW_PROPERTIES_EN_RE.test(value)) || (language !== 'en' && rules.REDUNDANT_NAME_FLOW_PROPERTIES_ZH_RE.test(value))) {
        add('redundant-name-flow-properties', `${prefix}/name/flowProperties`, { language });
      }
    }
  }
  const comments = languages(meta['common:generalComment']);
  if (!Object.keys(comments).length) add('flow-general-comment-missing', `${prefix}/common:generalComment`);
  else if (missingBilingual(comments).length) add('flow-bilingual-missing', `${prefix}/common:generalComment`, { field: 'common:generalComment', missing_languages: missingBilingual(comments) });
  for (const [language, text] of Object.entries(comments)) if (length(text) > 5000) add('flow-general-comment-too-long', `${prefix}/common:generalComment`, { language, length: length(text), maximum: 5000 });
  const synonyms = languages(meta['common:synonyms']);
  if (!Object.keys(synonyms).length) warnings.push({ code: 'flow-synonyms-recommended', path, json_path: `/flowDataSet/${prefix}/common:synonyms`,
    detail: 'Flow common:synonyms is recommended (en and zh) to improve discoverability.' });
  else if (missingBilingual(synonyms).length) add('flow-synonyms-bilingual-incomplete', `${prefix}/common:synonyms`, { missing_languages: missingBilingual(synonyms) });
  const location = at(info, 'geography', 'locationOfSupply');
  if (location != null && !(array(location).length > 0 && array(location).every(item => typeof item === 'string' && item.trim()))) {
    add('invalid-location-of-supply', 'flowInformation/geography/locationOfSupply');
  }
  const ci = meta.classificationInformation;
  if (!isObj(ci)) add('flow-classification-missing', `${prefix}/classificationInformation`);
  else {
    const elementary = flowType === 'Elementary flow';
    const field = elementary ? 'common:elementaryFlowCategorization' : 'common:classification';
    const kind = elementary ? 'common:category' : 'common:class';
    const classification = array(ci[field])[0];
    const base = `${prefix}/classificationInformation/${field}`;
    if (!isObj(classification)) add('flow-classification-missing', base);
    else {
      if (!elementary && str(classification['@name']).trim() !== 'CPC') add('flow-classification-missing-name', `${base}/@name`);
      const rows = array(classification[kind]);
      if (!rows.length) add('flow-classification-missing', elementary ? base : `${base}/${kind}`);
      for (const [i, row] of rows.entries()) {
        if (!isObj(row) || str(row['@level']).trim() !== String(i) || !str(row[elementary ? '@catId' : '@classId']).trim() || !str(row['#text']).trim()) add('flow-classification-invalid', `${base}/${kind}/${i}`);
      }
    }
  }
  const refId = str(at(info, 'quantitativeReference', 'referenceToReferenceFlowProperty')).trim();
  const fps = array(at(body, 'flowProperties', 'flowProperty')).filter(isObj);
  if (!fps.length || !refId) add('flow-reference-property-missing', 'flowProperties/flowProperty');
  else {
    let match: number | undefined;
    for (const [i, fp] of fps.entries()) {
      const amount = Number(fp.meanValue);
      if (!Number.isFinite(amount) || amount <= 0) add('flow-property-mean-value-invalid', `flowProperties/flowProperty/${i}/meanValue`);
      if (str(fp['@dataSetInternalID']).trim() === refId) match = i;
    }
    if (match === undefined) add('flow-reference-property-missing', 'flowInformation/quantitativeReference/referenceToReferenceFlowProperty');
    else if (Math.abs(Number(fps[match].meanValue) - 1.0) > 1e-12) add('flow-reference-property-not-one', `flowProperties/flowProperty/${match}/meanValue`);
  }
  const entry = obj(at(body, 'administrativeInformation', 'dataEntryBy'));
  if (!rules.ISO_DATETIME_OFFSET_RE.test(str(entry['common:timeStamp']).trim())) add('flow-timestamp-invalid', 'administrativeInformation/dataEntryBy/common:timeStamp');
  if (!isObj(entry['common:referenceToPersonOrEntityEnteringTheData'])) add('flow-data-entry-person-missing', 'administrativeInformation/dataEntryBy/common:referenceToPersonOrEntityEnteringTheData');
  const pub = obj(at(body, 'administrativeInformation', 'publicationAndOwnership'));
  if (!isObj(pub['common:referenceToOwnershipOfDataSet'])) add('flow-ownership-missing', 'administrativeInformation/publicationAndOwnership/common:referenceToOwnershipOfDataSet');
  if (!str(pub['common:permanentDataSetURI']).trim()) add('flow-permanent-uri-missing', 'administrativeInformation/publicationAndOwnership/common:permanentDataSetURI');
  for (const [pointer, ref] of nestedReferences(body)) {
    const missing = missingBilingual(languages(ref['common:shortDescription']));
    if (Object.hasOwn(ref, '@type') && missing.length) add('short-description-bilingual-incomplete', `${pointer.slice(1)}/common:shortDescription`, { missing_languages: missing });
  }
  return { issues, warnings };
}

export function checkProcessBalanceWarnings(raw: Obj, path: string): Finding[] {
  const body = raw.processDataSet;
  if (!isObj(body)) return [];
  const info = obj(body.processInformation), meta = obj(info.dataSetInformation);
  const base = allTexts(at(meta, 'name', 'baseName'));
  if (rules.CARBON_FUEL_OR_REDUCTANT_BASENAME_RE.test(base)) return [];
  const qref = new Set(array(at(info, 'quantitativeReference', 'referenceToReferenceFlow')).map(value => str(value).trim()).filter(Boolean));
  const fuels = new Map<string, string>();
  for (const exchange of array(at(body, 'exchanges', 'exchange')).filter(isObj)) {
    const amount = Number(exchange.meanAmount);
    if (!Number.isFinite(amount) || amount <= 0) continue;
    const direction = lower(exchange.exchangeDirection), descriptions = at(exchange, 'referenceToFlowDataSet', 'common:shortDescription');
    if (direction === 'output' && rules.CO2_OUTPUT_FLOW_RE.test(allTexts(descriptions))) return [];
    if (direction !== 'input' || qref.has(str(exchange['@dataSetInternalID']).trim())) continue;
    for (const [, , text] of entries(descriptions)) {
      const segment = text.split(/[;；]/, 1)[0].trim();
      if (rules.CARBON_FUEL_OR_REDUCTANT_BASENAME_RE.test(segment) && !fuels.has(lower(segment))) fuels.set(lower(segment), segment);
    }
  }
  const prose = [base, allTexts(meta['common:generalComment']), allTexts(at(info, 'technology', 'technologyDescriptionAndIncludedProcesses'))].join(' ');
  if (!fuels.size || rules.NON_COMBUSTION_CARBON_EXEMPT_RE.test(prose)) return [];
  const fuel_inputs = [...fuels.values()];
  return [{ code: 'carbon-reductant-without-direct-co2', path, json_path: '/processDataSet/exchanges/exchange', fuel_inputs,
    detail: `Process consumes fossil fuel or carbon reductant input(s) (${fuel_inputs.slice(0, 3).join(', ')}) with no positive direct CO2 output exchange; verify whether direct combustion/reduction CO2 emissions are missing or document non-combustion feedstock retention explicitly.` }];
}
