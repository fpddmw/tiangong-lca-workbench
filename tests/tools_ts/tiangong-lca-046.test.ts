import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { chmodSync, existsSync, mkdirSync, readFileSync, realpathSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { test } from 'node:test';
import * as flowSdkAdapter from '../../tools/ts/src/tidas-flow-sdk.mjs';
import { cli, emission, fixture, processFixture, processId, product, version } from './fixtures.ts';

const repo = resolve(import.meta.dirname, '../..');
const shimPath = join(repo, 'tools/ts/src/bench-lca-shim.ts');

const CONTACT_ID = 'f4b4c314-8c4c-4c83-968f-5b3c7724f6a8';
const CONTACT_VER = '01.00.001';
const FMT_SRC_ID = 'a97a0155-0234-4b87-b4ce-a45da52f2a40';
const FMT_SRC_VER = '03.00.003';
const COMP_SRC_ID = 'd92a1a12-2545-49e2-a585-55c259997756';
const COMP_SRC_VER = '20.20.002';
const FP_MASS_ID = '93a60a56-a3c8-11da-a746-0800200b9a66';
const FP_MASS_VER = '03.00.003';
const UG_MASS_ID = '93a60a57-a4c8-11da-a746-0800200c9a66';
const UG_MASS_VER = '03.00.003';

function find046Entry(): string {
  const candidates = [
    process.env.LCI_BENCH_TIANGONG_CLI_ENTRY,
    resolve(repo, '.toolchain/cli/0.4.6/node_modules/@tiangong-lca/cli/bin/tiangong-lca.js'),
    resolve(repo, '../tiangong-lca-workbench/.toolchain/cli/0.4.6/node_modules/@tiangong-lca/cli/bin/tiangong-lca.js'),
    resolve(repo, '../tiangong-lca-workbench/.toolchain/package-tools/cli-0.4.6/node_modules/@tiangong-lca/cli/bin/tiangong-lca.js'),
  ];
  const found = candidates.find((p): p is string => Boolean(p && existsSync(p)));
  assert.ok(found, 'Expected offline @tiangong-lca/cli@0.4.6 installation');
  return found;
}

function lca(root: string, args: string[], extraEnv: Record<string, string | undefined> = {}) {
  const env: Record<string, string> = {};
  for (const [k, v] of Object.entries({ ...process.env, LCI_BENCH_WORKSPACE: root, ...extraEnv })) {
    if (v !== undefined) env[k] = v;
  }
  delete env.LCI_BENCH_COMMAND_QUEUE;
  return spawnSync(process.execPath, ['--no-warnings', shimPath, ...args], {
    cwd: root,
    encoding: 'utf8',
    env,
    timeout: 30_000,
  });
}

function buildCanonicalFlow(uuid: string, en: string, zh: string) {
  const { sdk, sdkRoot } = flowSdkAdapter.loadSdk(find046Entry());
  return flowSdkAdapter.buildFlowFromSpec(sdk, sdkRoot, {
    uuid,
    flow_type: 'Product flow',
    cpc_code: '3549',
    ref_unit: 'kg',
    base_name: { en, zh },
    treatment_standards_routes: { en: 'Industrial grade', zh: '工业级' },
    mix_and_location_types: { en: 'Production mix, at plant', zh: '生产混合，厂址' },
    general_comment: { en: 'Synthetic flow for 0.4.6 regression test.', zh: '用于0.4.6回归测试的合成流。' },
  });
}

function seedStandardReferences(root: string) {
  const db = new DatabaseSync(join(root, 'db/lci_store.sqlite'));
  const upsert = (kind: string, id: string, ver: string, data: object, en = '', zh = '') => {
    const key = `${kind}/${id}@${ver}`;
    db.prepare('INSERT OR REPLACE INTO entities VALUES(?,?,?,?,?,?,?,?)').run(key, kind, id, ver, en, zh, '', '[]');
    db.prepare('INSERT OR REPLACE INTO payloads VALUES(?,?,?,?,?)').run(key, kind, id, ver, JSON.stringify(data));
    db.prepare('INSERT INTO entities_fts VALUES(?,?,?)').run(key, en, zh);
  };
  upsert(
    'unitgroup',
    UG_MASS_ID,
    UG_MASS_VER,
    {
      unitGroupDataSet: {
        unitGroupInformation: {
          dataSetInformation: {
            'common:UUID': UG_MASS_ID,
            'common:name': [{ '@xml:lang': 'en', '#text': 'Units of mass' }, { '@xml:lang': 'zh', '#text': '质量单位组' }],
          },
          quantitativeReference: { referenceToReferenceUnit: '0' },
        },
        units: { unit: [{ '@dataSetInternalID': '0', name: 'kg', meanValue: '1' }] },
        administrativeInformation: { publicationAndOwnership: { 'common:dataSetVersion': UG_MASS_VER } },
      },
    },
    'Units of mass',
    '质量单位组',
  );
  upsert(
    'flowproperty',
    FP_MASS_ID,
    FP_MASS_VER,
    {
      flowPropertyDataSet: {
        flowPropertiesInformation: {
          dataSetInformation: {
            'common:UUID': FP_MASS_ID,
            'common:name': [{ '@xml:lang': 'en', '#text': 'Mass' }, { '@xml:lang': 'zh', '#text': '质量' }],
          },
          quantitativeReference: {
            referenceToReferenceUnitGroup: {
              '@type': 'unit group data set',
              '@refObjectId': UG_MASS_ID,
              '@version': UG_MASS_VER,
            },
          },
        },
        administrativeInformation: { publicationAndOwnership: { 'common:dataSetVersion': FP_MASS_VER } },
      },
    },
    'Mass',
    '质量',
  );
  upsert(
    'contact',
    CONTACT_ID,
    CONTACT_VER,
    {
      contactDataSet: {
        contactInformation: {
          dataSetInformation: {
            'common:UUID': CONTACT_ID,
            'common:shortName': [{ '@xml:lang': 'en', '#text': 'Tiangong' }, { '@xml:lang': 'zh', '#text': '天工' }],
          },
        },
        administrativeInformation: { publicationAndOwnership: { 'common:dataSetVersion': CONTACT_VER } },
      },
    },
    'Tiangong',
    '天工',
  );
  upsert(
    'source',
    FMT_SRC_ID,
    FMT_SRC_VER,
    {
      sourceDataSet: {
        sourceInformation: {
          dataSetInformation: {
            'common:UUID': FMT_SRC_ID,
            'common:shortName': [{ '@xml:lang': 'en', '#text': 'ILCD format' }, { '@xml:lang': 'zh', '#text': 'ILCD格式' }],
          },
        },
        administrativeInformation: { publicationAndOwnership: { 'common:dataSetVersion': FMT_SRC_VER } },
      },
    },
    'ILCD format',
    'ILCD格式',
  );
  upsert(
    'source',
    COMP_SRC_ID,
    COMP_SRC_VER,
    {
      sourceDataSet: {
        sourceInformation: {
          dataSetInformation: {
            'common:UUID': COMP_SRC_ID,
            'common:shortName': [
              { '@xml:lang': 'en', '#text': 'ILCD Data Network - Entry-level' },
              { '@xml:lang': 'zh', '#text': 'ILCD 数据网络入门级合规系统' },
            ],
          },
        },
        administrativeInformation: { publicationAndOwnership: { 'common:dataSetVersion': COMP_SRC_VER } },
      },
    },
    'ILCD Data Network - Entry-level',
    'ILCD 数据网络入门级合规系统',
  );
  db.close();
}

function buildValidProcess(opts: {
  uuid: string;
  qrefs: string[];
  exchanges: object[];
  sourceRef?: object;
  includeCommissioner?: boolean;
}) {
  const contactRef = {
    '@type': 'contact data set',
    '@refObjectId': CONTACT_ID,
    '@version': CONTACT_VER,
    '@uri': `../contacts/${CONTACT_ID}_${CONTACT_VER}.xml`,
    'common:shortDescription': [{ '@xml:lang': 'en', '#text': 'Tiangong' }, { '@xml:lang': 'zh', '#text': '天工' }],
  };
  const fmtRef = {
    '@type': 'source data set',
    '@refObjectId': FMT_SRC_ID,
    '@version': FMT_SRC_VER,
    '@uri': `../sources/${FMT_SRC_ID}_${FMT_SRC_VER}.xml`,
    'common:shortDescription': [{ '@xml:lang': 'en', '#text': 'ILCD format' }, { '@xml:lang': 'zh', '#text': 'ILCD格式' }],
  };
  const compRef = {
    '@type': 'source data set',
    '@refObjectId': COMP_SRC_ID,
    '@version': COMP_SRC_VER,
    '@uri': `../sources/${COMP_SRC_ID}_${COMP_SRC_VER}.xml`,
    'common:shortDescription': [
      { '@xml:lang': 'en', '#text': 'ILCD Data Network - Entry-level' },
      { '@xml:lang': 'zh', '#text': 'ILCD 数据网络入门级合规系统' },
    ],
  };
  const commissionerAndGoal: Record<string, unknown> = {
    'common:intendedApplications': [{ '@xml:lang': 'en', '#text': 'Benchmark test.' }, { '@xml:lang': 'zh', '#text': '基准测试。' }],
  };
  if (opts.includeCommissioner !== false) {
    commissionerAndGoal['common:referenceToCommissioner'] = contactRef;
  }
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
          'common:UUID': opts.uuid,
          name: {
            baseName: [{ '@xml:lang': 'en', '#text': 'Synthetic chemical synthesis' }, { '@xml:lang': 'zh', '#text': '合成化工工艺' }],
            treatmentStandardsRoutes: [{ '@xml:lang': 'en', '#text': 'Continuous route' }, { '@xml:lang': 'zh', '#text': '连续工艺路线' }],
            mixAndLocationTypes: [{ '@xml:lang': 'en', '#text': 'Production mix, at plant' }, { '@xml:lang': 'zh', '#text': '生产混合，厂址' }],
            functionalUnitFlowProperties: [{ '@xml:lang': 'en', '#text': '1 kg' }, { '@xml:lang': 'zh', '#text': '1千克' }],
          },
          classificationInformation: {
            'common:classification': {
              'common:class': [{ '@level': '0', '@classId': 'C', '#text': 'Manufacturing' }],
            },
          },
          'common:generalComment': [
            { '@xml:lang': 'en', '#text': 'Derived from synthetic engineering balance.' },
            { '@xml:lang': 'zh', '#text': '依据工程物料平衡推导。' },
          ],
        },
        quantitativeReference: {
          '@type': 'Reference flow(s)',
          referenceToReferenceFlow: opts.qrefs.length === 1 ? opts.qrefs[0] : opts.qrefs,
        },
        time: { 'common:referenceYear': 2024, 'common:dataSetValidUntil': 2028 },
        geography: { locationOfOperationSupplyOrProduction: { '@location': 'CN' } },
        technology: {
          technologyDescriptionAndIncludedProcesses: [
            { '@xml:lang': 'en', '#text': 'Continuous reactor.' },
            { '@xml:lang': 'zh', '#text': '连续反应器。' },
          ],
        },
      },
      modellingAndValidation: {
        LCIMethodAndAllocation: {
          typeOfDataSet: 'Unit process, black box',
          LCIMethodPrinciple: 'Attributional',
          LCIMethodApproaches: ['Allocation - mass'],
        },
        dataSourcesTreatmentAndRepresentativeness: {
          dataCutOffAndCompletenessPrinciples: [{ '@xml:lang': 'en', '#text': 'Cut-off < 1%.' }, { '@xml:lang': 'zh', '#text': '截断<1%。' }],
          dataSelectionAndCombinationPrinciples: [{ '@xml:lang': 'en', '#text': 'Measured.' }, { '@xml:lang': 'zh', '#text': '实测。' }],
          dataTreatmentAndExtrapolationsPrinciples: [{ '@xml:lang': 'en', '#text': 'Direct.' }, { '@xml:lang': 'zh', '#text': '直接。' }],
          referenceToDataSource: opts.sourceRef ?? fmtRef,
          annualSupplyOrProductionVolume: [{ '@xml:lang': 'en', '#text': '1000 kg/year' }, { '@xml:lang': 'zh', '#text': '1000 kg/年' }],
        },
        validation: {
          review: {
            '@type': 'Dependent internal review',
            'common:scope': { '@name': 'Raw data', 'common:method': { '@name': 'Validation of data sources' } },
            'common:reviewDetails': [{ '@xml:lang': 'en', '#text': 'Mass balance verified.' }, { '@xml:lang': 'zh', '#text': '物料平衡核查通过。' }],
            'common:referenceToNameOfReviewerAndInstitution': contactRef,
          },
        },
        complianceDeclarations: {
          compliance: {
            'common:referenceToComplianceSystem': compRef,
            'common:approvalOfOverallCompliance': 'Fully compliant',
            'common:nomenclatureCompliance': 'Fully compliant',
            'common:methodologicalCompliance': 'Fully compliant',
            'common:reviewCompliance': 'Fully compliant',
            'common:documentationCompliance': 'Fully compliant',
            'common:qualityCompliance': 'Fully compliant',
          },
        },
      },
      administrativeInformation: {
        'common:commissionerAndGoal': commissionerAndGoal,
        dataGenerator: { 'common:referenceToPersonOrEntityGeneratingTheDataSet': contactRef },
        dataEntryBy: {
          'common:timeStamp': '2026-12-13T00:00:00Z',
          'common:referenceToDataSetFormat': fmtRef,
          'common:referenceToPersonOrEntityEnteringTheData': contactRef,
        },
        publicationAndOwnership: {
          'common:dataSetVersion': version,
          'common:permanentDataSetURI': `https://lcdn.tiangong.earth/datasetdetail/process.xhtml?uuid=${opts.uuid}&version=${version}`,
          'common:referenceToOwnershipOfDataSet': contactRef,
          'common:copyright': 'false',
          'common:licenseType': 'Free of charge for all users and uses',
        },
      },
      exchanges: { exchange: opts.exchanges },
    },
  };
}

test('pure-TS tiangong-lca reports 0.4.6 and @tiangong-lca/tidas-sdk@0.9.0 with zero Python spawned', t => {
  const shimSource = readFileSync(shimPath, 'utf8');
  const cowSource = readFileSync(join(repo, 'tools/ts/src/lca-cow.ts'), 'utf8');
  for (const [label, src] of [['bench-lca-shim.ts', shimSource], ['lca-cow.ts', cowSource]]) {
    assert.ok(!src.includes('lci_bench.cli_tools'), `${label} must not reference lci_bench.cli_tools`);
    assert.ok(!src.includes('python3'), `${label} must not invoke python3`);
    assert.ok(!src.includes('.venv/bin/python'), `${label} must not invoke .venv/bin/python`);
  }

  const root = fixture(t);
  const trapBin = join(root, 'trap-bin');
  mkdirSync(trapBin);
  for (const binName of ['python', 'python3']) {
    const trap = join(trapBin, binName);
    writeFileSync(trap, '#!/bin/sh\necho PYTHON_WAS_INVOKED >&2\nexit 99\n');
    chmodSync(trap, 0o755);
  }
  const trapEnv = { PATH: `${trapBin}:/usr/bin:/bin` };

  const desc = lca(root, ['runtime', 'describe', '--json'], trapEnv);
  assert.equal(desc.status, 0, desc.stderr || desc.stdout);
  assert.ok(!desc.stderr.includes('PYTHON_WAS_INVOKED'));
  const descDoc = JSON.parse(desc.stdout);
  assert.equal(descDoc.package.name, '@tiangong-lca/cli');
  assert.equal(descDoc.package.version, '0.4.6');

  const pkg = JSON.parse(readFileSync(join(dirname(find046Entry()), '../package.json'), 'utf8'));
  assert.equal(pkg.dependencies['@tiangong-lca/tidas-sdk'], '0.9.0');

  const ver = lca(root, ['--version'], trapEnv);
  assert.equal(ver.status, 0, ver.stderr);
  assert.equal(ver.stdout.trim(), '0.4.6');

  const auth = lca(root, ['auth', 'status', '--json'], trapEnv);
  assert.equal(auth.status, 0, auth.stderr);
  assert.deepEqual(JSON.parse(auth.stdout), { data: { status: 'offline', backend: 'local-cow' } });
});

test('remote mutation redlines and offline scope guards fail closed', t => {
  const root = fixture(t);
  const mutationCases = [
    ['dataset', 'process', 'create', '--json'],
    ['dataset', 'process', 'save', '--json'],
    ['dataset', 'process', 'publish', '--json'],
    ['dataset', 'process', 'delete', '--json'],
    ['dataset', 'flow', 'create', '--dry-run', '--json'],
    ['dataset', 'model', 'result-group', '--json'],
    ['review', 'submit', '--json'],
    ['review', 'resubmit', '--json'],
    ['auth', 'login', '--json'],
    ['dataset', 'flow', 'search', '--query', 'water', '--api-base-url', 'https://evil.invalid'],
    ['dataset', 'flow', 'search', '--query', 'water', '--supabase-url=https://evil.invalid'],
  ];
  for (const args of mutationCases) {
    const res = lca(root, args);
    assert.equal(res.status, 1, `Expected block for ${args.join(' ')}`);
    const err = JSON.parse(res.stderr);
    assert.equal(err.error.code, 'MUTATION_DISABLED', `Wrong error code for ${args.join(' ')}: ${res.stderr}`);
  }

  const offlineCases = [
    ['dataset', 'flow', 'search', '--query', 'water', '--scope', 'current-user'],
    ['dataset', 'flow', 'list', '--owner', 'someone'],
    ['dataset', 'flow', 'statistics', '--group-by', 'owner'],
    ['study', 'report', 'create'],
  ];
  for (const args of offlineCases) {
    const res = lca(root, args);
    assert.equal(res.status, 1, `Expected offline block for ${args.join(' ')}`);
    const err = JSON.parse(res.stderr);
    assert.equal(err.error.code, 'OFFLINE_UNAVAILABLE', `Wrong error code for ${args.join(' ')}: ${res.stderr}`);
  }
});

test('CoW SQLite dataset ops, baseline stateCode, --output/--force, corpus search and process diff', t => {
  const root = fixture(t);
  const db = new DatabaseSync(join(root, 'db/lci_store.sqlite'));
  db.exec('ALTER TABLE entities ADD COLUMN payload_sha256 TEXT;');
  db.prepare('UPDATE entities SET payload_sha256 = ? WHERE key = ?').run('sha-prod', `flow/${product}@${version}`);
  db.prepare('UPDATE entities SET payload_sha256 = ? WHERE key = ?').run('sha-emit-new', `flow/${emission}@${version}`);
  db.close();

  const baseline = join(root, 'baseline.sqlite');
  const bdb = new DatabaseSync(baseline);
  bdb.exec('CREATE TABLE entities(key TEXT PRIMARY KEY, payload_sha256 TEXT) WITHOUT ROWID;');
  bdb.prepare('INSERT INTO entities VALUES(?,?)').run(`flow/${product}@${version}`, 'sha-prod');
  bdb.close();

  const baseEnv = { LCI_BENCH_BASELINE_INDEX: baseline };
  const pubSearch = lca(root, ['dataset', 'flow', 'search', '--query', 'Water', '--scope', 'public', '--json'], baseEnv);
  assert.equal(pubSearch.status, 0, pubSearch.stderr);
  const pubRows = JSON.parse(pubSearch.stdout).data;
  assert.equal(pubRows.length, 1);
  assert.equal(pubRows[0].uuid, product);
  assert.equal(pubRows[0].stateCode, 100);

  const stageZero = lca(root, ['dataset', 'flow', 'list', '--state', '0', '--json'], baseEnv);
  assert.equal(stageZero.status, 0, stageZero.stderr);
  assert.ok(JSON.parse(stageZero.stdout).data.some((r: { uuid: string; stateCode: number }) => r.uuid === emission && r.stateCode === 0));

  const got = lca(root, ['dataset', 'flow', 'get', '--uuid', product, '--version', version, '--json'], baseEnv);
  assert.equal(got.status, 0, got.stderr);
  assert.equal(JSON.parse(got.stdout).metadata.stateCode, 100);

  const stats = lca(root, ['dataset', 'flow', 'statistics', '--group-by', 'state', '--json'], baseEnv);
  assert.equal(stats.status, 0, stats.stderr);
  const statsData = JSON.parse(stats.stdout).data;
  assert.equal(statsData.groups['100'], 1);
  assert.equal(statsData.groups['0'], 1);

  const outRel = 'staging/flow-export.json';
  const firstWrite = lca(root, ['dataset', 'flow', 'get', '--uuid', product, '--version', version, '--output', outRel], baseEnv);
  assert.equal(firstWrite.status, 0, firstWrite.stderr);
  assert.ok(existsSync(join(root, outRel)));
  const blockedOverwrite = lca(root, ['dataset', 'flow', 'get', '--uuid', product, '--version', version, '--output', outRel], baseEnv);
  assert.equal(blockedOverwrite.status, 1);
  assert.match(blockedOverwrite.stderr, /--force/);
  const forcedOverwrite = lca(root, ['dataset', 'flow', 'get', '--uuid', product, '--version', version, '--output', outRel, '--force'], baseEnv);
  assert.equal(forcedOverwrite.status, 0, forcedOverwrite.stderr);
  const badOut = lca(root, ['dataset', 'flow', 'get', '--uuid', product, '--version', version, '--output', 'escape.json'], baseEnv);
  assert.equal(badOut.status, 1);

  const corpusRes = lca(root, ['corpus', 'search', '--query', 'Water', '--limit', '5', '--json']);
  assert.equal(corpusRes.status, 0, corpusRes.stderr);
  assert.equal(JSON.parse(corpusRes.stdout).data[0].doc_id, 'DOC-001');

  const p1 = processFixture('kg');
  const p2 = processFixture('MJ');
  const beforePath = join(root, 'staging/p1.json');
  const afterPath = join(root, 'staging/p2.json');
  writeFileSync(beforePath, JSON.stringify(p1));
  writeFileSync(afterPath, JSON.stringify(p2));
  const diffRes = lca(root, ['dataset', 'process', 'diff', '--before', beforePath, '--after', afterPath, '--json']);
  assert.equal(diffRes.status, 0, diffRes.stderr);
  const diffData = JSON.parse(diffRes.stdout).data;
  assert.equal(diffData.identical, false);
  assert.ok(diffData.changes.some((c: { op: string; path: string }) => c.op === 'replace' && c.path.endsWith('/exchanges/exchange')));

  // Diff via {before, after} JSON comparison request (skill contract) and against DB baseline.
  const cmpPath = join(root, 'staging/compare.json');
  writeFileSync(cmpPath, JSON.stringify({ before: p1, after: p1 }));
  const sameDiff = lca(root, ['dataset', 'process', 'diff', '--input', cmpPath, '--json']);
  assert.equal(sameDiff.status, 0, sameDiff.stderr);
  assert.equal(JSON.parse(sameDiff.stdout).data.identical, true);

  const db2 = new DatabaseSync(join(root, 'db/lci_store.sqlite'));
  db2.prepare('INSERT INTO entities VALUES(?,?,?,?,?,?,?,?,?)').run(`process/${processId}@${version}`, 'process', processId, version, 'Test', '测试', 'CN', '[]', 'sha-proc');
  db2.prepare('INSERT INTO payloads VALUES(?,?,?,?,?)').run(`process/${processId}@${version}`, 'process', processId, version, JSON.stringify(p1));
  db2.close();
  const vsDbDiff = lca(root, ['dataset', 'process', 'diff', '--input', afterPath, '--json']);
  assert.equal(vsDbDiff.status, 0, vsDbDiff.stderr);
  assert.equal(JSON.parse(vsDbDiff.stdout).data.identical, false);

  // Contract read via mounted 0.4.6.
  const contractRes = lca(root, ['dataset', 'flow', 'contract', '--include', 'schema', '--json']);
  assert.equal(contractRes.status, 0, contractRes.stderr);
  assert.equal(JSON.parse(contractRes.stdout).outcome, 'contract_read');
});

test('0.4.6 catches CLI #425, process_commissioner_missing, passes multi-product allocations (PIT-002), and merges staged Flow/Source (PIT-004)', t => {
  const root = fixture(t);
  seedStandardReferences(root);

  const f1Id = '11111111-1111-4111-8111-111111111101';
  const f2Id = '11111111-1111-4111-8111-111111111102';
  const fInId = '11111111-1111-4111-8111-111111111103';
  const newSourceId = '33333333-3333-4333-8333-333333333301';

  const f1 = buildCanonicalFlow(f1Id, 'Product A', '产品A');
  const f2 = buildCanonicalFlow(f2Id, 'Product B', '产品B');
  const fIn = buildCanonicalFlow(fInId, 'Feedstock X', '原料X');
  const newSource = {
    sourceDataSet: {
      sourceInformation: {
        dataSetInformation: {
          'common:UUID': newSourceId,
          'common:shortName': [{ '@xml:lang': 'en', '#text': 'Plant report' }, { '@xml:lang': 'zh', '#text': '工厂报告' }],
        },
      },
      administrativeInformation: { publicationAndOwnership: { 'common:dataSetVersion': version } },
    },
  };

  // Stage flows + source in staging/ WITHOUT committing them to db/lci_store.sqlite (PIT-004!).
  writeFileSync(join(root, 'staging/flow_a.json'), JSON.stringify(f1));
  writeFileSync(join(root, 'staging/flow_b.json'), JSON.stringify(f2));
  writeFileSync(join(root, 'staging/flow_in.json'), JSON.stringify(fIn));
  writeFileSync(join(root, 'staging/source_new.json'), JSON.stringify(newSource));

  const mkExchanges = (inputResulting = '1.0', allocA = '60', allocB = '40') => [
    {
      '@dataSetInternalID': '0',
      exchangeDirection: 'Output',
      meanAmount: '0.6',
      resultingAmount: '0.6',
      dataDerivationTypeStatus: 'Measured',
      referenceToFlowDataSet: {
        '@type': 'flow data set',
        '@refObjectId': f1Id,
        '@version': version,
        '@uri': `../flows/${f1Id}_${version}.xml`,
        'common:shortDescription': [
          { '@xml:lang': 'en', '#text': 'Product A; Industrial grade; Production mix, at plant' },
          { '@xml:lang': 'zh', '#text': '产品A; 工业级; 生产混合，厂址' },
        ],
      },
    },
    {
      '@dataSetInternalID': '1',
      exchangeDirection: 'Output',
      meanAmount: '0.4',
      resultingAmount: '0.4',
      dataDerivationTypeStatus: 'Measured',
      referenceToFlowDataSet: {
        '@type': 'flow data set',
        '@refObjectId': f2Id,
        '@version': version,
        '@uri': `../flows/${f2Id}_${version}.xml`,
        'common:shortDescription': [
          { '@xml:lang': 'en', '#text': 'Product B; Industrial grade; Production mix, at plant' },
          { '@xml:lang': 'zh', '#text': '产品B; 工业级; 生产混合，厂址' },
        ],
      },
    },
    {
      '@dataSetInternalID': '2',
      exchangeDirection: 'Input',
      meanAmount: '1.0',
      resultingAmount: inputResulting,
      dataDerivationTypeStatus: 'Measured',
      allocations: {
        allocation: [
          { '@internalReferenceToCoProduct': '0', '@allocatedFraction': allocA },
          { '@internalReferenceToCoProduct': '1', '@allocatedFraction': allocB },
        ],
      },
      referenceToFlowDataSet: {
        '@type': 'flow data set',
        '@refObjectId': fInId,
        '@version': version,
        '@uri': `../flows/${fInId}_${version}.xml`,
        'common:shortDescription': [
          { '@xml:lang': 'en', '#text': 'Feedstock X; Industrial grade; Production mix, at plant' },
          { '@xml:lang': 'zh', '#text': '原料X; 工业级; 生产混合，厂址' },
        ],
      },
    },
  ];

  const newSourceRef = {
    '@type': 'source data set',
    '@refObjectId': newSourceId,
    '@version': version,
    '@uri': `../sources/${newSourceId}_${version}.xml`,
    'common:shortDescription': [{ '@xml:lang': 'en', '#text': 'Plant report' }, { '@xml:lang': 'zh', '#text': '工厂报告' }],
  };

  // 1. Valid multi-product process with <allocations> + same-package staged Flow & Source (PIT-002 + PIT-004).
  const procPath = join(root, 'staging/process.json');
  writeFileSync(
    procPath,
    JSON.stringify(
      buildValidProcess({
        uuid: '22222222-2222-4222-8222-222222222201',
        qrefs: ['0', '1'],
        exchanges: mkExchanges(),
        sourceRef: newSourceRef,
      }),
    ),
  );
  const valid = lca(root, ['dataset', 'process', 'validate', '--input', 'staging/process.json', '--checks', 'schema,business,references', '--json']);
  assert.equal(valid.status, 0, valid.stderr || valid.stdout);
  const validBody = JSON.parse(valid.stdout);
  assert.equal(validBody.data.ok, true);
  assert.equal(validBody.data.validation.allocation_semantics.status, 'passed');
  assert.equal(validBody.data.validation.references.status, 'passed');

  // 2. CLI #425: meanAmount != resultingAmount without variable -> process_exchange_amount_conflict.
  writeFileSync(
    procPath,
    JSON.stringify(
      buildValidProcess({
        uuid: '22222222-2222-4222-8222-222222222201',
        qrefs: ['0', '1'],
        exchanges: mkExchanges('2.5'),
        sourceRef: newSourceRef,
      }),
    ),
  );
  const conflict = lca(root, ['dataset', 'process', 'validate', '--input', 'staging/process.json', '--checks', 'schema,business', '--json']);
  assert.equal(conflict.status, 1);
  const conflictCodes = JSON.parse(conflict.stdout).data.validation.issues.map((i: { code: string }) => i.code);
  assert.ok(conflictCodes.includes('process_exchange_amount_conflict'), `Expected process_exchange_amount_conflict, got ${JSON.stringify(conflictCodes)}`);

  // 3. Invalid allocation sum (60 + 20 != 100) fails closed.
  writeFileSync(
    procPath,
    JSON.stringify(
      buildValidProcess({
        uuid: '22222222-2222-4222-8222-222222222201',
        qrefs: ['0', '1'],
        exchanges: mkExchanges('1.0', '60', '20'),
        sourceRef: newSourceRef,
      }),
    ),
  );
  const badAlloc = lca(root, ['dataset', 'process', 'validate', '--input', 'staging/process.json', '--checks', 'schema,business', '--json']);
  assert.equal(badAlloc.status, 1);
  assert.equal(JSON.parse(badAlloc.stdout).data.validation.allocation_semantics.status, 'failed');

  // 4. 0.4.6 new rule: missing referenceToCommissioner -> process_commissioner_missing.
  writeFileSync(
    procPath,
    JSON.stringify(
      buildValidProcess({
        uuid: '22222222-2222-4222-8222-222222222201',
        qrefs: ['0', '1'],
        exchanges: mkExchanges(),
        sourceRef: newSourceRef,
        includeCommissioner: false,
      }),
    ),
  );
  const missingComm = lca(root, ['dataset', 'process', 'validate', '--input', 'staging/process.json', '--checks', 'schema,business', '--json']);
  assert.equal(missingComm.status, 1);
  const commCodes = JSON.parse(missingComm.stdout).data.validation.issues.map((i: { code: string }) => i.code);
  assert.ok(commCodes.includes('process_commissioner_missing'), `Expected process_commissioner_missing, got ${JSON.stringify(commCodes)}`);
});

test('closure stays backward-compatible when governance artifacts are absent and validates target-dispositions, allocation-ledger and evidence-anchors', t => {
  const root = fixture(t);
  const procPath = join(root, 'staging/process.json');
  writeFileSync(procPath, JSON.stringify(processFixture()));

  // Backward compatibility: no extra keys when optional files are absent.
  const baseRes = cli(root, 'closure', 'staging', '--json');
  assert.equal(baseRes.status, 0, baseRes.stderr || baseRes.stdout);
  const baseReport = JSON.parse(baseRes.stdout);
  assert.equal(baseReport.ok, true);
  assert.equal('dispositions' in baseReport, false);
  assert.equal('allocation' in baseReport, false);
  assert.equal('evidence_anchors' in baseReport, false);

  // 1. target-dispositions.json: positive case covering all 6 upstream states.
  const wasteUuid = '00000000-0000-4000-8000-000000000411';
  const recycleUuid = '00000000-0000-4000-8000-000000000412';
  const insuffUuid = '00000000-0000-4000-8000-000000000413';
  const conflictUuid = '00000000-0000-4000-8000-000000000414';
  const dispPath = join(root, 'staging/target-dispositions.json');
  writeFileSync(
    dispPath,
    JSON.stringify({
      targets: [
        { uuid: product, version, direction: 'Output', disposition: 'independent_provider', rationale: 'Primary product QRef.' },
        { uuid: emission, version, direction: 'Output', disposition: 'coproduct_only', rationale: 'Co-output exchange only.' },
        { uuid: recycleUuid, version, direction: 'Output', disposition: 'internal_recycle', rationale: 'Closed-loop internal recycle.' },
        { uuid: insuffUuid, version, direction: 'Output', disposition: 'insufficient_evidence', rationale: 'No primary mass data.' },
        { uuid: conflictUuid, version, direction: 'Output', disposition: 'identity_conflict', rationale: 'Name and CAS conflict.' },
      ],
    }),
  );
  const dispOk = cli(root, 'closure', 'staging', '--json');
  assert.equal(dispOk.status, 0, dispOk.stderr || dispOk.stdout);
  assert.equal(JSON.parse(dispOk.stdout).dispositions.count, 5);

  // Negative target-dispositions: internal_recycle exposed + coproduct_only as QRef + missing waste_treatment QRef + invalid state + contradictory identity_conflict + missing rationale.
  writeFileSync(
    dispPath,
    JSON.stringify({
      targets: [
        { uuid: product, version, direction: 'Output', disposition: 'coproduct_only', rationale: 'Wrongly marked coproduct.' },
        { uuid: emission, version, direction: 'Output', disposition: 'internal_recycle', rationale: 'Exposed exchange.' },
        { uuid: product, version, direction: 'Input', disposition: 'identity_conflict', rationale: '' },
        { uuid: wasteUuid, version, direction: 'Input', disposition: 'waste_treatment', rationale: 'Missing from QRefs.' },
        { uuid: insuffUuid, version, direction: 'Output', disposition: 'bogus_state', rationale: 'Invalid.' },
      ],
    }),
  );
  const dispBad = cli(root, 'closure', 'staging', '--json');
  assert.equal(dispBad.status, 1);
  const dispCodes = JSON.parse(dispBad.stdout).issues.map((i: { code: string }) => i.code);
  assert.ok(dispCodes.includes('coproduct-disposed-as-qref'));
  assert.ok(dispCodes.includes('internal-recycle-exposed'));
  assert.ok(dispCodes.includes('contradictory-target-disposition'));
  assert.ok(dispCodes.includes('target-disposition-rationale-missing'));
  assert.ok(dispCodes.includes('target-provider-qref-missing'));
  assert.ok(dispCodes.includes('target-disposition-invalid-state'));

  // Restore valid dispositions before testing allocation-ledger & evidence-anchors.
  writeFileSync(
    dispPath,
    JSON.stringify({
      targets: [
        { uuid: product, version, direction: 'Output', disposition: 'independent_provider', rationale: 'Primary QRef.' },
      ],
    }),
  );

  // 2. allocation-ledger.json: positive additive + staged Process cross-check (processFixture has input product=0.2, qref=1.0).
  const ledgerPath = join(root, 'allocation-ledger.json');
  const otherProcId = '00000000-0000-4000-8000-000000000499';
  writeFileSync(
    ledgerPath,
    JSON.stringify({
      allocation_mode: 'additive',
      outputs: [
        { process_uuid: processId, product: 'Main product', share: 0.6, net_quantity: 10 },
        { process_uuid: otherProcId, product: 'Co-product', share: 0.4, net_quantity: 5 },
      ],
      exchanges: [
        {
          name: 'Recycled water input',
          flow_uuid: product,
          direction: 'Input',
          shared_total: 2,
          allocated_unit_loads: [
            { process_uuid: processId, net_quantity: 10, dedicated_load: 0.8, unit_load: 0.2 },
            { process_uuid: otherProcId, net_quantity: 5, dedicated_load: 0.2, unit_load: 0.2 },
          ],
        },
      ],
    }),
  );
  const allocOk = cli(root, 'closure', 'staging', '--json');
  assert.equal(allocOk.status, 0, allocOk.stderr || allocOk.stdout);
  const allocReport = JSON.parse(allocOk.stdout);
  assert.equal(allocReport.allocation.method, 'additive');
  assert.equal(allocReport.allocation.share_sum, 1);

  // Positive subdivision ledger.
  writeFileSync(
    ledgerPath,
    JSON.stringify({
      allocation_mode: 'subdivision',
      outputs: [
        { process_uuid: processId, product: 'Main product', net_quantity: 10 },
        { process_uuid: otherProcId, product: 'Co-product', net_quantity: 5 },
      ],
      exchanges: [
        {
          name: 'Dedicated water input',
          flow_uuid: product,
          direction: 'Input',
          shared_total: 0,
          allocated_unit_loads: [
            { process_uuid: processId, net_quantity: 10, dedicated_load: 2.0, unit_load: 0.2 },
            { process_uuid: otherProcId, net_quantity: 5, dedicated_load: 1.0, unit_load: 0.2 },
          ],
        },
      ],
    }),
  );
  assert.equal(cli(root, 'closure', 'staging', '--json').status, 0);

  // Negative allocation-ledger: share sum != 1, conservation mismatch, and staged exchange mismatch.
  writeFileSync(
    ledgerPath,
    JSON.stringify({
      allocation_mode: 'additive',
      outputs: [
        { process_uuid: processId, product: 'Main product', share: 0.5, net_quantity: 10 },
        { process_uuid: otherProcId, product: 'Co-product', share: 0.3, net_quantity: 5 },
      ],
      exchanges: [
        {
          name: 'Broken exchange',
          flow_uuid: product,
          direction: 'Input',
          shared_total: 10,
          allocated_unit_loads: [
            { process_uuid: processId, net_quantity: 10, dedicated_load: 0, unit_load: 0.9 },
            { process_uuid: otherProcId, net_quantity: 5, dedicated_load: 0, unit_load: 0.9 },
          ],
        },
      ],
    }),
  );
  const allocBad = cli(root, 'closure', 'staging', '--json');
  assert.equal(allocBad.status, 1);
  const allocCodes = JSON.parse(allocBad.stdout).issues.map((i: { code: string }) => i.code);
  assert.ok(allocCodes.includes('allocation-share-sum-mismatch'));
  assert.ok(allocCodes.includes('allocation-unit-load-mismatch'));
  assert.ok(allocCodes.includes('allocation-conservation-mismatch'));
  assert.ok(allocCodes.includes('allocation-staged-exchange-mismatch'));

  // Negative subdivision with non-zero shared_total.
  writeFileSync(
    ledgerPath,
    JSON.stringify({
      allocation_mode: 'subdivision',
      outputs: [{ process_uuid: processId, product: 'Main product', net_quantity: 10 }],
      exchanges: [
        {
          name: 'Shared in subdivision',
          shared_total: 1,
          allocated_unit_loads: [{ process_uuid: processId, net_quantity: 10, dedicated_load: 2, unit_load: 0.2 }],
        },
      ],
    }),
  );
  const subBad = cli(root, 'closure', 'staging', '--json');
  assert.equal(subBad.status, 1);
  assert.ok(JSON.parse(subBad.stdout).issues.some((i: { code: string }) => i.code === 'allocation-subdivision-shared-nonzero'));

  // Reset to valid subdivision ledger before evidence-anchors tests.
  writeFileSync(
    ledgerPath,
    JSON.stringify({
      allocation_mode: 'subdivision',
      outputs: [{ process_uuid: processId, product: 'Main product', net_quantity: 10 }],
      exchanges: [
        {
          name: 'Dedicated water input',
          flow_uuid: product,
          direction: 'Input',
          shared_total: 0,
          allocated_unit_loads: [{ process_uuid: processId, net_quantity: 10, dedicated_load: 2.0, unit_load: 0.2 }],
        },
      ],
    }),
  );

  // 3. evidence-anchors.json: positive & negative tests.
  mkdirSync(join(root, 'sources'), { recursive: true });
  const pdfPath = join(root, 'sources/paper.pdf');
  const pdfBytes = Buffer.from('%PDF-1.4\nSynthetic evidence report\n');
  writeFileSync(pdfPath, pdfBytes);
  const pdfSha = createHash('sha256').update(pdfBytes).digest('hex');

  const anchorsPath = join(root, 'staging/evidence-anchors.json');
  writeFileSync(
    anchorsPath,
    JSON.stringify({ anchors: [{ source_relpath: 'sources/paper.pdf', source_sha256: pdfSha }] }),
  );
  const ancOk = cli(root, 'closure', 'staging', '--json');
  assert.equal(ancOk.status, 0, ancOk.stderr || ancOk.stdout);
  assert.deepEqual(JSON.parse(ancOk.stdout).evidence_anchors, {
    path: realpathSync(anchorsPath),
    count: 1,
    verified: 1,
  });

  // Wrong SHA-256 -> fails.
  writeFileSync(
    anchorsPath,
    JSON.stringify([{ source_relpath: 'sources/paper.pdf', source_sha256: '0'.repeat(64) }]),
  );
  const ancWrongSha = cli(root, 'closure', 'staging', '--json');
  assert.equal(ancWrongSha.status, 1);
  assert.ok(JSON.parse(ancWrongSha.stdout).issues.some((i: { code: string }) => i.code === 'evidence-anchor-sha-mismatch'));

  // Traversal outside workspace + symlink -> fails closed.
  symlinkSync(pdfPath, join(root, 'sources/link.pdf'));
  writeFileSync(
    anchorsPath,
    JSON.stringify({
      anchors: [
        { source_relpath: '../outside.pdf', source_sha256: pdfSha },
        { source_relpath: 'sources/link.pdf', source_sha256: pdfSha },
      ],
    }),
  );
  const ancEscape = cli(root, 'closure', 'staging', '--json');
  assert.equal(ancEscape.status, 1);
  const ancIssues = JSON.parse(ancEscape.stdout).issues.filter((i: { code: string }) => i.code === 'evidence-anchor-sha-mismatch');
  assert.equal(ancIssues.length, 2);
});

test('BLOCKER #1: closure validates submission-manifest.v2, entity_keys, exchange_anchors, and dynamic evidence/registry.json without corpus DB', t => {
  const root = fixture(t);
  // Remove corpus SQLite completely to prove closure never crashes with exit 2 when corpus/ DB is absent.
  rmSync(join(root, 'corpus/_corpus_fts.sqlite'), { force: true });
  rmSync(join(root, 'corpus/corpus_fts.sqlite'), { force: true });
  assert.equal(existsSync(join(root, 'corpus/_corpus_fts.sqlite')), false);

  writeFileSync(join(root, 'staging/process.json'), JSON.stringify(processFixture()));

  // Create dynamically registered evidence files (one paginated PDF, one non-paginated CSV table).
  mkdirSync(join(root, 'evidence/fetched'), { recursive: true });
  mkdirSync(join(root, 'evidence/files'), { recursive: true });
  const paperRel = 'evidence/fetched/paper_001.pdf';
  const paperBytes = Buffer.from('%PDF-1.4\nPage 1 primary LCI inventory table.\n%%EOF\n');
  writeFileSync(join(root, paperRel), paperBytes);
  const paperSha = createHash('sha256').update(paperBytes).digest('hex');

  const tableRel = 'evidence/files/table_001.csv';
  const tableBytes = Buffer.from('flow,amount,unit\nwater,1.0,kg\n');
  writeFileSync(join(root, tableRel), tableBytes);
  const tableSha = createHash('sha256').update(tableBytes).digest('hex');

  const writeRegistry = (entries: object[]) => {
    writeFileSync(
      join(root, 'evidence/registry.json'),
      JSON.stringify({ schema: 'lci-ws.evidence-registry.v1', entries }, null, 2),
    );
  };
  writeRegistry([
    {
      doc_id: 'DOC-PAPER-001',
      title: 'Primary LCI Paper (2025)',
      file: paperRel,
      sha256: paperSha,
      bytes: paperBytes.length,
      url: 'https://example.org/paper_001.pdf',
      citation: 'page',
      registered_at_utc: '2026-12-13T00:00:00Z',
    },
    {
      doc_id: 'DOC-TABLE-001',
      title: 'Supplementary CSV Table',
      file: tableRel,
      sha256: tableSha,
      bytes: tableBytes.length,
      url: 'https://example.org/table_001.csv',
      citation: 'locator',
      registered_at_utc: '2026-12-13T00:00:00Z',
    },
  ]);

  const procKey = `process/${processId}@${version}`;
  const validV2Manifest = {
    schema: 'lci-bench.submission-manifest.v2',
    targets: [
      {
        target_id: 'T-01',
        action: 'supply',
        limitations: [],
        entity_keys: [procKey],
        evidence_anchors: [
          { doc_id: 'DOC-PAPER-001', page: 1 },
          { doc_id: 'DOC-PAPER-001', pages: [1, 2] },
          { doc_id: 'DOC-TABLE-001', locator: 'row 2' },
        ],
        quantities: {
          primary_output: { value: 1.0, unit: 'kg' },
          input_water: { value: '0.2', unit: 'kg' },
        },
      },
    ],
    exchange_anchors: [
      {
        process_key: procKey,
        exchange_id: '0',
        source_uuid: FMT_SRC_ID,
        source_version: FMT_SRC_VER,
        source_relpath: paperRel,
        source_sha256: paperSha,
      },
    ],
  };

  const manifestPath = join(root, 'submission_manifest.json');
  writeFileSync(manifestPath, JSON.stringify(validV2Manifest, null, 2));

  // 1. Happy path: valid v2 manifest + registered evidence + NO corpus DB -> exit 0, 0 issues.
  const okRes = cli(root, 'closure', 'staging', '--json');
  assert.equal(okRes.status, 0, okRes.stderr || okRes.stdout);
  const okReport = JSON.parse(okRes.stdout);
  assert.equal(okReport.ok, true);
  assert.equal(okReport.issues.length, 0);

  // 2. action='limited' requires non-empty limitations; valid limited passes, empty fails.
  writeFileSync(
    manifestPath,
    JSON.stringify({
      ...validV2Manifest,
      targets: [{ ...validV2Manifest.targets[0], action: 'limited', limitations: ['Utility heat estimated via P2.'] }],
    }),
  );
  assert.equal(cli(root, 'closure', 'staging', '--json').status, 0);

  writeFileSync(
    manifestPath,
    JSON.stringify({
      ...validV2Manifest,
      targets: [{ ...validV2Manifest.targets[0], action: 'limited', limitations: [] }],
    }),
  );
  const badLimited = cli(root, 'closure', 'staging', '--json');
  assert.equal(badLimited.status, 1);
  assert.ok(JSON.parse(badLimited.stdout).issues.some((i: { code: string }) => i.code === 'invalid-submission-manifest'));

  // 3. Invalid limitations type on non-limited action, bad quantities, bad pages, bad exchange_anchors all rejected.
  writeFileSync(
    manifestPath,
    JSON.stringify({
      ...validV2Manifest,
      targets: [
        {
          ...validV2Manifest.targets[0],
          limitations: [123],
          evidence_anchors: [{ doc_id: 'DOC-PAPER-001', pages: [] }],
          quantities: { mass: { value: true, unit: 'kg' } },
        },
      ],
      exchange_anchors: [
        {
          process_key: `flow/${product}@${version}`,
          exchange_id: -1,
          source_uuid: 'not-a-uuid',
          source_version: 'bad',
          source_relpath: '../escape.pdf',
          source_sha256: 'deadbeef',
        },
      ],
    }),
  );
  const badSchema = cli(root, 'closure', 'staging', '--json');
  assert.equal(badSchema.status, 1);
  const badSchemaIssues = JSON.parse(badSchema.stdout).issues.filter(
    (i: { code: string }) => i.code === 'invalid-submission-manifest',
  );
  assert.ok(badSchemaIssues.length >= 7, `Expected >=7 schema parity errors, got ${badSchemaIssues.length}`);

  // 4. Missing entity_keys target fails with manifest-artifact-missing.
  const missingKey = `process/99999999-9999-4999-8999-999999999999@${version}`;
  writeFileSync(
    manifestPath,
    JSON.stringify({
      ...validV2Manifest,
      targets: [{ ...validV2Manifest.targets[0], entity_keys: [missingKey] }],
    }),
  );
  const missingEntityRes = cli(root, 'closure', 'staging', '--json');
  assert.equal(missingEntityRes.status, 1);
  assert.ok(
    JSON.parse(missingEntityRes.stdout).issues.some(
      (i: { code: string; key?: string }) => i.code === 'manifest-artifact-missing' && i.key === missingKey,
    ),
  );

  // 5. citation='locator' registered file rejects page/pages reference cleanly.
  writeFileSync(
    manifestPath,
    JSON.stringify({
      ...validV2Manifest,
      targets: [
        {
          ...validV2Manifest.targets[0],
          evidence_anchors: [{ doc_id: 'DOC-TABLE-001', page: 1 }],
        },
      ],
    }),
  );
  const badCitation = cli(root, 'closure', 'staging', '--json');
  assert.equal(badCitation.status, 1);
  assert.ok(
    JSON.parse(badCitation.stdout).issues.some((i: { code: string }) => i.code === 'manifest-anchor-citation-mismatch'),
  );

  // 6. Unregistered doc_id with NO corpus DB fails cleanly with exit 1 (never exit 2 crash).
  writeFileSync(
    manifestPath,
    JSON.stringify({
      ...validV2Manifest,
      targets: [
        {
          ...validV2Manifest.targets[0],
          evidence_anchors: [{ doc_id: 'DOC-UNREGISTERED-99', page: 1 }],
        },
      ],
    }),
  );
  const unregRes = cli(root, 'closure', 'staging', '--json');
  assert.equal(unregRes.status, 1, `Expected clean exit 1, not crash: ${unregRes.stderr}`);
  assert.ok(
    JSON.parse(unregRes.stdout).issues.some((i: { code: string }) => i.code === 'manifest-anchor-not-found-in-corpus'),
  );

  // 7. Tampering registered evidence file on disk triggers SHA-256 mismatch.
  writeFileSync(manifestPath, JSON.stringify(validV2Manifest, null, 2));
  writeFileSync(join(root, paperRel), Buffer.from('%PDF-1.4\nTAMPERED CONTENT\n%%EOF\n'));
  const tamperedRes = cli(root, 'closure', 'staging', '--json');
  assert.equal(tamperedRes.status, 1);
  assert.ok(
    JSON.parse(tamperedRes.stdout).issues.some(
      (i: { code: string; doc_id?: string }) => i.code === 'evidence-anchor-sha-mismatch',
    ),
  );

  // 8. Legacy v1 manifest with status + artifacts still works cleanly against corpus DB.
  const v1Root = fixture(t);
  writeFileSync(join(v1Root, 'staging/process.json'), JSON.stringify(processFixture()));
  writeFileSync(
    join(v1Root, 'submission_manifest.json'),
    JSON.stringify({
      schema: 'lci-bench.submission-manifest.v1',
      targets: [
        {
          target_id: 'T-V1',
          status: 'built',
          artifacts: [{ kind: 'process', uuid: processId, version }],
          evidence_anchors: [{ doc_id: 'DOC-001', page: 1 }],
        },
      ],
    }),
  );
  const v1Res = cli(v1Root, 'closure', 'staging', '--json');
  assert.equal(v1Res.status, 0, v1Res.stderr || v1Res.stdout);
  assert.equal(JSON.parse(v1Res.stdout).issues.length, 0);
});

test('MINOR #3.5: dataset flow validate rejects --reference-documents with clean structured CLI error', t => {
  const root = fixture(t);
  seedStandardReferences(root);

  const flowId = '44444444-4444-4444-8444-444444444401';
  const flowDoc = buildCanonicalFlow(flowId, 'Pure reagent', '纯试剂');
  mkdirSync(join(root, 'staging/flows'), { recursive: true });
  const flowRel = 'staging/flows/flow.json';
  writeFileSync(join(root, flowRel), JSON.stringify(flowDoc));
  const refsRel = 'staging/refs.json';
  writeFileSync(join(root, refsRel), JSON.stringify({ documents: [] }));

  // Positive control: dataset flow validate without --reference-documents succeeds.
  const okFlow = lca(root, ['dataset', 'flow', 'validate', '--input', flowRel, '--checks', 'schema,business', '--json']);
  assert.equal(okFlow.status, 0, okFlow.stderr || okFlow.stdout);

  // Single-file --input with --reference-documents is rejected cleanly.
  const badFlowInput = lca(root, [
    'dataset',
    'flow',
    'validate',
    '--input',
    flowRel,
    '--reference-documents',
    refsRel,
    '--json',
  ]);
  assert.equal(badFlowInput.status, 1);
  const errInput = JSON.parse(badFlowInput.stderr);
  assert.equal(errInput.error.code, 'INVALID_LOCAL_REQUEST');
  assert.match(errInput.error.message, /--reference-documents/);
  assert.match(errInput.error.message, /flow/);

  // Batch --directory with --reference-documents is also rejected cleanly.
  const badFlowDir = lca(root, [
    'dataset',
    'flow',
    'validate',
    '--directory',
    'staging/flows',
    '--reference-documents',
    refsRel,
    '--json',
  ]);
  assert.equal(badFlowDir.status, 1);
  const errDir = JSON.parse(badFlowDir.stderr);
  assert.equal(errDir.error.code, 'INVALID_LOCAL_REQUEST');
  assert.match(errDir.error.message, /--reference-documents/);
});
