import { DatabaseSync } from 'node:sqlite';
import { spawnSync } from 'node:child_process';
import { copyFileSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import type { TestContext } from 'node:test';

const repo = resolve(import.meta.dirname, '../..');
export const version = '01.01.000';
export const product = '00000000-0000-4000-8000-000000000401';
export const emission = '00000000-0000-4000-8000-000000000402';
export const processId = '00000000-0000-4000-8000-000000000403';
const property = '00000000-0000-4000-8000-000000000404';
const units = '00000000-0000-4000-8000-000000000405';
const method = '00000000-0000-4000-8000-000000000406';
const lang = (en: string, zh: string) => [{ '@xml:lang': 'en', '#text': en }, { '@xml:lang': 'zh', '#text': zh }];
const ref = (kind: string, id: string) => ({ '@type': `${kind} data set`, '@refObjectId': id, '@version': version });
const info = (id: string) => ({ dataSetInformation: { 'common:UUID': id } });
const admin = { publicationAndOwnership: { 'common:dataSetVersion': version } };

export function processFixture(inputUnit = 'kg') {
  return { processDataSet: { processInformation: {
    dataSetInformation: { 'common:UUID': processId, name: { baseName: lang('A test process', '测试过程') } },
    quantitativeReference: { referenceToReferenceFlow: '0' },
  }, exchanges: { exchange: [
    { '@dataSetInternalID': '0', exchangeDirection: 'Output', referenceToFlowDataSet: ref('flow', product), meanAmount: '1.00', unit: 'kg' },
    { '@dataSetInternalID': '1', exchangeDirection: 'Output', referenceToFlowDataSet: ref('flow', emission), meanAmount: '0.25', unit: 'kg' },
    { '@dataSetInternalID': '2', exchangeDirection: 'Input', referenceToFlowDataSet: ref('flow', product), meanAmount: '0.2', unit: inputUnit },
  ] }, administrativeInformation: admin } };
}

export const flowSpec = {
  uuid: '00000000-0000-4000-8000-000000000407', flow_type: 'Product flow', cpc_code: '3549', ref_unit: 'kg',
  base_name: { en: 'Industrial silicate', zh: '工业硅酸盐' },
  treatment_standards_routes: { en: 'Industrial grade', zh: '工业级' },
  mix_and_location_types: { en: 'Production mix, at plant', zh: '生产混合，厂址' },
  general_comment: { en: 'Synthetic Flow for a CLI fixture.', zh: '用于命令行工具的合成流。' },
};

export function fixture(t: TestContext): string {
  const root = mkdtempSync(join(tmpdir(), 'lci-native-test-'));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  for (const dir of ['db', 'staging', 'corpus', '.control']) mkdirSync(join(root, dir));
  const db = new DatabaseSync(join(root, 'db/lci_store.sqlite'));
  db.exec(`CREATE TABLE entities(key TEXT PRIMARY KEY,kind TEXT,uuid TEXT,version TEXT,name_en TEXT,name_zh TEXT,location TEXT,qref_flows TEXT);
    CREATE TABLE payloads(key TEXT PRIMARY KEY,kind TEXT,uuid TEXT,version TEXT,payload_json TEXT);
    CREATE TABLE edges(src_key TEXT,target_key TEXT,pointer TEXT);
    CREATE VIRTUAL TABLE entities_fts USING fts5(key UNINDEXED,name_en,name_zh);`);
  function insert(kind: string, id: string, data: object, en = '', zh = '') {
    const key = `${kind}/${id}@${version}`;
    db.prepare('INSERT INTO entities VALUES(?,?,?,?,?,?,?,?)').run(key, kind, id, version, en, zh, '', '[]');
    db.prepare('INSERT INTO payloads VALUES(?,?,?,?,?)').run(key, kind, id, version, JSON.stringify(data));
    db.prepare('INSERT INTO entities_fts VALUES(?,?,?)').run(key, en, zh);
  }
  for (const [id, name, type] of [[product, 'Water product', 'Product flow'], [emission, 'Carbon dioxide', 'Elementary flow']]) {
    insert('flow', id, { flowDataSet: { flowInformation: { ...info(id), quantitativeReference: { referenceToReferenceFlowProperty: '0' } },
      flowProperties: { flowProperty: { '@dataSetInternalID': '0', referenceToFlowPropertyDataSet: ref('flow property', property) } },
      modellingAndValidation: { LCIMethod: { typeOfDataSet: type } }, administrativeInformation: admin } }, name, '流程');
  }
  insert('flowproperty', property, { flowPropertyDataSet: { flowPropertiesInformation: { ...info(property), quantitativeReference: { referenceToReferenceUnitGroup: ref('unit group', units) } }, administrativeInformation: admin } });
  insert('unitgroup', units, { unitGroupDataSet: { unitGroupInformation: { ...info(units), quantitativeReference: { referenceToReferenceUnit: '0' } },
    units: { unit: { '@dataSetInternalID': '0', name: 'kg', meanValue: '1' } }, administrativeInformation: admin } });
  insert('lciamethod', method, { LCIAMethodDataSet: { LCIAMethodInformation: { dataSetInformation: { 'common:UUID': method, name: 'EF 3.1 Climate change' } },
    characterisationFactors: { factor: [{ referenceToFlowDataSet: ref('flow', emission), meanValue: '2' }] }, administrativeInformation: admin } });
  db.prepare('INSERT INTO edges VALUES(?,?,?)').run(`flow/${product}@${version}`, `flowproperty/${property}@${version}`, '/reference');
  db.close();
  const corpus = new DatabaseSync(join(root, 'corpus/_corpus_fts.sqlite'));
  corpus.exec(`CREATE TABLE pages(doc_id TEXT,page INTEGER,title TEXT,sector TEXT,content TEXT);
    CREATE VIRTUAL TABLE pages_fts USING fts5(doc_id UNINDEXED,page UNINDEXED,title,content);`);
  corpus.prepare('INSERT INTO pages VALUES(?,?,?,?,?)').run('DOC-001', 1, 'Water report', 'chemicals', '# Input inventory\nWater: 1 kg');
  corpus.prepare('INSERT INTO pages_fts VALUES(?,?,?,?)').run('DOC-001', '1', 'Water report', '# Input inventory\nWater: 1 kg');
  corpus.close();
  writeFileSync(join(root, 'corpus/catalog.json'), JSON.stringify({ documents: [{ doc_id: 'DOC-001', doc_genre: 'report' }] }));
  for (const file of ['flow-guardrails.json', 'policy.json']) copyFileSync(join(repo, 'domain/guardrails', file), join(root, '.control', file));
  return root;
}

export function cli(root: string, ...args: string[]) {
  return spawnSync(process.execPath, ['--no-warnings', join(repo, 'tools/ts/src/cli.ts'), ...args], {
    cwd: root, encoding: 'utf8', env: { ...process.env, LCI_BENCH_WORKSPACE: root,
      LCI_BENCH_EF31_INDEX: join(repo, 'domain/guardrails/ef31-effective-protected-uuid-families.csv.gz') }, timeout: 30_000,
  });
}
