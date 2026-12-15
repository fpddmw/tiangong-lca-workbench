import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { reconcileAccount } from '../../tools/ts/src/joint-account.ts';
import { cli, fixture, processFixture, processId, product, version } from './fixtures.ts';

function account() {
  const ref = new URL('../../domain/skills/lci-scientific-modeling/references/joint-account.md', import.meta.url);
  const text = readFileSync(ref, 'utf8');
  return JSON.parse(text.split('```json')[1].split('```')[0]);
}

test('example reconciles shared load separately from dedicated load', (t) => {
  const root = fixture(t);
  writeFileSync(join(root,'batch.json'), JSON.stringify(account()));
  const run = cli(root, 'evidence-table', 'account', 'batch.json', '--json');
  assert.equal(run.status, 0, run.stderr);
  const result = JSON.parse(run.stdout);
  assert.deepEqual(result.products.map((p: any) => p.burdens[0].per_reference), [1.25, 1.2]);
  assert.equal(result.balances[0].residual, 0);
  writeFileSync(join(root,'.bench_mode.json'), JSON.stringify({ mount_scientific_feedback: false }));
  assert.equal(cli(root, 'evidence-table', 'account', 'batch.json').status, 2);
});

test('reject duplicated allocation, mixed units, omissions and nonsensical zeroes', () => {
  const a = account();
  for (const p of a.products) p.allocated_shared.electricity.amount = 120;
  assert.equal(reconcileAccount(a).findings[0].code, 'shared_burden_imbalance');
  a.products[0].net.unit = 'tonne';
  assert.throws(() => reconcileAccount(a), /same unit/);
  a.products[0].net.unit = 'kg';
  delete a.products[0].allocated_shared.electricity;
  assert.throws(() => reconcileAccount(a), /every shared/);
  a.products[0].gross.amount = 0;
  assert.throws(() => reconcileAccount(a), /finite/);
});

test('unknown disposition, unresolved conflict and abatement residual are separate', () => {
  const a = account();
  a.products[1].net.amount = 0;
  a.products[1].period = 'another batch';
  a.conflicts = [{ item: 'energy', options: [{evidence:'a'}, {evidence:'b'}] }];
  a.treatment = [{item:'dust', generated:{amount:10,unit:'kg'}, captured:{amount:9,unit:'kg'},
    released:{amount:10,unit:'kg'}, evidence:'x'}];
  const r = reconcileAccount(a);
  const codes = r.findings.map(x=>x.code);
  for (const code of ['mixed_period','output_balance','no_external_quantity','unresolved_source_conflict',
    'abatement_balance','unresolved_capture_destination']) assert.ok(codes.includes(code));
  assert.equal(r.products[1].burdens[0].per_reference,null);
});

test('a removal uses a service input and an output occurrence cannot establish a supplier', (t) => {
  const root = fixture(t);
  const db = new DatabaseSync(join(root,'db/lci_store.sqlite'));
  const doc: any = processFixture();
  const xs = doc.processDataSet.exchanges.exchange;
  for (const x of xs) x.resultingAmount = x.meanAmount;
  xs[0]['@dataSetInternalID'] = 0;
  xs[1].allocations = { allocation: [
    {'@internalReferenceToCoProduct': 0, '@allocatedFraction':'25'},
    {'@internalReferenceToCoProduct':'3', '@allocatedFraction':'75'}
  ] };
  doc.processDataSet.processInformation.quantitativeReference.referenceToReferenceFlow = 0;
  const key = 'process/' + processId + '@' + version;
  const flowKey = 'flow/' + product + '@' + version;
  db.prepare('INSERT INTO entities VALUES(?,?,?,?,?,?,?,?)').run(key,'process',processId,version,'test','测试','CN','[]');
  db.prepare('INSERT INTO payloads VALUES(?,?,?,?,?)').run(key,'process',processId,version,JSON.stringify(doc));
  db.prepare('INSERT INTO edges VALUES(?,?,?)').run(key,flowKey,'/reference');
  const lookup = (direction = 'Output', v = version) => {
    const res = cli(root, 'flow','candidates','--uuid',product,'--version',v,'--direction',direction);
    assert.equal(res.status, 0,res.stderr);
    return JSON.parse(res.stdout);
  };
  assert.equal(lookup().candidate_count,1);
  const allocation = lookup().candidates.find((row:any) => row.exchange_id === '0').allocation_links;
  assert.equal(allocation.length,1);
  assert.equal(allocation[0].percent_as_recorded,'25');
  assert.equal(lookup('Input').candidate_count,0);
  assert.equal(lookup('Output','01.01.001').candidate_count,0);
  xs[0].resultingAmount = '0';
  db.prepare('UPDATE payloads SET payload_json=? WHERE key=?').run(JSON.stringify(doc),key);
  assert.equal(lookup().candidate_count,0);
  xs[0].resultingAmount = '1';
  doc.processDataSet.processInformation.quantitativeReference.referenceToReferenceFlow = '2';
  db.prepare('UPDATE payloads SET payload_json=? WHERE key=?').run(JSON.stringify(doc),key);
  db.prepare("UPDATE payloads SET payload_json=replace(payload_json,'Product flow','Waste flow') WHERE key=?").run(flowKey);
  assert.equal(lookup('Input').candidate_count,1);
  assert.equal(lookup().candidate_count,0);
  db.close();
});
