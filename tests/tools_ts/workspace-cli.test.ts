import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import {
  existsSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  rmSync,
  symlinkSync,
  writeFileSync,
} from 'node:fs';
import { createServer } from 'node:http';
import type { AddressInfo } from 'node:net';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { test } from 'node:test';
import type { TestContext } from 'node:test';
import { commitStaged } from '../../tools/workspace/src/commit.ts';
import { resolveTidasSchemaDir, TidasSchemaValidator } from '../../tools/workspace/src/schema_validator.ts';
import { canonicalJsonBytes, sha256Bytes } from '../../tools/workspace/src/types.ts';

const REPO = resolve(import.meta.dirname, '../..');
const CLI_PATH = join(REPO, 'tools/workspace/src/cli.ts');
const VENV_PYTHON = join(REPO, '.venv/bin/python');

const VER = '01.01.000';
const VER_NEXT = '01.01.001';

const UG_MASS_ID = '93a60a57-a4c8-11da-a746-0800200c9a66';
const UG_VOL_ID = '93a60a57-a3c8-12da-a746-0800200c9a66';
const FP_MASS_ID = '93a60a56-a3c8-11da-a746-0800200c9a66';
const FP_VOL_ID = '93a60a56-a3c8-22da-a746-0800200c9a66';
const FLOW_PRODUCT_ID = '00000000-0000-4000-8000-000000001001';
const FLOW_COPROD_ID = '00000000-0000-4000-8000-000000001002';
const FLOW_EMISSION_ID = '00000000-0000-4000-8000-000000001003';
const FLOW_FEED_ID = '00000000-0000-4000-8000-000000001004';
const SOURCE_ID = '00000000-0000-4000-8000-000000002001';
const CONTACT_ID = '00000000-0000-4000-8000-000000003001';
const PROCESS_BASE_ID = '00000000-0000-4000-8000-000000004001';
const PROCESS_NEW_ID = '00000000-0000-4000-8000-000000004002';
const MODEL_ID = '00000000-0000-4000-8000-000000005001';
const METHOD_ID = '00000000-0000-4000-8000-000000006001';

const lang = (en: string, zh?: string) =>
  zh
    ? [
        { '@xml:lang': 'en', '#text': en },
        { '@xml:lang': 'zh', '#text': zh },
      ]
    : [{ '@xml:lang': 'en', '#text': en }];

const gRef = (type: string, id: string, version = VER, desc = 'Reference') => ({
  '@type': type,
  '@refObjectId': id,
  '@version': version,
  '@uri': `../datasets/${id}_${version}.xml`,
  'common:shortDescription': lang(desc),
});

function makeUnitGroup(id: string, nameEn: string, units: { id: string; name: string; meanValue: string }[], ver = VER) {
  return {
    unitGroupDataSet: {
      '@xmlns': 'http://lca.jrc.it/ILCD/UnitGroup',
      '@xmlns:common': 'http://lca.jrc.it/ILCD/Common',
      '@xmlns:xsi': 'http://www.w3.org/2001/XMLSchema-instance',
      '@version': '1.1',
      '@xsi:schemaLocation': 'http://lca.jrc.it/ILCD/UnitGroup ../../schemas/ILCD_UnitGroupDataSet.xsd',
      unitGroupInformation: {
        dataSetInformation: {
          'common:UUID': id,
          'common:name': lang(nameEn),
          classificationInformation: {
            'common:classification': {
              'common:class': { '@level': '0', '@classId': '1', '#text': 'Technical unit groups' },
            },
          },
        },
        quantitativeReference: { referenceToReferenceUnit: units[0].id },
      },
      modellingAndValidation: {
        complianceDeclarations: {
          compliance: {
            'common:referenceToComplianceSystem': gRef('source data set', SOURCE_ID, VER, 'ILCD'),
            'common:approvalOfOverallCompliance': 'Fully compliant',
          },
        },
      },
      administrativeInformation: {
        dataEntryBy: {
          'common:timeStamp': '2026-11-30T00:00:00Z',
          'common:referenceToDataSetFormat': gRef('source data set', SOURCE_ID, VER, 'ILCD format'),
        },
        publicationAndOwnership: {
          'common:dataSetVersion': ver,
          'common:referenceToOwnershipOfDataSet': gRef('contact data set', CONTACT_ID, VER, 'Owner'),
        },
      },
      units: {
        unit: units.map((u) => ({
          '@dataSetInternalID': u.id,
          name: u.name,
          meanValue: u.meanValue,
        })),
      },
    },
  };
}

function makeFlowProperty(id: string, nameEn: string, ugId: string, ver = VER) {
  return {
    flowPropertyDataSet: {
      '@xmlns': 'http://lca.jrc.it/ILCD/FlowProperty',
      '@xmlns:common': 'http://lca.jrc.it/ILCD/Common',
      '@xmlns:xsi': 'http://www.w3.org/2001/XMLSchema-instance',
      '@version': '1.1',
      '@xsi:schemaLocation': 'http://lca.jrc.it/ILCD/FlowProperty ../../schemas/ILCD_FlowPropertyDataSet.xsd',
      flowPropertiesInformation: {
        dataSetInformation: {
          'common:UUID': id,
          'common:name': lang(nameEn),
          classificationInformation: {
            'common:classification': {
              'common:class': { '@level': '0', '@classId': '1', '#text': 'Technical flow properties' },
            },
          },
        },
        quantitativeReference: {
          referenceToReferenceUnitGroup: gRef('unit group data set', ugId, VER, 'Unit group'),
        },
      },
      modellingAndValidation: {
        dataSourcesTreatmentAndRepresentativeness: {
          referenceToDataSource: gRef('source data set', SOURCE_ID, VER, 'Source'),
        },
        complianceDeclarations: {
          compliance: {
            'common:referenceToComplianceSystem': gRef('source data set', SOURCE_ID, VER, 'ILCD'),
            'common:approvalOfOverallCompliance': 'Fully compliant',
          },
        },
      },
      administrativeInformation: {
        dataEntryBy: {
          'common:timeStamp': '2026-11-30T00:00:00Z',
          'common:referenceToDataSetFormat': gRef('source data set', SOURCE_ID, VER, 'ILCD format'),
        },
        publicationAndOwnership: {
          'common:dataSetVersion': ver,
          'common:referenceToOwnershipOfDataSet': gRef('contact data set', CONTACT_ID, VER, 'Owner'),
        },
      },
    },
  };
}

function makeSource(id: string, shortNameEn: string, ver = VER) {
  return {
    sourceDataSet: {
      '@xmlns': 'http://lca.jrc.it/ILCD/Source',
      '@xmlns:common': 'http://lca.jrc.it/ILCD/Common',
      '@xmlns:xsi': 'http://www.w3.org/2001/XMLSchema-instance',
      '@version': '1.1',
      '@xsi:schemaLocation': 'http://lca.jrc.it/ILCD/Source ../../schemas/ILCD_SourceDataSet.xsd',
      sourceInformation: {
        dataSetInformation: {
          'common:UUID': id,
          'common:shortName': lang(shortNameEn),
          classificationInformation: {
            'common:classification': {
              'common:class': { '@level': '0', '@classId': '1', '#text': 'Data set formats' },
            },
          },
          sourceCitation: `${shortNameEn} technical report, 2026.`,
          publicationType: 'Article in periodical',
        },
      },
      administrativeInformation: {
        dataEntryBy: {
          'common:timeStamp': '2026-11-30T00:00:00Z',
          'common:referenceToDataSetFormat': gRef('source data set', SOURCE_ID, VER, 'ILCD format'),
        },
        publicationAndOwnership: {
          'common:dataSetVersion': ver,
          'common:referenceToOwnershipOfDataSet': gRef('contact data set', CONTACT_ID, VER, 'Owner'),
        },
      },
    },
  };
}

function makeContact(id: string, shortNameEn: string, ver = VER) {
  return {
    contactDataSet: {
      '@xmlns': 'http://lca.jrc.it/ILCD/Contact',
      '@xmlns:common': 'http://lca.jrc.it/ILCD/Common',
      '@xmlns:xsi': 'http://www.w3.org/2001/XMLSchema-instance',
      '@version': '1.1',
      '@xsi:schemaLocation': 'http://lca.jrc.it/ILCD/Contact ../../schemas/ILCD_ContactDataSet.xsd',
      contactInformation: {
        dataSetInformation: {
          'common:UUID': id,
          'common:shortName': lang(shortNameEn),
          'common:name': lang(`${shortNameEn} Organization`),
          classificationInformation: {
            'common:classification': {
              'common:class': { '@level': '0', '@classId': '1', '#text': 'Group of organisations, project' },
            },
          },
          email: 'contact@example.org',
        },
      },
      administrativeInformation: {
        dataEntryBy: {
          'common:timeStamp': '2026-11-30T00:00:00Z',
          'common:referenceToDataSetFormat': gRef('source data set', SOURCE_ID, VER, 'ILCD format'),
        },
        publicationAndOwnership: {
          'common:dataSetVersion': ver,
          'common:referenceToOwnershipOfDataSet': gRef('contact data set', CONTACT_ID, VER, 'Owner'),
        },
      },
    },
  };
}

function makeProductFlow(
  id: string,
  baseNameEn: string,
  baseNameZh: string,
  fpId = FP_MASS_ID,
  extraProps: { id: string; fpId: string; meanValue: string }[] = [],
  ver = VER,
) {
  const props = [
    {
      '@dataSetInternalID': '0',
      referenceToFlowPropertyDataSet: gRef('flow property data set', fpId, VER, 'Flow property'),
      meanValue: '1',
    },
    ...extraProps.map((p) => ({
      '@dataSetInternalID': p.id,
      referenceToFlowPropertyDataSet: gRef('flow property data set', p.fpId, VER, 'Secondary property'),
      meanValue: p.meanValue,
    })),
  ];
  return {
    flowDataSet: {
      '@xmlns': 'http://lca.jrc.it/ILCD/Flow',
      '@xmlns:common': 'http://lca.jrc.it/ILCD/Common',
      '@xmlns:ecn': 'http://eplca.jrc.ec.europa.eu/ILCD/Extensions/2018/ECNumber',
      '@xmlns:xsi': 'http://www.w3.org/2001/XMLSchema-instance',
      '@version': '1.1',
      '@locations': '../ILCDLocations.xml',
      '@xsi:schemaLocation': 'http://lca.jrc.it/ILCD/Flow ../../schemas/ILCD_FlowDataSet.xsd',
      flowInformation: {
        dataSetInformation: {
          'common:UUID': id,
          name: {
            baseName: lang(baseNameEn, baseNameZh),
            treatmentStandardsRoutes: lang('Industrial grade', '工业级'),
            mixAndLocationTypes: lang('Production mix, at plant', '生产混合，厂址'),
          },
          classificationInformation: {
            'common:classification': {
              'common:class': [{ '@level': '0', '@classId': '3', '#text': 'Other transportable goods, except metal products, machinery and equipment' }],
            },
          },
        },
        quantitativeReference: { referenceToReferenceFlowProperty: '0' },
      },
      modellingAndValidation: {
        LCIMethod: { typeOfDataSet: 'Product flow' },
        complianceDeclarations: {
          compliance: {
            'common:referenceToComplianceSystem': gRef('source data set', SOURCE_ID, VER, 'ILCD'),
            'common:approvalOfOverallCompliance': 'Fully compliant',
          },
        },
      },
      administrativeInformation: {
        dataEntryBy: {
          'common:timeStamp': '2026-11-30T00:00:00Z',
          'common:referenceToDataSetFormat': gRef('source data set', SOURCE_ID, VER, 'ILCD format'),
        },
        publicationAndOwnership: {
          'common:dataSetVersion': ver,
          'common:referenceToOwnershipOfDataSet': gRef('contact data set', CONTACT_ID, VER, 'Owner'),
        },
      },
      flowProperties: {
        flowProperty: props.length === 1 ? props[0] : props,
      },
    },
  };
}

function makeElementaryFlow(id: string, baseNameEn: string, ver = VER) {
  return {
    flowDataSet: {
      '@xmlns': 'http://lca.jrc.it/ILCD/Flow',
      '@xmlns:common': 'http://lca.jrc.it/ILCD/Common',
      '@xmlns:ecn': 'http://eplca.jrc.ec.europa.eu/ILCD/Extensions/2018/ECNumber',
      '@xmlns:xsi': 'http://www.w3.org/2001/XMLSchema-instance',
      '@version': '1.1',
      '@locations': '../ILCDLocations.xml',
      '@xsi:schemaLocation': 'http://lca.jrc.it/ILCD/Flow ../../schemas/ILCD_FlowDataSet.xsd',
      flowInformation: {
        dataSetInformation: {
          'common:UUID': id,
          name: { baseName: lang(baseNameEn) },
          classificationInformation: {
            'common:elementaryFlowCategorization': {
              'common:category': [
                { '@level': '0', '@catId': '1', '#text': 'Emissions' },
              ],
            },
          },
          CASNumber: '000124-38-9',
        },
        quantitativeReference: { referenceToReferenceFlowProperty: '0' },
      },
      modellingAndValidation: {
        LCIMethod: { typeOfDataSet: 'Elementary flow' },
        complianceDeclarations: {
          compliance: {
            'common:referenceToComplianceSystem': gRef('source data set', SOURCE_ID, VER, 'ILCD'),
            'common:approvalOfOverallCompliance': 'Fully compliant',
          },
        },
      },
      administrativeInformation: {
        dataEntryBy: {
          'common:timeStamp': '2026-11-30T00:00:00Z',
          'common:referenceToDataSetFormat': gRef('source data set', SOURCE_ID, VER, 'ILCD format'),
        },
        publicationAndOwnership: {
          'common:dataSetVersion': ver,
          'common:referenceToOwnershipOfDataSet': gRef('contact data set', CONTACT_ID, VER, 'Owner'),
        },
      },
      flowProperties: {
        flowProperty: {
          '@dataSetInternalID': '0',
          referenceToFlowPropertyDataSet: gRef('flow property data set', FP_MASS_ID, VER, 'Mass'),
          meanValue: '1',
        },
      },
    },
  };
}

function makeValidProcess(opts: {
  uuid?: string;
  version?: string;
  baseNameEn?: string;
  baseNameZh?: string;
  location?: string;
  qrefFlowId?: string;
  exchanges?: Record<string, unknown>[];
} = {}) {
  const uuid = opts.uuid ?? PROCESS_NEW_ID;
  const ver = opts.version ?? VER;
  const exchanges = opts.exchanges ?? [
    {
      '@dataSetInternalID': '0',
      referenceToFlowDataSet: gRef('flow data set', FLOW_PRODUCT_ID, VER, 'Primary product'),
      exchangeDirection: 'Output',
      meanAmount: '1.0',
      resultingAmount: '1.0',
      dataDerivationTypeStatus: 'Measured',
      unit: 'kg',
    },
    {
      '@dataSetInternalID': '1',
      referenceToFlowDataSet: gRef('flow data set', FLOW_FEED_ID, VER, 'Feedstock'),
      exchangeDirection: 'Input',
      meanAmount: '1.2',
      resultingAmount: '1.2',
      dataDerivationTypeStatus: 'Measured',
      unit: 'kg',
    },
    {
      '@dataSetInternalID': '2',
      referenceToFlowDataSet: gRef('flow data set', FLOW_EMISSION_ID, VER, 'Carbon dioxide'),
      exchangeDirection: 'Output',
      meanAmount: '0.2',
      resultingAmount: '0.2',
      dataDerivationTypeStatus: 'Calculated',
      unit: 'kg',
    },
  ];

  return {
    processDataSet: {
      '@xmlns': 'http://lca.jrc.it/ILCD/Process',
      '@xmlns:common': 'http://lca.jrc.it/ILCD/Common',
      '@xmlns:xsi': 'http://www.w3.org/2001/XMLSchema-instance',
      '@version': '1.1',
      '@locations': '../ILCDLocations.xml',
      '@xsi:schemaLocation': 'http://lca.jrc.it/ILCD/Process ../../schemas/ILCD_ProcessDataSet.xsd',
      processInformation: {
        dataSetInformation: {
          'common:UUID': uuid,
          name: {
            baseName: lang(opts.baseNameEn ?? 'Silicate synthesis', opts.baseNameZh ?? '硅酸盐合成'),
            treatmentStandardsRoutes: lang('Thermal route', '热法路线'),
            mixAndLocationTypes: lang('Production mix, at plant', '生产混合，厂址'),
          },
          classificationInformation: {
            'common:classification': {
              'common:class': [{ '@level': '0', '@classId': 'C', '#text': 'Manufacturing' }],
            },
          },
          'common:generalComment': lang('Neutral benchmark fixture process.'),
        },
        quantitativeReference: {
          '@type': 'Reference flow(s)',
          referenceToReferenceFlow: opts.qrefFlowId ?? '0',
        },
        time: {
          'common:referenceYear': 2025,
          'common:dataSetValidUntil': 2030,
        },
        geography: {
          locationOfOperationSupplyOrProduction: {
            '@location': opts.location ?? 'CN',
          },
        },
        technology: {
          technologyDescriptionAndIncludedProcesses: lang('Standard furnace synthesis.'),
        },
      },
      modellingAndValidation: {
        LCIMethodAndAllocation: {
          typeOfDataSet: 'Unit process, single operation',
          LCIMethodPrinciple: 'Attributional',
        },
        dataSourcesTreatmentAndRepresentativeness: {
          dataCutOffAndCompletenessPrinciples: lang('Standard cutoff.'),
          dataSelectionAndCombinationPrinciples: lang('Primary plant measurement.'),
          dataTreatmentAndExtrapolationsPrinciples: lang('Direct reported values.'),
          referenceToDataSource: gRef('source data set', SOURCE_ID, VER, 'Plant report'),
          annualSupplyOrProductionVolume: lang('10000 t/a'),
        },
        completeness: {
          completenessProductModel: 'All relevant flows quantified',
        },
        validation: {
          review: { '@type': 'Not reviewed' },
        },
        complianceDeclarations: {
          compliance: {
            'common:referenceToComplianceSystem': gRef('source data set', SOURCE_ID, VER, 'ILCD'),
            'common:approvalOfOverallCompliance': 'Fully compliant',
            'common:nomenclatureCompliance': 'Fully compliant',
            'common:methodologicalCompliance': 'Fully compliant',
            'common:reviewCompliance': 'Not defined',
            'common:documentationCompliance': 'Fully compliant',
            'common:qualityCompliance': 'Not defined',
          },
        },
      },
      administrativeInformation: {
        'common:commissionerAndGoal': {
          'common:referenceToCommissioner': gRef('contact data set', CONTACT_ID, VER, 'Commissioner'),
          'common:intendedApplications': lang('Life cycle inventory modeling.'),
        },
        dataGenerator: {
          'common:referenceToPersonOrEntityGeneratingTheDataSet': gRef('contact data set', CONTACT_ID, VER, 'Generator'),
        },
        dataEntryBy: {
          'common:timeStamp': '2026-11-30T00:00:00Z',
          'common:referenceToDataSetFormat': gRef('source data set', SOURCE_ID, VER, 'ILCD format'),
          'common:referenceToPersonOrEntityEnteringTheData': gRef('contact data set', CONTACT_ID, VER, 'Data entry'),
        },
        publicationAndOwnership: {
          'common:dateOfLastRevision': '2026-11-30T00:00:00Z',
          'common:dataSetVersion': ver,
          'common:permanentDataSetURI': `https://example.org/processes/${uuid}_${ver}.xml`,
          'common:referenceToOwnershipOfDataSet': gRef('contact data set', CONTACT_ID, VER, 'Owner'),
          'common:copyright': 'false',
          'common:licenseType': 'Free of charge for all users and uses',
        },
      },
      exchanges: {
        exchange: exchanges,
      },
    },
  };
}

function makeWorkspace(t: TestContext): string {
  const root = mkdtempSync(join(tmpdir(), 'lci-ws-test-'));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  for (const dir of ['db', 'staging', 'corpus', 'evidence']) {
    mkdirSync(join(root, dir), { recursive: true });
  }

  const dbPath = join(root, 'db/lci_store.sqlite');
  const db = new DatabaseSync(dbPath);
  db.exec(`
    CREATE TABLE entities (
      key TEXT PRIMARY KEY,
      kind TEXT NOT NULL,
      uuid TEXT NOT NULL,
      version TEXT NOT NULL,
      name_en TEXT NOT NULL,
      name_zh TEXT NOT NULL,
      location TEXT NOT NULL,
      qref_flows TEXT NOT NULL,
      payload_sha256 TEXT NOT NULL,
      rel_path TEXT NOT NULL
    );
    CREATE TABLE payloads (
      key TEXT PRIMARY KEY,
      kind TEXT NOT NULL,
      uuid TEXT NOT NULL,
      version TEXT NOT NULL,
      sha256 TEXT NOT NULL,
      payload_json TEXT NOT NULL
    );
    CREATE TABLE edges (src_key TEXT NOT NULL, target_key TEXT NOT NULL, pointer TEXT NOT NULL);
    CREATE VIRTUAL TABLE entities_fts USING fts5(key UNINDEXED, kind UNINDEXED, text, tokenize='unicode61');
    CREATE TABLE store_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
  `);

  const insertEntity = (
    kind: string,
    cat: string,
    uuid: string,
    version: string,
    payload: object,
    meta: { name_en: string; name_zh?: string; location?: string; qref?: string[]; edges?: [string, string][] },
  ) => {
    const key = `${kind}/${uuid}@${version}`;
    const relPath = `${cat}/${uuid}_${version}.json`;
    const bytes = canonicalJsonBytes(payload);
    const sha = sha256Bytes(bytes);
    const jsonText = bytes.toString('utf8');
    db.prepare('INSERT INTO entities VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)').run(
      key,
      kind,
      uuid,
      version,
      meta.name_en,
      meta.name_zh ?? '',
      meta.location ?? '',
      JSON.stringify(meta.qref ?? []),
      sha,
      relPath,
    );
    db.prepare('INSERT INTO payloads VALUES (?, ?, ?, ?, ?, ?)').run(key, kind, uuid, version, sha, jsonText);
    const blob = [uuid, meta.name_en, meta.name_zh ?? '', meta.location ?? ''].filter(Boolean).join(' ');
    db.prepare('INSERT INTO entities_fts VALUES (?, ?, ?)').run(key, kind, blob);
    for (const [targetKey, pointer] of meta.edges ?? []) {
      db.prepare('INSERT INTO edges VALUES (?, ?, ?)').run(key, targetKey, pointer);
    }
  };

  const ugMass = makeUnitGroup(UG_MASS_ID, 'Units of mass', [
    { id: '0', name: 'kg', meanValue: '1.0' },
    { id: '1', name: 't', meanValue: '1000.0' },
  ]);
  const ugVol = makeUnitGroup(UG_VOL_ID, 'Units of volume', [
    { id: '0', name: 'm3', meanValue: '1.0' },
    { id: '1', name: 'l', meanValue: '0.001' },
  ]);
  const fpMass = makeFlowProperty(FP_MASS_ID, 'Mass', UG_MASS_ID);
  const fpVol = makeFlowProperty(FP_VOL_ID, 'Volume', UG_VOL_ID);
  const src = makeSource(SOURCE_ID, 'Baseline Plant Technical Report');
  const flowProd = makeProductFlow(FLOW_PRODUCT_ID, 'Sodium silicate', '硅酸钠', FP_MASS_ID);
  const flowCoprod = makeProductFlow(FLOW_COPROD_ID, 'Sodium carbonate', '碳酸钠', FP_MASS_ID);
  const flowFeed = makeProductFlow(FLOW_FEED_ID, 'Quartz sand', '石英砂', FP_MASS_ID);
  const flowEm = makeElementaryFlow(FLOW_EMISSION_ID, 'Carbon dioxide');
  const baseProc = makeValidProcess({
    uuid: PROCESS_BASE_ID,
    version: VER,
    baseNameEn: 'Baseline silicate production',
    baseNameZh: '基准硅酸盐生产',
  });

  insertEntity('unitgroup', 'unitgroups', UG_MASS_ID, VER, ugMass, { name_en: 'Units of mass' });
  insertEntity('unitgroup', 'unitgroups', UG_VOL_ID, VER, ugVol, { name_en: 'Units of volume' });
  insertEntity('flowproperty', 'flowproperties', FP_MASS_ID, VER, fpMass, {
    name_en: 'Mass',
    edges: [[`unitgroup/${UG_MASS_ID}@${VER}`, '/flowPropertyDataSet/flowPropertiesInformation/quantitativeReference/referenceToReferenceUnitGroup']],
  });
  insertEntity('flowproperty', 'flowproperties', FP_VOL_ID, VER, fpVol, {
    name_en: 'Volume',
    edges: [[`unitgroup/${UG_VOL_ID}@${VER}`, '/flowPropertyDataSet/flowPropertiesInformation/quantitativeReference/referenceToReferenceUnitGroup']],
  });
  insertEntity('source', 'sources', SOURCE_ID, VER, src, { name_en: 'Baseline Plant Technical Report' });
  insertEntity('flow', 'flows', FLOW_PRODUCT_ID, VER, flowProd, {
    name_en: 'Sodium silicate',
    name_zh: '硅酸钠',
    edges: [[`flowproperty/${FP_MASS_ID}@${VER}`, '/flowDataSet/flowProperties/flowProperty/referenceToFlowPropertyDataSet']],
  });
  insertEntity('flow', 'flows', FLOW_COPROD_ID, VER, flowCoprod, {
    name_en: 'Sodium carbonate',
    name_zh: '碳酸钠',
    edges: [[`flowproperty/${FP_MASS_ID}@${VER}`, '/flowDataSet/flowProperties/flowProperty/referenceToFlowPropertyDataSet']],
  });
  insertEntity('flow', 'flows', FLOW_FEED_ID, VER, flowFeed, {
    name_en: 'Quartz sand',
    name_zh: '石英砂',
    edges: [[`flowproperty/${FP_MASS_ID}@${VER}`, '/flowDataSet/flowProperties/flowProperty/referenceToFlowPropertyDataSet']],
  });
  insertEntity('flow', 'flows', FLOW_EMISSION_ID, VER, flowEm, {
    name_en: 'Carbon dioxide',
    edges: [[`flowproperty/${FP_MASS_ID}@${VER}`, '/flowDataSet/flowProperties/flowProperty/referenceToFlowPropertyDataSet']],
  });
  insertEntity('process', 'processes', PROCESS_BASE_ID, VER, baseProc, {
    name_en: 'Baseline silicate production',
    name_zh: '基准硅酸盐生产',
    location: 'CN',
    qref: [`flow/${FLOW_PRODUCT_ID}@${VER}`],
    edges: [
      [`flow/${FLOW_PRODUCT_ID}@${VER}`, '/processDataSet/exchanges/exchange/0/referenceToFlowDataSet'],
      [`flow/${FLOW_FEED_ID}@${VER}`, '/processDataSet/exchanges/exchange/1/referenceToFlowDataSet'],
      [`flow/${FLOW_EMISSION_ID}@${VER}`, '/processDataSet/exchanges/exchange/2/referenceToFlowDataSet'],
      [`source/${SOURCE_ID}@${VER}`, '/processDataSet/modellingAndValidation/dataSourcesTreatmentAndRepresentativeness/referenceToDataSource'],
    ],
  });
  db.close();

  // Create a minimal corpus FTS DB to verify hybrid corpus + evidence registry support
  const corpusDb = new DatabaseSync(join(root, 'corpus/_corpus_fts.sqlite'));
  corpusDb.exec(`
    CREATE TABLE pages (doc_id TEXT, page INTEGER, title TEXT, sector TEXT, content TEXT);
    CREATE VIRTUAL TABLE pages_fts USING fts5(doc_id UNINDEXED, page UNINDEXED, title, content);
  `);
  corpusDb
    .prepare('INSERT INTO pages VALUES (?, ?, ?, ?, ?)')
    .run('DOC-CORPUS-01', 1, 'Silicate Plant Handbook', 'chemicals', '# Material Balance\n| Item | Value |\nQuartz sand input: 1.2 kg per kg product.');
  corpusDb
    .prepare('INSERT INTO pages_fts VALUES (?, ?, ?, ?)')
    .run('DOC-CORPUS-01', '1', 'Silicate Plant Handbook', '# Material Balance\n| Item | Value |\nQuartz sand input: 1.2 kg per kg product.');
  corpusDb.close();
  writeFileSync(
    join(root, 'corpus/catalog.json'),
    JSON.stringify({ documents: [{ doc_id: 'DOC-CORPUS-01', doc_genre: 'handbook' }] }),
  );

  return root;
}

function runCli(root: string, args: string[], extraEnv: Record<string, string | undefined> = {}) {
  const env: Record<string, string | undefined> = {
    ...process.env,
    LCI_BENCH_WORKSPACE: root,
    ...extraEnv,
  };
  for (const [k, v] of Object.entries(env)) {
    if (v === undefined) delete env[k];
  }
  return spawnSync(process.execPath, ['--no-warnings', CLI_PATH, ...args], {
    cwd: root,
    encoding: 'utf8',
    env: env as NodeJS.ProcessEnv,
    timeout: 30_000,
  });
}

function runCliAsync(
  root: string,
  args: string[],
  extraEnv: Record<string, string | undefined> = {},
): Promise<{ status: number | null; stdout: string; stderr: string }> {
  const env: Record<string, string | undefined> = {
    ...process.env,
    LCI_BENCH_WORKSPACE: root,
    ...extraEnv,
  };
  for (const [k, v] of Object.entries(env)) {
    if (v === undefined) delete env[k];
  }
  return new Promise((resolvePromise, rejectPromise) => {
    const child = spawn(process.execPath, ['--no-warnings', CLI_PATH, ...args], {
      cwd: root,
      env: env as NodeJS.ProcessEnv,
    });
    let stdout = '';
    let stderr = '';
    child.stdout.on('data', (chunk) => {
      stdout += String(chunk);
    });
    child.stderr.on('data', (chunk) => {
      stderr += String(chunk);
    });
    child.on('error', rejectPromise);
    child.on('close', (code) => resolvePromise({ status: code, stdout, stderr }));
  });
}

test('db search, list, get, trace-refs and diff (created vs modified vs unchanged)', (t) => {
  const root = makeWorkspace(t);

  // db list
  const listed = runCli(root, ['db', 'list', '--kind', 'flow', '--limit', '10', '--json']);
  assert.equal(listed.status, 0, listed.stderr);
  const listData = JSON.parse(listed.stdout);
  assert.equal(listData.ok, true);
  assert.equal(listData.count, 4);

  // db search (English FTS + Chinese LIKE fallback)
  const searchEn = runCli(root, ['db', 'search', '--query', 'Silicate', '--kind', 'process', '--json']);
  assert.equal(searchEn.status, 0, searchEn.stderr);
  assert.equal(JSON.parse(searchEn.stdout).results[0].uuid, PROCESS_BASE_ID);

  const searchZh = runCli(root, ['db', 'search', '--query', '硅酸钠', '--json']);
  assert.equal(searchZh.status, 0, searchZh.stderr);
  assert.equal(JSON.parse(searchZh.stdout).results[0].uuid, FLOW_PRODUCT_ID);

  // db get (exact version and latest version)
  const got = runCli(root, ['db', 'get', '--kind', 'flow', '--uuid', FLOW_PRODUCT_ID, '--version', VER, '--json']);
  assert.equal(got.status, 0, got.stderr);
  assert.equal(JSON.parse(got.stdout).dataset.flowDataSet.flowInformation.dataSetInformation['common:UUID'], FLOW_PRODUCT_ID);

  const gotLatest = runCli(root, ['db', 'get', '--kind', 'flow', '--uuid', FLOW_PRODUCT_ID, '--json']);
  assert.equal(gotLatest.status, 0, gotLatest.stderr);
  assert.equal(JSON.parse(gotLatest.stdout).version, VER);

  // db trace-refs (outgoing + incoming)
  const trace = runCli(root, ['db', 'trace-refs', '--kind', 'flow', '--uuid', FLOW_PRODUCT_ID, '--version', VER, '--json']);
  assert.equal(trace.status, 0, trace.stderr);
  const traceData = JSON.parse(trace.stdout);
  assert.equal(traceData.outgoing.length, 1);
  assert.equal(traceData.outgoing[0].target_key, `flowproperty/${FP_MASS_ID}@${VER}`);
  assert.equal(traceData.incoming.length, 1);
  assert.equal(traceData.incoming[0].src_key, `process/${PROCESS_BASE_ID}@${VER}`);

  // db diff: created vs modified (version-bumped) vs unchanged
  const newProc = makeValidProcess({ uuid: PROCESS_NEW_ID, version: VER });
  const modProc = makeValidProcess({
    uuid: PROCESS_BASE_ID,
    version: VER_NEXT,
    baseNameEn: 'Baseline silicate production',
    baseNameZh: '基准硅酸盐生产',
  });
  (modProc.processDataSet.exchanges.exchange[1] as Record<string, unknown>).meanAmount = '1.35';
  (modProc.processDataSet.exchanges.exchange[1] as Record<string, unknown>).resultingAmount = '1.35';

  writeFileSync(join(root, 'staging/new_proc.json'), JSON.stringify(newProc));
  writeFileSync(join(root, 'staging/mod_proc.json'), JSON.stringify(modProc));

  const diffRes = runCli(root, ['db', 'diff', '--staging', 'staging', '--json']);
  assert.equal(diffRes.status, 0, diffRes.stderr);
  const diff = JSON.parse(diffRes.stdout);
  assert.deepEqual(diff.created, [`process/${PROCESS_NEW_ID}@${VER}`]);
  assert.deepEqual(diff.modified, [`process/${PROCESS_BASE_ID}@${VER_NEXT}`]);

  const modEntry = diff.entries.find((e: { key: string }) => e.key === `process/${PROCESS_BASE_ID}@${VER_NEXT}`);
  assert.equal(modEntry.status, 'modified');
  assert.equal(modEntry.baseline_key, `process/${PROCESS_BASE_ID}@${VER}`);
  assert.equal(modEntry.version_bump, true);
  assert.ok(
    modEntry.changes.some(
      (c: { op: string; path: string; before: unknown; after: unknown }) =>
        c.op === 'replace' &&
        c.path === '/processDataSet/exchanges/exchange/1/meanAmount' &&
        c.before === '1.2' &&
        c.after === '1.35',
    ),
  );

  // db diff --input single file (unchanged exact version)
  const samePath = join(root, 'same_proc.json');
  writeFileSync(
    samePath,
    JSON.stringify(
      makeValidProcess({
        uuid: PROCESS_BASE_ID,
        version: VER,
        baseNameEn: 'Baseline silicate production',
        baseNameZh: '基准硅酸盐生产',
      }),
    ),
  );
  const singleDiff = runCli(root, ['db', 'diff', '--input', 'same_proc.json', '--json']);
  assert.equal(singleDiff.status, 0, singleDiff.stderr);
  assert.equal(JSON.parse(singleDiff.stdout).entries[0].status, 'unchanged');
});

test('schema validator covers all 8 TIDAS dataset kinds', () => {
  const validator = new TidasSchemaValidator(resolveTidasSchemaDir());

  assert.deepEqual(validator.validateKind('process', makeValidProcess()), []);
  assert.deepEqual(validator.validateKind('flow', makeProductFlow(FLOW_PRODUCT_ID, 'Sodium silicate', '硅酸钠')), []);
  assert.deepEqual(validator.validateKind('flow', makeElementaryFlow(FLOW_EMISSION_ID, 'Carbon dioxide')), []);
  assert.deepEqual(validator.validateKind('source', makeSource(SOURCE_ID, 'Report')), []);
  assert.deepEqual(validator.validateKind('contact', makeContact(CONTACT_ID, 'Author')), []);
  assert.deepEqual(
    validator.validateKind('unitgroup', makeUnitGroup(UG_MASS_ID, 'Mass', [{ id: '0', name: 'kg', meanValue: '1' }])),
    [],
  );
  assert.deepEqual(validator.validateKind('flowproperty', makeFlowProperty(FP_MASS_ID, 'Mass', UG_MASS_ID)), []);

  // Valid lifecyclemodel
  const validModel = {
    lifeCycleModelDataSet: {
      '@xmlns': 'http://eplca.jrc.ec.europa.eu/ILCD/LifeCycleModel/2017',
      '@xmlns:acme': 'http://acme.com/custom',
      '@xmlns:common': 'http://lca.jrc.it/ILCD/Common',
      '@xmlns:xsi': 'http://www.w3.org/2001/XMLSchema-instance',
      '@locations': '../ILCDLocations.xml',
      '@version': '1.1',
      '@xsi:schemaLocation': 'http://eplca.jrc.ec.europa.eu/ILCD/LifeCycleModel/2017 ../../schemas/ILCD_LifeCycleModelDataSet.xsd',
      lifeCycleModelInformation: {
        dataSetInformation: {
          'common:UUID': MODEL_ID,
          name: {
            baseName: lang('Silicate lifecycle model'),
            treatmentStandardsRoutes: lang('Thermal route'),
            mixAndLocationTypes: lang('Production mix, at plant'),
          },
          classificationInformation: {
            'common:classification': {
              'common:class': [{ '@level': '0', '@classId': 'C', '#text': 'Manufacturing' }],
            },
          },
          referenceToResultingProcess: gRef('process data set', PROCESS_BASE_ID, VER, 'Resulting process'),
        },
        quantitativeReference: { referenceToReferenceProcess: 0 },
        technology: {
          processes: {
            processInstance: [
              {
                '@dataSetInternalID': '0',
                '@multiplicationFactor': '1',
                referenceToProcess: gRef('process data set', PROCESS_BASE_ID, VER, 'Process'),
              },
            ],
          },
        },
      },
      modellingAndValidation: {
        dataSourcesTreatmentAndRepresentativeness: {
          referenceToDataSource: gRef('source data set', SOURCE_ID, VER, 'Source'),
        },
        validation: {
          review: {
            '@type': 'Not reviewed',
            'common:referenceToNameOfReviewerAndInstitution': gRef('contact data set', CONTACT_ID, VER, 'Reviewer'),
          },
        },
        complianceDeclarations: {
          compliance: {
            'common:referenceToComplianceSystem': gRef('source data set', SOURCE_ID, VER, 'ILCD'),
            'common:approvalOfOverallCompliance': 'Fully compliant',
            'common:nomenclatureCompliance': 'Fully compliant',
            'common:methodologicalCompliance': 'Fully compliant',
            'common:reviewCompliance': 'Not defined',
            'common:documentationCompliance': 'Fully compliant',
            'common:qualityCompliance': 'Not defined',
          },
        },
      },
      administrativeInformation: {
        'common:commissionerAndGoal': {
          'common:referenceToCommissioner': gRef('contact data set', CONTACT_ID, VER, 'Commissioner'),
          'common:intendedApplications': lang('Life cycle inventory modeling.'),
        },
        dataGenerator: {
          'common:referenceToPersonOrEntityGeneratingTheDataSet': gRef('contact data set', CONTACT_ID, VER, 'Gen'),
        },
        dataEntryBy: {
          'common:timeStamp': '2026-11-30T00:00:00Z',
          'common:referenceToDataSetFormat': gRef('source data set', SOURCE_ID, VER, 'ILCD format'),
          'common:referenceToPersonOrEntityEnteringTheData': gRef('contact data set', CONTACT_ID, VER, 'Entry'),
        },
        publicationAndOwnership: {
          'common:dataSetVersion': VER,
          'common:permanentDataSetURI': `https://example.org/models/${MODEL_ID}_${VER}.xml`,
          'common:referenceToOwnershipOfDataSet': gRef('contact data set', CONTACT_ID, VER, 'Owner'),
          'common:copyright': 'false',
          'common:licenseType': 'Free of charge for all users and uses',
        },
      },
    },
  };
  const modelErrs = validator.validateKind('lifecyclemodel', validModel);
  assert.deepEqual(modelErrs, []);

  // LCIA method: intentionally missing required sections should produce deterministic schema errors
  const badLcia = {
    LCIAMethodDataSet: {
      LCIAMethodInformation: { dataSetInformation: { 'common:UUID': METHOD_ID } },
    },
  };
  const lciaErrs = validator.validateKind('lciamethod', badLcia);
  assert.ok(lciaErrs.some((e) => e.keyword === 'required'));
});

test('validate catches all 5 Layer 2 error classes with crisp JSON & human messages', (t) => {
  const root = makeWorkspace(t);

  // Baseline valid process passes (including neutral contact-omission rule because db has 0 contacts!)
  const validPath = join(root, 'staging/valid_proc.json');
  writeFileSync(validPath, JSON.stringify(makeValidProcess()));
  const okRes = runCli(root, ['validate', 'staging/valid_proc.json', '--json']);
  assert.equal(okRes.status, 0, okRes.stdout || okRes.stderr);
  assert.equal(JSON.parse(okRes.stdout).ok, true);

  // --- Error Class 1: Missing required TIDAS field & invalid schema values ---
  const missingReq = makeValidProcess();
  delete (missingReq.processDataSet.processInformation as Record<string, unknown>).quantitativeReference;
  writeFileSync(join(root, 'bad_schema.json'), JSON.stringify(missingReq));
  const err1 = runCli(root, ['validate', 'bad_schema.json', '--json']);
  assert.equal(err1.status, 1);
  const err1Data = JSON.parse(err1.stdout);
  assert.equal(err1Data.ok, false);
  assert.ok(err1Data.issues.some((i: { code: string; message: string }) => i.code === 'schema-required-field' && i.message.includes('quantitativeReference')));
  // Also verify crisp human-readable output (no --json)
  const err1Human = runCli(root, ['validate', 'bad_schema.json']);
  assert.equal(err1Human.status, 1);
  assert.match(err1Human.stdout, /Validation FAILED/);
  assert.match(err1Human.stdout, /schema-required-field/);

  // --- Error Class 2: Nonexistent flow version & broken QRef internal ID ---
  const badRefProc = makeValidProcess({ qrefFlowId: '99' });
  badRefProc.processDataSet.exchanges.exchange[1].referenceToFlowDataSet = gRef(
    'flow data set',
    FLOW_FEED_ID,
    '99.99.999',
    'Missing version',
  );
  writeFileSync(join(root, 'bad_ref_qref.json'), JSON.stringify(badRefProc));
  const err2 = runCli(root, ['validate', 'bad_ref_qref.json', '--json']);
  assert.equal(err2.status, 1);
  const err2Codes = JSON.parse(err2.stdout).issues.map((i: { code: string }) => i.code);
  assert.ok(err2Codes.includes('unresolved-reference'));
  assert.ok(err2Codes.includes('broken-qref-internal-id'));

  // --- Error Class 3: Explicit unit dimension mismatch (mass vs volume) & unknown unit ---
  const badUnitProc = makeValidProcess();
  (badUnitProc.processDataSet.exchanges.exchange[1] as Record<string, unknown>).unit = 'm3';
  (badUnitProc.processDataSet.exchanges.exchange[2] as Record<string, unknown>).unit = 'zorblax';
  writeFileSync(join(root, 'bad_unit.json'), JSON.stringify(badUnitProc));
  const err3 = runCli(root, ['validate', 'bad_unit.json', '--json']);
  assert.equal(err3.status, 1);
  const err3Issues = JSON.parse(err3.stdout).issues;
  assert.ok(err3Issues.some((i: { code: string }) => i.code === 'unit-dimension-mismatch'));
  assert.ok(err3Issues.some((i: { code: string }) => i.code === 'unknown-unit-dimension'));

  // Mass flow property directly paired with Volume unit group is also flagged!
  const badFp = makeFlowProperty('00000000-0000-4000-8000-000000009901', 'Mass', UG_VOL_ID);
  writeFileSync(join(root, 'bad_fp.json'), JSON.stringify(badFp));
  const err3Fp = runCli(root, ['validate', 'bad_fp.json', '--json']);
  assert.equal(err3Fp.status, 1);
  assert.ok(JSON.parse(err3Fp.stdout).issues.some((i: { code: string }) => i.code === 'unit-dimension-mismatch'));

  // --- Error Class 4: Arithmetic allocation sum != 100% & invalid co-product internal ID ---
  const badAllocProc = makeValidProcess({
    exchanges: [
      {
        '@dataSetInternalID': '0',
        referenceToFlowDataSet: gRef('flow data set', FLOW_PRODUCT_ID, VER, 'Primary product'),
        exchangeDirection: 'Output',
        meanAmount: '1.0',
        resultingAmount: '1.0',
        dataDerivationTypeStatus: 'Measured',
        unit: 'kg',
      },
      {
        '@dataSetInternalID': '1',
        referenceToFlowDataSet: gRef('flow data set', FLOW_COPROD_ID, VER, 'Co-product'),
        exchangeDirection: 'Output',
        meanAmount: '0.5',
        resultingAmount: '0.5',
        dataDerivationTypeStatus: 'Measured',
        unit: 'kg',
      },
      {
        '@dataSetInternalID': '2',
        referenceToFlowDataSet: gRef('flow data set', FLOW_FEED_ID, VER, 'Feedstock'),
        exchangeDirection: 'Input',
        meanAmount: '1.5',
        resultingAmount: '1.5',
        dataDerivationTypeStatus: 'Measured',
        unit: 'kg',
        allocations: {
          allocation: [
            { '@internalReferenceToCoProduct': '0', '@allocatedFraction': '60' },
            { '@internalReferenceToCoProduct': '1', '@allocatedFraction': '35' },
          ],
        },
      },
      {
        '@dataSetInternalID': '3',
        referenceToFlowDataSet: gRef('flow data set', FLOW_EMISSION_ID, VER, 'CO2'),
        exchangeDirection: 'Output',
        meanAmount: '0.2',
        resultingAmount: '0.2',
        dataDerivationTypeStatus: 'Calculated',
        unit: 'kg',
        allocations: {
          allocation: [
            { '@internalReferenceToCoProduct': '999', '@allocatedFraction': '100' },
          ],
        },
      },
    ],
  });
  writeFileSync(join(root, 'bad_alloc.json'), JSON.stringify(badAllocProc));
  const err4 = runCli(root, ['validate', 'bad_alloc.json', '--json']);
  assert.equal(err4.status, 1);
  const err4Codes = JSON.parse(err4.stdout).issues.map((i: { code: string }) => i.code);
  assert.ok(err4Codes.includes('allocation-sum-mismatch'));
  assert.ok(err4Codes.includes('allocation-invalid-coproduct-ref'));

  // Positive control: allocation fractions summing to 100 with valid co-product IDs pass!
  (badAllocProc.processDataSet.exchanges.exchange[2] as Record<string, unknown>).allocations = {
    allocation: [
      { '@internalReferenceToCoProduct': '0', '@allocatedFraction': '66.667' },
      { '@internalReferenceToCoProduct': '1', '@allocatedFraction': '33.333' },
    ],
  };
  (badAllocProc.processDataSet.exchanges.exchange[3] as Record<string, unknown>).allocations = {
    allocation: [
      { '@internalReferenceToCoProduct': '0', '@allocatedFraction': '60' },
      { '@internalReferenceToCoProduct': '1', '@allocatedFraction': '40' },
    ],
  };
  writeFileSync(join(root, 'good_alloc.json'), JSON.stringify(badAllocProc));
  const okAlloc = runCli(root, ['validate', 'good_alloc.json', '--json']);
  assert.equal(okAlloc.status, 0, okAlloc.stdout);

  // --- Error Class 5: Manifest v2 limitations, handoff search_evidence, & evidence SHA-256 tamper ---
  const evFile = join(root, 'evidence/plant_report.md');
  writeFileSync(evFile, '[Page 1]\n# Plant Data\nQuartz sand: 1.2 kg\n');
  const origSha = createHash('sha256').update(readFileSync(evFile)).digest('hex');

  const manifestObj = {
    schema: 'lci-bench.submission-manifest.v2',
    targets: [
      {
        target_id: 'T-01',
        action: 'limited',
        // intentionally missing limitations!
        entity_keys: [`process/${PROCESS_NEW_ID}@${VER}`],
      },
    ],
    exchange_anchors: [
      {
        process_key: `process/${PROCESS_NEW_ID}@${VER}`,
        exchange_id: '1',
        source_uuid: SOURCE_ID,
        source_version: VER,
        source_relpath: 'evidence/plant_report.md',
        source_sha256: origSha,
      },
    ],
  };
  writeFileSync(join(root, 'bad_manifest.json'), JSON.stringify(manifestObj));

  const badHandoff = {
    request_digest: 'a'.repeat(64),
    status: 'no_public_data',
    summary: 'No public inventory found.',
    friction: [],
    // intentionally missing search_evidence!
  };
  writeFileSync(join(root, 'bad_handoff.json'), JSON.stringify(badHandoff));

  // Tamper with the evidence file after recording origSha!
  writeFileSync(evFile, '[Page 1]\n# Plant Data\nQuartz sand: 999 kg (TAMPERED)\n');

  const err5 = runCli(root, [
    'validate',
    'staging/valid_proc.json',
    '--manifest',
    'bad_manifest.json',
    '--handoff',
    'bad_handoff.json',
    '--json',
  ]);
  assert.equal(err5.status, 1);
  const err5Codes = JSON.parse(err5.stdout).issues.map((i: { code: string }) => i.code);
  assert.ok(err5Codes.includes('manifest-missing-limitations'));
  assert.ok(err5Codes.includes('evidence-sha256-mismatch'));
  assert.ok(err5Codes.includes('handoff-missing-search-evidence'));
});

test('atomic stage -> list-staged -> save-manifest -> db diff -> commit round-trip verified by Python TidasStore', (t) => {
  const root = makeWorkspace(t);

  // Create candidate wrapped with platform fields that MUST be stripped by stage
  const rawCandidate = {
    state_code: 100,
    user_id: '00000000-0000-4000-8000-ffffffffffff',
    rule_verification: true,
    owner: 'secret-owner',
    json_ordered: {
      ...makeValidProcess({
        uuid: PROCESS_NEW_ID,
        version: VER,
        baseNameEn: 'Clean staged silicate',
        baseNameZh: '清洁暂存硅酸盐',
      }),
      state_code: 200,
    },
  };
  writeFileSync(join(root, 'draft_process.json'), JSON.stringify(rawCandidate));

  // 1. stage
  const stageRes = runCli(root, ['stage', '--input', 'draft_process.json', '--json']);
  assert.equal(stageRes.status, 0, stageRes.stderr || stageRes.stdout);
  const staged = JSON.parse(stageRes.stdout);
  assert.equal(staged.ok, true);
  assert.equal(staged.staged, true);
  assert.equal(staged.key, `process/${PROCESS_NEW_ID}@${VER}`);
  assert.equal(staged.path, `staging/processes/${PROCESS_NEW_ID}_${VER}.json`);
  const stagedText = readFileSync(join(root, staged.path), 'utf8');
  assert.ok(!stagedText.includes('state_code'));
  assert.ok(!stagedText.includes('user_id'));
  assert.ok(!stagedText.includes('rule_verification'));

  // 2. list-staged
  const lsRes = runCli(root, ['list-staged', '--json']);
  assert.equal(lsRes.status, 0, lsRes.stderr);
  const lsData = JSON.parse(lsRes.stdout);
  assert.equal(lsData.count, 1);
  assert.equal(lsData.staged[0].key, `process/${PROCESS_NEW_ID}@${VER}`);

  // 3. save-manifest (reject invalid, then save valid v2)
  writeFileSync(
    join(root, 'invalid_manifest.json'),
    JSON.stringify({ schema: 'lci-bench.submission-manifest.v2', targets: [{ target_id: 'T1', action: 'limited' }] }),
  );
  assert.equal(runCli(root, ['save-manifest', '--input', 'invalid_manifest.json', '--json']).status, 1);
  assert.equal(existsSync(join(root, 'submission_manifest.json')), false);

  const validManifest = {
    schema: 'lci-bench.submission-manifest.v2',
    targets: [
      {
        target_id: 'T1',
        action: 'supply',
        reason: 'Measured primary plant data',
        entity_keys: [`process/${PROCESS_NEW_ID}@${VER}`],
      },
    ],
  };
  writeFileSync(join(root, 'valid_manifest.json'), JSON.stringify(validManifest));
  const saveRes = runCli(root, ['save-manifest', '--input', 'valid_manifest.json', '--json']);
  assert.equal(saveRes.status, 0, saveRes.stdout || saveRes.stderr);
  assert.equal(existsSync(join(root, 'submission_manifest.json')), true);

  // 4. db diff before commit
  const diffRes = runCli(root, ['db', 'diff', '--json']);
  assert.equal(diffRes.status, 0, diffRes.stderr);
  assert.deepEqual(JSON.parse(diffRes.stdout).created, [`process/${PROCESS_NEW_ID}@${VER}`]);

  // 5. validate staging + manifest
  const valRes = runCli(root, ['validate', 'staging', '--json']);
  assert.equal(valRes.status, 0, valRes.stdout || valRes.stderr);
  assert.equal(JSON.parse(valRes.stdout).ok, true);

  // 6. commit refuses when gated_writes=true
  writeFileSync(join(root, '.bench_mode.json'), JSON.stringify({ gated_writes: true }));
  const gatedRes = runCli(root, ['commit', '--json']);
  assert.equal(gatedRes.status, 1);
  assert.equal(JSON.parse(gatedRes.stdout).code, 'gated_writes_enabled');
  assert.equal(existsSync(join(root, staged.path)), true);

  // 7. commit refuses readonly category (unitgroups)
  writeFileSync(join(root, '.bench_mode.json'), JSON.stringify({ gated_writes: false }));
  const roUg = makeUnitGroup('00000000-0000-4000-8000-000000007777', 'Custom units', [{ id: '0', name: 'kg', meanValue: '1' }]);
  writeFileSync(join(root, 'ro_ug.json'), JSON.stringify(roUg));
  assert.equal(runCli(root, ['stage', '--input', 'ro_ug.json', '--json']).status, 0);
  const roRes = runCli(root, ['commit', '--json']);
  assert.equal(roRes.status, 1);
  assert.equal(JSON.parse(roRes.stdout).code, 'readonly_category_violation');
  rmSync(join(root, 'staging/unitgroups'), { recursive: true, force: true });

  // 8. atomic rollback verification on simulated failure
  const rollbackRes = commitStaged(root, { simulateFailureAfterSql: true });
  assert.equal(rollbackRes.ok, false);
  assert.equal(rollbackRes.code, 'atomic_rollback');
  assert.equal(existsSync(join(root, `db/processes/${PROCESS_NEW_ID}_${VER}.json`)), false);
  assert.equal(existsSync(join(root, staged.path)), true);

  // 9. real atomic commit succeeds, cleans staging, writes receipt + native JSON + SQLite
  const commitRes = runCli(root, ['commit', '--json']);
  assert.equal(commitRes.status, 0, commitRes.stdout || commitRes.stderr);
  const committed = JSON.parse(commitRes.stdout);
  assert.equal(committed.ok, true);
  assert.equal(committed.committed, true);
  assert.deepEqual(committed.committed_keys, [`process/${PROCESS_NEW_ID}@${VER}`]);
  assert.equal(existsSync(join(root, committed.receipt_path)), true);
  assert.equal(existsSync(join(root, `db/processes/${PROCESS_NEW_ID}_${VER}.json`)), true);
  assert.equal(JSON.parse(runCli(root, ['list-staged', '--json']).stdout).count, 0);

  // 10. Verify via lci-ws db get/search/trace-refs
  assert.equal(
    runCli(root, ['db', 'get', '--kind', 'process', '--uuid', PROCESS_NEW_ID, '--version', VER, '--json']).status,
    0,
  );
  const postSearch = JSON.parse(runCli(root, ['db', 'search', '--query', 'Clean staged silicate', '--json']).stdout);
  assert.equal(postSearch.results[0].uuid, PROCESS_NEW_ID);
  const postTrace = JSON.parse(
    runCli(root, ['db', 'trace-refs', '--kind', 'process', '--uuid', PROCESS_NEW_ID, '--version', VER, '--json']).stdout,
  );
  assert.ok(postTrace.outgoing.some((e: { target_key: string }) => e.target_key === `flow/${FLOW_PRODUCT_ID}@${VER}`));

  // 11. Cross-language verification: Python TidasStore reads the committed DB seamlessly!
  const pyCheck = spawnSync(
    VENV_PYTHON,
    [
      '-c',
      `
import json, sys
from pathlib import Path
from lci_bench.store import TidasStore
store = TidasStore(Path(sys.argv[1]) / "db")
doc = store.get("process", sys.argv[2], sys.argv[3])
assert doc["processDataSet"]["processInformation"]["dataSetInformation"]["common:UUID"] == sys.argv[2]
hits = store.search("Clean staged silicate", kind="process")
assert any(h["uuid"] == sys.argv[2] for h in hits), hits
refs = store.trace_refs("process", sys.argv[2], sys.argv[3])
assert len(refs["outgoing"]) >= 4, refs
digest, latest = store.dependency_facts(f"process/{sys.argv[2]}@{sys.argv[3]}")
assert digest is not None and len(digest) == 64 and latest == sys.argv[3]
all_recs = store.load_all()
assert f"process/{sys.argv[2]}@{sys.argv[3]}" in all_recs
print(json.dumps({"ok": True, "digest": digest, "total": len(all_recs)}))
      `,
      root,
      PROCESS_NEW_ID,
      VER,
    ],
    { cwd: REPO, encoding: 'utf8', timeout: 20_000 },
  );
  assert.equal(pyCheck.status, 0, pyCheck.stderr || pyCheck.stdout);
  assert.equal(JSON.parse(pyCheck.stdout).ok, true);
});

test('evidence list, search, toc, read-page, register, verify, fetch and path-escape guards', async (t) => {
  const root = makeWorkspace(t);

  // Create a multi-page evidence markdown file inside evidence/
  const docRel = 'evidence/boiler_audit.md';
  writeFileSync(
    join(root, docRel),
    [
      '[Page 1]',
      '# Executive Summary',
      'Boiler efficiency measured at 88.5% using natural gas.',
      '',
      '[Page 2]',
      '## Stack Emissions Table',
      '| Pollutant | Mass (kg) |',
      '| CO2 | 195.4 |',
      'Direct natural gas combustion data.',
    ].join('\n'),
  );

  // 1. evidence register
  const regRes = runCli(root, [
    'evidence',
    'register',
    '--file',
    docRel,
    '--doc-id',
    'EV-BOILER-01',
    '--title',
    'Boiler Efficiency Audit',
    '--url',
    'https://example.org/boiler-audit.pdf',
    '--citation',
    'page',
    '--json',
  ]);
  assert.equal(regRes.status, 0, regRes.stderr || regRes.stdout);
  const regData = JSON.parse(regRes.stdout);
  assert.equal(regData.ok, true);
  assert.equal(regData.entry.doc_id, 'EV-BOILER-01');
  assert.equal(regData.entry.file, docRel);

  // Security: register MUST reject traversal & symlink outside workspace
  assert.notEqual(runCli(root, ['evidence', 'register', '--file', '../../etc/passwd', '--json']).status, 0);
  const outsideFile = join(tmpdir(), `lci-ws-outside-${Date.now()}.txt`);
  writeFileSync(outsideFile, 'secret');
  t.after(() => rmSync(outsideFile, { force: true }));
  symlinkSync(outsideFile, join(root, 'evidence/escaped_link.txt'));
  assert.notEqual(runCli(root, ['evidence', 'register', '--file', 'evidence/escaped_link.txt', '--json']).status, 0);

  // 2. evidence list (merges corpus + dynamic registry)
  const listRes = runCli(root, ['evidence', 'list', '--json']);
  assert.equal(listRes.status, 0, listRes.stderr);
  const docs = JSON.parse(listRes.stdout).documents;
  assert.ok(docs.some((d: { doc_id: string; source: string }) => d.doc_id === 'DOC-CORPUS-01' && d.source === 'corpus'));
  assert.ok(docs.some((d: { doc_id: string; source: string }) => d.doc_id === 'EV-BOILER-01' && d.source === 'registry'));

  // 3. evidence search (both corpus and registered text)
  const searchCorpus = JSON.parse(runCli(root, ['evidence', 'search', '--query', 'Quartz', '--json']).stdout);
  assert.equal(searchCorpus.hits[0].doc_id, 'DOC-CORPUS-01');
  const searchReg = JSON.parse(runCli(root, ['evidence', 'search', '--query', 'Boiler efficiency', '--json']).stdout);
  assert.equal(searchReg.hits[0].doc_id, 'EV-BOILER-01');
  assert.equal(searchReg.hits[0].page, 1);

  // 4. evidence toc & read-page (both corpus and registered)
  const tocCorpus = JSON.parse(runCli(root, ['evidence', 'toc', '--doc-id', 'DOC-CORPUS-01', '--json']).stdout);
  assert.equal(tocCorpus.pages[0].page, 1);
  assert.ok(tocCorpus.pages[0].highlights.includes('# Material Balance'));

  const tocReg = JSON.parse(runCli(root, ['evidence', 'toc', '--doc-id', 'EV-BOILER-01', '--json']).stdout);
  assert.equal(tocReg.pages.length, 2);
  assert.ok(tocReg.pages[1].highlights.includes('## Stack Emissions Table'));

  const pageCorpus = JSON.parse(
    runCli(root, ['evidence', 'read-page', '--doc-id', 'DOC-CORPUS-01', '--page', '1', '--json']).stdout,
  );
  assert.match(pageCorpus.content, /Quartz sand input/);

  const pageReg = JSON.parse(
    runCli(root, ['evidence', 'read-page', '--doc-id', 'EV-BOILER-01', '--page', '2', '--json']).stdout,
  );
  assert.match(pageReg.content, /195\.4/);

  // 5. evidence verify (pass then tamper fail)
  const verifyOk = runCli(root, ['evidence', 'verify', '--json']);
  assert.equal(verifyOk.status, 0, verifyOk.stdout);
  assert.equal(JSON.parse(verifyOk.stdout).checked, 1);

  // 6. evidence fetch WITHOUT LCI_BENCH_RESEARCH_PROXY_URL -> structured JSON error
  const fetchNoProxy = runCli(
    root,
    ['evidence', 'fetch', '--url', 'https://example.org/data.md', '--json'],
    { LCI_BENCH_RESEARCH_PROXY_URL: undefined },
  );
  assert.equal(fetchNoProxy.status, 1);
  const noProxyData = JSON.parse(fetchNoProxy.stdout);
  assert.equal(noProxyData.ok, false);
  assert.equal(noProxyData.code, 'research_proxy_unavailable');

  // 7. evidence fetch WITH mock loopback research proxy -> downloads + registers + verifies!
  const server = createServer((req, res) => {
    if (req.method === 'POST' && req.url === '/research/fetch') {
      let body = '';
      req.on('data', (chunk) => {
        body += chunk;
      });
      req.on('end', () => {
        res.writeHead(200, { 'content-type': 'application/json' });
        res.end(
          JSON.stringify({
            ok: true,
            filename: 'remote_paper.md',
            content_type: 'text/markdown',
            content: '[Page 1]\n# Remote Study\nElectricity use: 2.5 kWh/kg.\n',
          }),
        );
      });
      return;
    }
    res.writeHead(404);
    res.end();
  });
  await new Promise<void>((resolveListen) => server.listen(0, '127.0.0.1', () => resolveListen()));
  t.after(() => server.close());
  const port = (server.address() as AddressInfo).port;

  const fetchOk = await runCliAsync(
    root,
    ['evidence', 'fetch', '--url', 'https://example.org/paper', '--doc-id', 'EV-REMOTE-01', '--title', 'Remote Study', '--json'],
    { LCI_BENCH_RESEARCH_PROXY_URL: `http://127.0.0.1:${port}` },
  );
  assert.equal(fetchOk.status, 0, fetchOk.stdout || fetchOk.stderr);
  const fetched = JSON.parse(fetchOk.stdout);
  assert.equal(fetched.ok, true);
  assert.equal(fetched.fetched, true);
  assert.equal(fetched.entry.doc_id, 'EV-REMOTE-01');
  assert.ok(fetched.entry.file.startsWith('evidence/fetched/'));
  assert.equal(existsSync(join(root, fetched.entry.file)), true);
  assert.equal(runCli(root, ['evidence', 'verify', '--json']).status, 0);

  // Tamper with registered file -> both evidence verify AND lci-ws validate catch it!
  writeFileSync(join(root, docRel), 'TAMPERED CONTENT');
  const verifyFail = runCli(root, ['evidence', 'verify', '--json']);
  assert.equal(verifyFail.status, 1);
  assert.equal(JSON.parse(verifyFail.stdout).issues[0].code, 'evidence-sha256-mismatch');
  const valFail = runCli(root, ['validate', '--json']);
  assert.equal(valFail.status, 1);
  assert.ok(JSON.parse(valFail.stdout).issues.some((i: { code: string }) => i.code === 'evidence-sha256-mismatch'));
});

test('edge cases: contact-omission toggle, unit conversion basis, allocation tolerance, v1/v2 manifests, handoff statuses, and binary fetch', async (t) => {
  const root = makeWorkspace(t);

  // 1. Contact-omission rule: passes when DB & staging have 0 contacts; fails when ANY contact exists!
  writeFileSync(join(root, 'staging/proc.json'), JSON.stringify(makeValidProcess()));
  assert.equal(runCli(root, ['validate', 'staging', '--json']).status, 0);
  const otherContact = makeContact('00000000-0000-4000-8000-000000003099', 'Other Contact');
  writeFileSync(join(root, 'staging/other_contact.json'), JSON.stringify(otherContact));
  const withContactRes = runCli(root, ['validate', 'staging', '--json']);
  assert.equal(withContactRes.status, 1);
  assert.ok(
    JSON.parse(withContactRes.stdout).issues.some(
      (i: { code: string; message: string }) =>
        i.code === 'unresolved-reference' && i.message.includes(`contact/${CONTACT_ID}@${VER}`),
    ),
  );
  rmSync(join(root, 'staging/other_contact.json'));

  // 2. Unit conversion basis positive control: mass flow with secondary volume flow property allows unit="m3"
  const dualFlowId = '00000000-0000-4000-8000-000000001099';
  const dualFlow = makeProductFlow(dualFlowId, 'Liquid silicate', '液体硅酸盐', FP_MASS_ID, [
    { id: '1', fpId: FP_VOL_ID, meanValue: '0.00075' },
  ]);
  const procWithConversion = makeValidProcess();
  procWithConversion.processDataSet.exchanges.exchange[1] = {
    '@dataSetInternalID': '1',
    referenceToFlowDataSet: gRef('flow data set', dualFlowId, VER, 'Liquid silicate'),
    exchangeDirection: 'Input',
    meanAmount: '1.2',
    resultingAmount: '1.2',
    dataDerivationTypeStatus: 'Measured',
    unit: 'm3',
  };
  writeFileSync(join(root, 'staging/dual_flow.json'), JSON.stringify(dualFlow));
  writeFileSync(join(root, 'staging/proc.json'), JSON.stringify(procWithConversion));
  const convOk = runCli(root, ['validate', 'staging', '--json']);
  assert.equal(convOk.status, 0, convOk.stdout);
  rmSync(join(root, 'staging/dual_flow.json'));

  // Same-dimension mass unit "t" on a "kg" flow also passes
  const procTon = makeValidProcess();
  (procTon.processDataSet.exchanges.exchange[1] as Record<string, unknown>).unit = 't';
  writeFileSync(join(root, 'staging/proc.json'), JSON.stringify(procTon));
  assert.equal(runCli(root, ['validate', 'staging', '--json']).status, 0);

  // 3. Invalid CAS check digit fails schema format check
  const badCasFlow = makeElementaryFlow('00000000-0000-4000-8000-000000001088', 'Bad CAS gas');
  badCasFlow.flowDataSet.flowInformation.dataSetInformation.CASNumber = '000124-38-0';
  writeFileSync(join(root, 'bad_cas.json'), JSON.stringify(badCasFlow));
  const casRes = runCli(root, ['validate', 'bad_cas.json', '--json']);
  assert.equal(casRes.status, 1);
  assert.ok(JSON.parse(casRes.stdout).issues.some((i: { message: string }) => i.message.includes('cas-number')));

  // 4. Negative allocation fraction, duplicate co-product ref, and valid 3-way tolerance split
  const negAllocProc = makeValidProcess();
  (negAllocProc.processDataSet.exchanges.exchange[1] as Record<string, unknown>).allocations = {
    allocation: [
      { '@internalReferenceToCoProduct': '0', '@allocatedFraction': '-10' },
      { '@internalReferenceToCoProduct': '0', '@allocatedFraction': '110' },
    ],
  };
  writeFileSync(join(root, 'neg_alloc.json'), JSON.stringify(negAllocProc));
  const negAllocRes = runCli(root, ['validate', 'neg_alloc.json', '--json']);
  assert.equal(negAllocRes.status, 1);
  const negCodes = JSON.parse(negAllocRes.stdout).issues.map((i: { code: string }) => i.code);
  assert.ok(negCodes.includes('allocation-invalid-fraction'));
  assert.ok(negCodes.includes('allocation-duplicate-coproduct-ref'));

  // 5. Valid v1 manifest, valid v2 manifest with limited+limitations+exchange_anchors, and valid handoff statuses
  const evRel = 'evidence/verified_source.txt';
  writeFileSync(join(root, evRel), 'Primary verified plant log.\n');
  const evSha = createHash('sha256').update(readFileSync(join(root, evRel))).digest('hex');

  writeFileSync(
    join(root, 'manifest_v1.json'),
    JSON.stringify({
      schema: 'lci-bench.submission-manifest.v1',
      targets: [
        {
          target_id: 'T-V1',
          status: 'built',
          artifacts: [{ kind: 'process', uuid: PROCESS_NEW_ID, version: VER }],
        },
      ],
    }),
  );
  writeFileSync(
    join(root, 'handoff_tech_fail.json'),
    JSON.stringify({
      request_digest: 'b'.repeat(64),
      status: 'technical_failure',
      summary: 'Upstream document server returned 503.',
      friction: ['HTTP 503 during fetch'],
    }),
  );
  assert.equal(
    runCli(root, ['validate', 'staging/proc.json', '--manifest', 'manifest_v1.json', '--handoff', 'handoff_tech_fail.json', '--json']).status,
    0,
  );

  writeFileSync(
    join(root, 'manifest_v2.json'),
    JSON.stringify({
      schema: 'lci-bench.submission-manifest.v2',
      targets: [
        {
          target_id: 'T-V2',
          action: 'limited',
          limitations: ['Electricity mix uses regional average'],
          entity_keys: [`process/${PROCESS_NEW_ID}@${VER}`],
        },
      ],
      exchange_anchors: [
        {
          process_key: `process/${PROCESS_NEW_ID}@${VER}`,
          exchange_id: '1',
          source_uuid: SOURCE_ID,
          source_version: VER,
          source_relpath: evRel,
          source_sha256: evSha,
        },
      ],
    }),
  );
  writeFileSync(
    join(root, 'handoff_nopub.json'),
    JSON.stringify({
      request_digest: 'c'.repeat(64),
      status: 'no_public_data',
      summary: 'Exhaustive search found no public inventory.',
      friction: [],
      search_evidence: [{ source: 'OpenWeb', query: 'silicate kiln inventory', outcome: 'no matching data' }],
    }),
  );
  const v2Ok = runCli(root, [
    'validate',
    'staging/proc.json',
    '--manifest',
    'manifest_v2.json',
    '--handoff',
    'handoff_nopub.json',
    '--json',
  ]);
  assert.equal(v2Ok.status, 0, v2Ok.stdout);

  // 6. Binary response from research proxy (application/pdf)
  const pdfBytes = Buffer.from('%PDF-1.4\n% synthetic test pdf\n', 'utf8');
  const binServer = createServer((req, res) => {
    if (req.method === 'POST' && req.url === '/research/fetch') {
      res.writeHead(200, {
        'content-type': 'application/pdf',
        'content-disposition': 'attachment; filename="study_2026.pdf"',
      });
      res.end(pdfBytes);
      return;
    }
    res.writeHead(404);
    res.end();
  });
  await new Promise<void>((r) => binServer.listen(0, '127.0.0.1', () => r()));
  t.after(() => binServer.close());
  const port = (binServer.address() as AddressInfo).port;
  const binFetch = await runCliAsync(
    root,
    ['evidence', 'fetch', '--url', 'https://example.org/study.pdf', '--doc-id', 'EV-PDF-01', '--json'],
    { LCI_BENCH_RESEARCH_PROXY_URL: `http://127.0.0.1:${port}` },
  );
  assert.equal(binFetch.status, 0, binFetch.stdout || binFetch.stderr);
  const binData = JSON.parse(binFetch.stdout);
  assert.equal(binData.entry.file, 'evidence/fetched/study_2026.pdf');
  assert.equal(binData.entry.citation, 'page');
  assert.equal(binData.sha256, createHash('sha256').update(pdfBytes).digest('hex'));
  assert.equal(runCli(root, ['evidence', 'verify', '--json']).status, 0);
});

test('symlink invocation (lci-ws) and human-readable output across subcommands', (t) => {
  const root = makeWorkspace(t);
  const binDir = join(root, 'bin');
  mkdirSync(binDir, { recursive: true });
  const linkPath = join(binDir, 'lci-ws');
  symlinkSync(CLI_PATH, linkPath);

  // Invoke via symlink using node
  const helpViaLink = spawnSync(process.execPath, ['--no-warnings', linkPath, '--help'], {
    cwd: root,
    encoding: 'utf8',
    env: { ...process.env, LCI_BENCH_WORKSPACE: root },
  });
  assert.equal(helpViaLink.status, 0, helpViaLink.stderr);
  assert.match(helpViaLink.stdout, /lci-ws db diff/);
  assert.match(helpViaLink.stdout, /lci-ws evidence fetch/);

  // Human-readable output (no --json) across db, validate, stage, list-staged, commit, evidence
  assert.match(runCli(root, ['db', 'list', '--kind', 'process']).stdout, new RegExp(PROCESS_BASE_ID));
  assert.match(runCli(root, ['db', 'search', '--query', 'Silicate']).stdout, /Silicate/i);
  assert.match(
    runCli(root, ['db', 'trace-refs', '--kind', 'flow', '--uuid', FLOW_PRODUCT_ID, '--version', VER]).stdout,
    /Outgoing:/,
  );

  writeFileSync(join(root, 'cand.json'), JSON.stringify(makeValidProcess()));
  assert.match(runCli(root, ['stage', '--input', 'cand.json']).stdout, /Staged process\//);
  assert.match(runCli(root, ['list-staged']).stdout, new RegExp(PROCESS_NEW_ID));
  assert.match(runCli(root, ['db', 'diff']).stdout, /\[CREATED\]/);
  assert.match(runCli(root, ['validate', 'staging']).stdout, /Validation PASSED/);
  assert.match(runCli(root, ['commit']).stdout, /Committed 1 dataset/);

  writeFileSync(join(root, 'evidence/note.md'), '# Note\nMeasured energy: 5 MJ\n');
  assert.match(runCli(root, ['evidence', 'register', '--file', 'evidence/note.md', '--doc-id', 'EV-NOTE']).stdout, /Registered EV-NOTE/);
  assert.match(runCli(root, ['evidence', 'list']).stdout, /EV-NOTE/);
  assert.match(runCli(root, ['evidence', 'search', '--query', 'Measured energy']).stdout, /EV-NOTE/);
  assert.match(runCli(root, ['evidence', 'toc', '--doc-id', 'EV-NOTE']).stdout, /# Note/);
  assert.match(runCli(root, ['evidence', 'read-page', '--doc-id', 'EV-NOTE', '--page', '1']).stdout, /5 MJ/);
  assert.match(runCli(root, ['evidence', 'verify']).stdout, /Evidence registry OK/);
});

test('MAJOR #3: manifest validation 1:1 parity with Python schemas.py across validate and save-manifest', (t) => {
  const root = makeWorkspace(t);
  const evRel = 'evidence/parity_source.md';
  writeFileSync(join(root, evRel), '[Page 1]\nMeasured mass balance: 1.0 kg.\n');
  const evSha = createHash('sha256').update(readFileSync(join(root, evRel))).digest('hex');

  writeFileSync(join(root, 'staging/proc.json'), JSON.stringify(makeValidProcess()));

  const baseAnchor = {
    process_key: `process/${PROCESS_NEW_ID}@${VER}`,
    exchange_id: '0',
    source_uuid: SOURCE_ID,
    source_version: VER,
    source_relpath: evRel,
    source_sha256: evSha,
  };

  const baseManifest = {
    schema: 'lci-bench.submission-manifest.v2',
    targets: [
      {
        target_id: 'T-01',
        action: 'supply',
        reason: 'Measured primary inventory',
        limitations: [],
        entity_keys: [`process/${PROCESS_NEW_ID}@${VER}`],
        evidence_anchors: [{ doc_id: 'EV-01', pages: [1, 2] }],
        quantities: {
          primary_output: { value: 1.0, unit: 'kg' },
          energy_input: { value: '2.5', unit: 'MJ' },
        },
      },
    ],
    exchange_anchors: [baseAnchor],
  };

  // Positive control passes both save-manifest and validate (and integer exchange_id=0 also passes)
  const validManifestPath = join(root, 'm_valid.json');
  writeFileSync(validManifestPath, JSON.stringify({
    ...baseManifest,
    exchange_anchors: [{ ...baseAnchor, exchange_id: 0 }],
  }));
  const saveOk = runCli(root, ['save-manifest', '--input', 'm_valid.json', '--json']);
  assert.equal(saveOk.status, 0, saveOk.stdout || saveOk.stderr);
  const valOk = runCli(root, ['validate', 'staging', '--json']);
  assert.equal(valOk.status, 0, valOk.stdout || valOk.stderr);

  // Helper asserting BOTH validate --manifest and save-manifest reject a manifest with an expected code
  const assertManifestRejected = (name: string, doc: unknown, expectedCode: string) => {
    const file = `${name}.json`;
    writeFileSync(join(root, file), JSON.stringify(doc));
    const saveRes = runCli(root, ['save-manifest', '--input', file, '--json']);
    assert.equal(saveRes.status, 1, `save-manifest should reject ${name}: ${saveRes.stdout}`);
    assert.ok(
      JSON.parse(saveRes.stdout).issues.some((i: { code: string }) => i.code === expectedCode),
      `save-manifest ${name} expected ${expectedCode}, got ${saveRes.stdout}`,
    );
    const valRes = runCli(root, ['validate', 'staging/proc.json', '--manifest', file, '--json']);
    assert.equal(valRes.status, 1, `validate should reject ${name}: ${valRes.stdout}`);
    assert.ok(
      JSON.parse(valRes.stdout).issues.some((i: { code: string }) => i.code === expectedCode),
      `validate ${name} expected ${expectedCode}, got ${valRes.stdout}`,
    );
  };

  // Vector 1: Missing each mandatory field in exchange_anchors[]
  for (const field of ['process_key', 'exchange_id', 'source_uuid', 'source_version'] as const) {
    const partial = { ...baseAnchor } as Record<string, unknown>;
    delete partial[field];
    assertManifestRejected(
      `m_missing_${field}`,
      { ...baseManifest, exchange_anchors: [partial] },
      'manifest-invalid-exchange-anchor',
    );
  }
  const noRel = { ...baseAnchor } as Record<string, unknown>;
  delete noRel.source_relpath;
  assertManifestRejected('m_missing_relpath', { ...baseManifest, exchange_anchors: [noRel] }, 'evidence-file-missing');
  const noSha = { ...baseAnchor } as Record<string, unknown>;
  delete noSha.source_sha256;
  assertManifestRejected('m_missing_sha', { ...baseManifest, exchange_anchors: [noSha] }, 'evidence-invalid-sha256');

  // Vector 2: exchange_anchors[].process_key must start with process/ and exchange_id rejects negatives/floats/booleans
  assertManifestRejected(
    'm_non_process_key',
    { ...baseManifest, exchange_anchors: [{ ...baseAnchor, process_key: `flow/${FLOW_PRODUCT_ID}@${VER}` }] },
    'manifest-invalid-exchange-anchor',
  );
  for (const [label, badEid] of [
    ['neg', -1],
    ['float', 1.5],
    ['bool', true],
    ['empty', '   '],
  ] as const) {
    assertManifestRejected(
      `m_bad_eid_${label}`,
      { ...baseManifest, exchange_anchors: [{ ...baseAnchor, exchange_id: badEid }] },
      'manifest-invalid-exchange-anchor',
    );
  }

  // Vector 3: targets[].limitations type validated on ALL actions (e.g. supply)
  for (const [label, badLim] of [
    ['number', 42],
    ['object', { note: 'x' }],
    ['empty_item', ['valid', '   ']],
    ['num_item', [123]],
  ] as const) {
    assertManifestRejected(
      `m_bad_lim_${label}`,
      {
        ...baseManifest,
        targets: [{ ...baseManifest.targets[0], action: 'supply', limitations: badLim }],
      },
      'manifest-invalid-limitations',
    );
  }
  assertManifestRejected(
    'm_limited_empty_array',
    {
      ...baseManifest,
      targets: [{ ...baseManifest.targets[0], action: 'limited', limitations: [] }],
    },
    'manifest-missing-limitations',
  );

  // Vector 4: targets[].evidence_anchors[].pages must be a non-empty array of positive integers
  for (const [label, badPages] of [
    ['empty', []],
    ['zero', [0]],
    ['negative', [1, -2]],
    ['float', [1.5]],
    ['string_item', ['1']],
    ['not_array', '1-2'],
  ] as const) {
    assertManifestRejected(
      `m_bad_pages_${label}`,
      {
        ...baseManifest,
        targets: [{ ...baseManifest.targets[0], evidence_anchors: [{ doc_id: 'EV-01', pages: badPages }] }],
      },
      'manifest-invalid-evidence-anchor',
    );
  }

  // Vector 5: targets[].quantities must map non-empty field names to {value: finite number, unit: non-empty string}
  for (const [label, badQuantities] of [
    ['array', [{ value: 1, unit: 'kg' }]],
    ['empty_key', { '  ': { value: 1, unit: 'kg' } }],
    ['missing_value', { mass: { unit: 'kg' } }],
    ['bool_value', { mass: { value: true, unit: 'kg' } }],
    ['nan_str_value', { mass: { value: 'not-a-number', unit: 'kg' } }],
    ['empty_unit', { mass: { value: 1.0, unit: '  ' } }],
    ['missing_unit', { mass: { value: 1.0 } }],
  ] as const) {
    assertManifestRejected(
      `m_bad_quant_${label}`,
      {
        ...baseManifest,
        targets: [{ ...baseManifest.targets[0], quantities: badQuantities }],
      },
      'manifest-invalid-quantities',
    );
  }
});

test('MAJOR #4: immutable committed version protection and read-only categories in validate and commit', (t) => {
  const root = makeWorkspace(t);

  // 1. Modifying an existing committed (kind, uuid, version) without bumping version is rejected by BOTH validate and commit
  const modifiedBase = makeValidProcess({
    uuid: PROCESS_BASE_ID,
    version: VER,
    baseNameEn: 'Baseline silicate production',
    baseNameZh: '基准硅酸盐生产',
  });
  (modifiedBase.processDataSet.exchanges.exchange[1] as Record<string, unknown>).meanAmount = '9.99';
  (modifiedBase.processDataSet.exchanges.exchange[1] as Record<string, unknown>).resultingAmount = '9.99';
  writeFileSync(join(root, 'mod_base.json'), JSON.stringify(modifiedBase));

  // Single-file validate catches collision
  const valSingleCol = runCli(root, ['validate', 'mod_base.json', '--json']);
  assert.equal(valSingleCol.status, 1);
  assert.ok(
    JSON.parse(valSingleCol.stdout).issues.some((i: { code: string }) => i.code === 'committed-version-collision'),
    valSingleCol.stdout,
  );

  // Stage + validate staging catches collision
  assert.equal(runCli(root, ['stage', '--input', 'mod_base.json', '--json']).status, 0);
  const valStageCol = runCli(root, ['validate', 'staging', '--json']);
  assert.equal(valStageCol.status, 1);
  assert.ok(
    JSON.parse(valStageCol.stdout).issues.some((i: { code: string }) => i.code === 'committed-version-collision'),
    valStageCol.stdout,
  );

  // Commit catches COMMITTED_VERSION_COLLISION and leaves DB & staging untouched
  const commitCol = runCli(root, ['commit', '--json']);
  assert.equal(commitCol.status, 1);
  const commitColData = JSON.parse(commitCol.stdout);
  assert.equal(commitColData.ok, false);
  assert.equal(commitColData.committed, false);
  assert.equal(commitColData.code, 'COMMITTED_VERSION_COLLISION');
  const dbAfterCol = JSON.parse(
    runCli(root, ['db', 'get', '--kind', 'process', '--uuid', PROCESS_BASE_ID, '--version', VER, '--json']).stdout,
  );
  assert.equal(dbAfterCol.dataset.processDataSet.exchanges.exchange[1].meanAmount, '1.2');
  assert.equal(JSON.parse(runCli(root, ['list-staged', '--json']).stdout).count, 1);

  // 2. Identical canonical payload bytes for existing committed version are allowed (not a collision)
  rmSync(join(root, 'staging'), { recursive: true, force: true });
  mkdirSync(join(root, 'staging'), { recursive: true });
  const identicalBase = makeValidProcess({
    uuid: PROCESS_BASE_ID,
    version: VER,
    baseNameEn: 'Baseline silicate production',
    baseNameZh: '基准硅酸盐生产',
  });
  writeFileSync(join(root, 'same_base.json'), JSON.stringify(identicalBase));
  assert.equal(runCli(root, ['stage', '--input', 'same_base.json', '--json']).status, 0);
  const valIdentical = runCli(root, ['validate', 'staging', '--json']);
  assert.equal(valIdentical.status, 0, valIdentical.stdout);
  const commitIdentical = runCli(root, ['commit', '--json']);
  assert.equal(commitIdentical.status, 0, commitIdentical.stdout);

  // 3. Version-bumped revision passes BOTH validate and commit
  const bumpedBase = makeValidProcess({
    uuid: PROCESS_BASE_ID,
    version: VER_NEXT,
    baseNameEn: 'Baseline silicate production',
    baseNameZh: '基准硅酸盐生产',
  });
  (bumpedBase.processDataSet.exchanges.exchange[1] as Record<string, unknown>).meanAmount = '1.35';
  (bumpedBase.processDataSet.exchanges.exchange[1] as Record<string, unknown>).resultingAmount = '1.35';
  writeFileSync(join(root, 'bumped_base.json'), JSON.stringify(bumpedBase));
  assert.equal(runCli(root, ['stage', '--input', 'bumped_base.json', '--json']).status, 0);
  assert.equal(runCli(root, ['validate', 'staging', '--json']).status, 0);
  assert.equal(runCli(root, ['commit', '--json']).status, 0);

  // 4. Read-only categories rejected in validate (default unitgroups/flowproperties/lciamethods AND .bench_mode.json)
  const roUg = makeUnitGroup('00000000-0000-4000-8000-000000007771', 'Custom mass', [
    { id: '0', name: 'kg', meanValue: '1.0' },
  ]);
  writeFileSync(join(root, 'ro_ug.json'), JSON.stringify(roUg));
  assert.equal(runCli(root, ['stage', '--input', 'ro_ug.json', '--json']).status, 0);
  const valRoUg = runCli(root, ['validate', 'staging', '--json']);
  assert.equal(valRoUg.status, 1);
  assert.ok(
    JSON.parse(valRoUg.stdout).issues.some((i: { code: string }) => i.code === 'readonly-category-violation'),
    valRoUg.stdout,
  );
  rmSync(join(root, 'staging/unitgroups'), { recursive: true, force: true });

  // Custom readonly_categories in .bench_mode.json adds 'sources' while keeping base readonly categories protected
  writeFileSync(join(root, '.bench_mode.json'), JSON.stringify({ readonly_categories: ['sources'] }));
  const roSrc = makeSource('00000000-0000-4000-8000-000000002099', 'Blocked Source');
  writeFileSync(join(root, 'ro_src.json'), JSON.stringify(roSrc));
  assert.equal(runCli(root, ['stage', '--input', 'ro_src.json', '--json']).status, 0);
  const valRoSrc = runCli(root, ['validate', 'staging', '--json']);
  assert.equal(valRoSrc.status, 1);
  assert.ok(
    JSON.parse(valRoSrc.stdout).issues.some((i: { code: string }) => i.code === 'readonly-category-violation'),
    valRoSrc.stdout,
  );
  const commitRoSrc = runCli(root, ['commit', '--json']);
  assert.equal(commitRoSrc.status, 1);
  assert.equal(JSON.parse(commitRoSrc.stdout).code, 'readonly_category_violation');
  // Base unitgroup is STILL readonly even when .bench_mode.json only lists ['sources']
  const valRoUgStillBlocked = runCli(root, ['validate', 'ro_ug.json', '--json']);
  assert.equal(valRoUgStillBlocked.status, 1);
  assert.ok(
    JSON.parse(valRoUgStillBlocked.stdout).issues.some((i: { code: string }) => i.code === 'readonly-category-violation'),
  );
});

test('MAJOR #5: single-file validate <FILE> uses staging/ as read-only context and skips root manifest/handoff', (t) => {
  const root = makeWorkspace(t);

  // Stage a sibling new flow and new source
  const stagedFlowId = '00000000-0000-4000-8000-000000001077';
  const stagedSourceId = '00000000-0000-4000-8000-000000002077';
  writeFileSync(join(root, 'new_flow.json'), JSON.stringify(makeProductFlow(stagedFlowId, 'Staged catalyst', '催化剂')));
  writeFileSync(join(root, 'new_src.json'), JSON.stringify(makeSource(stagedSourceId, 'Staged Literature')));
  assert.equal(runCli(root, ['stage', '--input', 'new_flow.json', '--json']).status, 0);
  assert.equal(runCli(root, ['stage', '--input', 'new_src.json', '--json']).status, 0);

  // Also stage an unrelated broken JSON file in staging/ and deliberately invalid root manifest & handoff
  writeFileSync(join(root, 'staging/unrelated_broken.json'), '{ "broken": true }');
  writeFileSync(
    join(root, 'submission_manifest.json'),
    JSON.stringify({ schema: 'lci-bench.submission-manifest.v2', targets: [{ target_id: 'T1', action: 'limited' }] }),
  );
  writeFileSync(
    join(root, 'handoff.json'),
    JSON.stringify({ request_digest: 'bad', status: 'invalid', summary: '', friction: 'nope' }),
  );

  // Draft process referencing the sibling staged flow & staged source
  const draftProc = makeValidProcess({ uuid: PROCESS_NEW_ID, version: VER });
  draftProc.processDataSet.exchanges.exchange[1] = {
    '@dataSetInternalID': '1',
    referenceToFlowDataSet: gRef('flow data set', stagedFlowId, VER, 'Staged catalyst'),
    exchangeDirection: 'Input',
    meanAmount: '0.05',
    resultingAmount: '0.05',
    dataDerivationTypeStatus: 'Measured',
    unit: 'kg',
  };
  draftProc.processDataSet.modellingAndValidation.dataSourcesTreatmentAndRepresentativeness.referenceToDataSource = gRef(
    'source data set',
    stagedSourceId,
    VER,
    'Staged Literature',
  );
  writeFileSync(join(root, 'draft_proc.json'), JSON.stringify(draftProc));

  // Single-file validate resolves sibling staged datasets AND skips root manifest/handoff + unrelated broken staged file!
  const singleRes = runCli(root, ['validate', 'draft_proc.json', '--json']);
  assert.equal(singleRes.status, 0, singleRes.stdout || singleRes.stderr);
  const singleData = JSON.parse(singleRes.stdout);
  assert.equal(singleData.ok, true);
  assert.deepEqual(singleData.checked_files, ['draft_proc.json']);

  // Single-file validate also works directly on a staged file with sibling staged dependencies
  assert.equal(runCli(root, ['stage', '--input', 'draft_proc.json', '--json']).status, 0);
  const stagedProcRel = `staging/processes/${PROCESS_NEW_ID}_${VER}.json`;
  const singleStagedRes = runCli(root, ['validate', stagedProcRel, '--json']);
  assert.equal(singleStagedRes.status, 0, singleStagedRes.stdout || singleStagedRes.stderr);
  assert.deepEqual(JSON.parse(singleStagedRes.stdout).checked_files, [stagedProcRel]);

  // Single-file validate overlays a staged dataset with the same key (target wins over stale/broken staged copy)
  const badStagedProc = makeValidProcess({ uuid: PROCESS_NEW_ID, version: VER });
  (badStagedProc.processDataSet.exchanges.exchange[1] as Record<string, unknown>).unit = 'm3'; // bad unit in staging!
  writeFileSync(join(root, stagedProcRel), JSON.stringify(badStagedProc));
  const overlayRes = runCli(root, ['validate', 'draft_proc.json', '--json']);
  assert.equal(overlayRes.status, 0, overlayRes.stdout || overlayRes.stderr);
  // Restore valid staged proc for directory-mode check below
  assert.equal(runCli(root, ['stage', '--input', 'draft_proc.json', '--json']).status, 0);

  // Explicit --manifest or --handoff STILL validates them in single-file mode
  const explicitManifestRes = runCli(root, [
    'validate',
    'draft_proc.json',
    '--manifest',
    'submission_manifest.json',
    '--json',
  ]);
  assert.equal(explicitManifestRes.status, 1);
  const emData = JSON.parse(explicitManifestRes.stdout);
  assert.ok(emData.issues.some((i: { code: string }) => i.code === 'manifest-missing-limitations'));
  assert.ok(!emData.checked_files.includes('handoff.json'));

  const explicitHandoffRes = runCli(root, [
    'validate',
    'draft_proc.json',
    '--handoff',
    'handoff.json',
    '--json',
  ]);
  assert.equal(explicitHandoffRes.status, 1);
  const ehData = JSON.parse(explicitHandoffRes.stdout);
  assert.ok(ehData.issues.some((i: { code: string }) => i.code === 'handoff-invalid-request-digest'));
  assert.ok(!ehData.checked_files.includes('submission_manifest.json'));

  // Directory mode (validate staging) STILL auto-validates root submission_manifest.json and handoff.json
  rmSync(join(root, 'staging/unrelated_broken.json'));
  const dirRes = runCli(root, ['validate', 'staging', '--json']);
  assert.equal(dirRes.status, 1);
  const dirData = JSON.parse(dirRes.stdout);
  assert.ok(dirData.checked_files.includes('submission_manifest.json'));
  assert.ok(dirData.checked_files.includes('handoff.json'));
});

test('MINOR #9: @uri conflict, allocation Output direction check, handoff request_digest vs public_goal.json, and email preservation', (t) => {
  const root = makeWorkspace(t);

  // 1. @uri conflicts (UUID mismatch, version mismatch, category mismatch)
  const badUriUuid = makeValidProcess();
  (badUriUuid.processDataSet.exchanges.exchange[1] as Record<string, unknown>).referenceToFlowDataSet = {
    '@type': 'flow data set',
    '@refObjectId': FLOW_FEED_ID,
    '@version': VER,
    '@uri': `../flows/${FLOW_PRODUCT_ID}_${VER}.xml`, // UUID differs from FLOW_FEED_ID!
    'common:shortDescription': lang('Mismatched UUID URI'),
  };
  writeFileSync(join(root, 'bad_uri_uuid.json'), JSON.stringify(badUriUuid));
  const uriUuidRes = runCli(root, ['validate', 'bad_uri_uuid.json', '--json']);
  assert.equal(uriUuidRes.status, 1);
  assert.ok(
    JSON.parse(uriUuidRes.stdout).issues.some((i: { code: string }) => i.code === 'reference-uri-conflict'),
    uriUuidRes.stdout,
  );

  const badUriVer = makeValidProcess();
  (badUriVer.processDataSet.exchanges.exchange[1] as Record<string, unknown>).referenceToFlowDataSet = {
    '@type': 'flow data set',
    '@refObjectId': FLOW_FEED_ID,
    '@version': VER,
    '@uri': `../flows/${FLOW_FEED_ID}_99.99.999.xml`, // Version differs from VER!
    'common:shortDescription': lang('Mismatched version URI'),
  };
  writeFileSync(join(root, 'bad_uri_ver.json'), JSON.stringify(badUriVer));
  const uriVerRes = runCli(root, ['validate', 'bad_uri_ver.json', '--json']);
  assert.equal(uriVerRes.status, 1);
  assert.ok(
    JSON.parse(uriVerRes.stdout).issues.some((i: { code: string }) => i.code === 'reference-uri-conflict'),
    uriVerRes.stdout,
  );

  const badUriCat = makeValidProcess();
  (badUriCat.processDataSet.exchanges.exchange[1] as Record<string, unknown>).referenceToFlowDataSet = {
    '@type': 'flow data set',
    '@refObjectId': FLOW_FEED_ID,
    '@version': VER,
    '@uri': `../processes/${FLOW_FEED_ID}_${VER}.xml`, // Category differs from flows!
    'common:shortDescription': lang('Mismatched category URI'),
  };
  writeFileSync(join(root, 'bad_uri_cat.json'), JSON.stringify(badUriCat));
  const uriCatRes = runCli(root, ['validate', 'bad_uri_cat.json', '--json']);
  assert.equal(uriCatRes.status, 1);
  assert.ok(
    JSON.parse(uriCatRes.stdout).issues.some((i: { code: string }) => i.code === 'reference-uri-conflict'),
    uriCatRes.stdout,
  );

  // Consistent @uri passes
  const goodUri = makeValidProcess();
  (goodUri.processDataSet.exchanges.exchange[1] as Record<string, unknown>).referenceToFlowDataSet = {
    '@type': 'flow data set',
    '@refObjectId': FLOW_FEED_ID,
    '@version': VER,
    '@uri': `../flows/${FLOW_FEED_ID}_${VER}.xml`,
    'common:shortDescription': lang('Matching URI'),
  };
  writeFileSync(join(root, 'good_uri.json'), JSON.stringify(goodUri));
  assert.equal(runCli(root, ['validate', 'good_uri.json', '--json']).status, 0);

  // 2. Allocation pointing to an Input exchange ('1') fails with allocation-coproduct-not-output
  const allocInputProc = makeValidProcess();
  (allocInputProc.processDataSet.exchanges.exchange[2] as Record<string, unknown>).allocations = {
    allocation: [
      { '@internalReferenceToCoProduct': '0', '@allocatedFraction': '50' },
      { '@internalReferenceToCoProduct': '1', '@allocatedFraction': '50' }, // exchange '1' is Input!
    ],
  };
  writeFileSync(join(root, 'alloc_input.json'), JSON.stringify(allocInputProc));
  const allocInputRes = runCli(root, ['validate', 'alloc_input.json', '--json']);
  assert.equal(allocInputRes.status, 1);
  assert.ok(
    JSON.parse(allocInputRes.stdout).issues.some((i: { code: string }) => i.code === 'allocation-coproduct-not-output'),
    allocInputRes.stdout,
  );

  // 3. handoff.json request_digest verified against public_goal.json (commission.request_digest and top-level request_digest)
  const digestA = '1'.repeat(64);
  const digestB = '2'.repeat(64);
  writeFileSync(join(root, 'staging/proc.json'), JSON.stringify(makeValidProcess()));
  writeFileSync(join(root, 'public_goal.json'), JSON.stringify({ commission: { request_digest: digestA } }));
  writeFileSync(
    join(root, 'handoff.json'),
    JSON.stringify({ request_digest: digestB, status: 'ready', summary: 'Completed.', friction: [], no_change: false }),
  );
  const mismatchNested = runCli(root, ['validate', 'staging', '--json']);
  assert.equal(mismatchNested.status, 1);
  assert.ok(
    JSON.parse(mismatchNested.stdout).issues.some((i: { code: string }) => i.code === 'handoff-request-digest-mismatch'),
    mismatchNested.stdout,
  );

  // Exact match passes
  writeFileSync(
    join(root, 'handoff.json'),
    JSON.stringify({ request_digest: digestA, status: 'ready', summary: 'Completed.', friction: [], no_change: false }),
  );
  assert.equal(runCli(root, ['validate', 'staging', '--json']).status, 0);

  // Top-level request_digest in public_goal.json also checked
  writeFileSync(join(root, 'public_goal.json'), JSON.stringify({ request_digest: digestB }));
  const mismatchTop = runCli(root, ['validate', 'staging', '--json']);
  assert.equal(mismatchTop.status, 1);
  assert.ok(
    JSON.parse(mismatchTop.stdout).issues.some((i: { code: string }) => i.code === 'handoff-request-digest-mismatch'),
    mismatchTop.stdout,
  );

  // 4. Neutral doc and stage preserve contact email
  const docText = readFileSync(join(REPO, 'domain/neutral_docs/DATABASE_OBJECTS_AND_FIELDS.md'), 'utf8');
  const stripLine = docText.split('\n').find((line) => line.includes('No platform fields')) ?? '';
  assert.ok(stripLine.length > 0);
  assert.ok(!stripLine.includes('email'), `DATABASE_OBJECTS_AND_FIELDS.md should not list email as stripped: ${stripLine}`);

  const contactWithPlatform = {
    owner: 'strip-me',
    state_code: 100,
    ...makeContact('00000000-0000-4000-8000-000000003088', 'Email Contact'),
  };
  writeFileSync(join(root, 'contact_email.json'), JSON.stringify(contactWithPlatform));
  const stageContact = runCli(root, ['stage', '--input', 'contact_email.json', '--json']);
  assert.equal(stageContact.status, 0, stageContact.stderr);
  const stagedContactText = readFileSync(join(root, JSON.parse(stageContact.stdout).path), 'utf8');
  assert.ok(stagedContactText.includes('contact@example.org'), 'contact email must be preserved on stage');
  assert.ok(!stagedContactText.includes('strip-me'));
});

test('MINOR #12: evidence fetch error branches emit human-readable output without --json and valid JSON with --json', async (t) => {
  const root = makeWorkspace(t);

  // 1. research_proxy_unavailable: human vs --json
  const noProxyHuman = runCli(
    root,
    ['evidence', 'fetch', '--url', 'https://example.org/doc.pdf'],
    { LCI_BENCH_RESEARCH_PROXY_URL: undefined },
  );
  assert.equal(noProxyHuman.status, 1);
  assert.match(noProxyHuman.stdout, /Evidence fetch FAILED \[research_proxy_unavailable\]/);
  assert.ok(!noProxyHuman.stdout.trim().startsWith('{'), `Expected human text, got JSON: ${noProxyHuman.stdout}`);

  const noProxyJson = runCli(
    root,
    ['evidence', 'fetch', '--url', 'https://example.org/doc.pdf', '--json'],
    { LCI_BENCH_RESEARCH_PROXY_URL: undefined },
  );
  assert.equal(noProxyJson.status, 1);
  assert.equal(JSON.parse(noProxyJson.stdout).code, 'research_proxy_unavailable');

  // 2. Mock HTTP error responses (JSON 502 and plain-text 503): human vs --json
  const errServer = createServer((req, res) => {
    let body = '';
    req.on('data', (chunk) => {
      body += chunk;
    });
    req.on('end', () => {
      if (body.includes('json502')) {
        res.writeHead(502, { 'content-type': 'application/json' });
        res.end(JSON.stringify({ ok: false, code: 'upstream_timeout', message: 'Upstream timed out' }));
      } else {
        res.writeHead(503, { 'content-type': 'text/plain' });
        res.end('Service Temporarily Unavailable');
      }
    });
  });
  await new Promise<void>((r) => errServer.listen(0, '127.0.0.1', () => r()));
  t.after(() => errServer.close());
  const port = (errServer.address() as AddressInfo).port;
  const proxyEnv = { LCI_BENCH_RESEARCH_PROXY_URL: `http://127.0.0.1:${port}` };

  const http502Human = await runCliAsync(
    root,
    ['evidence', 'fetch', '--url', 'https://example.org/json502'],
    proxyEnv,
  );
  assert.equal(http502Human.status, 1);
  assert.match(http502Human.stdout, /Evidence fetch FAILED \[upstream_timeout\] \(HTTP 502\): Upstream timed out/);
  assert.ok(!http502Human.stdout.trim().startsWith('{'));

  const http502Json = await runCliAsync(
    root,
    ['evidence', 'fetch', '--url', 'https://example.org/json502', '--json'],
    proxyEnv,
  );
  assert.equal(http502Json.status, 1);
  const d502 = JSON.parse(http502Json.stdout);
  assert.equal(d502.ok, false);
  assert.equal(d502.code, 'upstream_timeout');
  assert.equal(d502.status, 502);

  const http503Human = await runCliAsync(
    root,
    ['evidence', 'fetch', '--url', 'https://example.org/text503'],
    proxyEnv,
  );
  assert.equal(http503Human.status, 1);
  assert.match(http503Human.stdout, /Evidence fetch FAILED \[research_fetch_failed\] \(HTTP 503\): Service Temporarily Unavailable/);
  assert.ok(!http503Human.stdout.trim().startsWith('{'));

  const http503Json = await runCliAsync(
    root,
    ['evidence', 'fetch', '--url', 'https://example.org/text503', '--json'],
    proxyEnv,
  );
  assert.equal(http503Json.status, 1);
  const d503 = JSON.parse(http503Json.stdout);
  assert.equal(d503.ok, false);
  assert.equal(d503.code, 'research_fetch_failed');
  assert.equal(d503.status, 503);
});

test('Layer 2 purity: zero Python, zero Layer 3 / .control / SDK imports in tools/workspace/', () => {
  const wsDir = join(REPO, 'tools/workspace/src');
  const files = ['cli.ts', 'types.ts', 'db.ts', 'schema_validator.ts', 'validate.ts', 'stage.ts', 'commit.ts', 'evidence.ts'];
  for (const name of files) {
    const content = readFileSync(join(wsDir, name), 'utf8');
    assert.ok(!content.includes('@tiangong-lca/'), `${name} must not import @tiangong-lca packages`);
    assert.ok(!content.includes('tools/ts'), `${name} must not import from tools/ts`);
    assert.ok(!content.includes('.control'), `${name} must not reference .control`);
    assert.ok(!content.includes('flow-guardrails'), `${name} must not reference flow-guardrails`);
    assert.ok(!content.includes('ef31'), `${name} must not reference ef31`);
    assert.ok(!content.includes('child_process'), `${name} must not spawn subprocesses`);
  }
});
