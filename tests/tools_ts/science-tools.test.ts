import assert from 'node:assert/strict';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';
import { cli, fixture, flowSpec, processFixture, processId, version } from './fixtures.ts';

test('closure detects exact-reference dimension errors', t => {
  const root = fixture(t);
  const path = join(root, 'staging/process.json');
  writeFileSync(path, JSON.stringify(processFixture()));
  const valid = cli(root, 'closure', 'staging', '--json');
  assert.equal(valid.status, 0, valid.stderr || valid.stdout);
  const projection = JSON.parse(valid.stdout).projection.process_projections[0];
  assert.equal(projection.qref_total, '1.00');
  assert.equal(projection.mass_kg_ledger.residual_in_minus_out, '-1.05');
  writeFileSync(path, JSON.stringify(processFixture('MJ')));
  const invalid = cli(root, 'closure');
  assert.equal(invalid.status, 1, invalid.stderr);
  assert.deepEqual(JSON.parse(invalid.stdout).issues.map((row: { code: string }) => row.code), ['exchange-unit-dimension-mismatch']);
});

test('projection calculates mass totals and direct climate with disclosed limits', t => {
  const root = fixture(t);
  writeFileSync(join(root, 'staging/process.json'), JSON.stringify(processFixture()));
  const response = cli(root, 'projection');
  assert.equal(response.status, 0, response.stderr);
  const item = JSON.parse(response.stdout).processes[`process/${processId}@${version}`];
  assert.deepEqual(item.explicit_mass_units_kg, { input: 0.2, output: 1.25, excluded_exchange_count: 0 });
  assert.equal(item.direct_biosphere_climate_estimate.kg_co2e, 0.5);
  assert.equal(item.boundary_projection.qref_amount, 1);
});

test('flow applies SDK, official CLI, local hygiene and waste redlines', t => {
  const root = fixture(t);
  const spec = join(root, 'spec.json');
  writeFileSync(spec, JSON.stringify(flowSpec));
  const contract = cli(root, 'flow', 'contract');
  assert.equal(contract.status, 0, contract.stderr);
  assert.equal(JSON.parse(contract.stdout).outcome, 'contract_read');
  const file = 'staging/flow.json';
  const build = cli(root, 'flow', 'build', '--spec', spec, '--output', file);
  assert.equal(build.status, 0, build.stderr || build.stdout);
  assert.ok(JSON.parse(build.stdout).files[0].sdk.ok);
  const patch = join(root, 'patch.json');
  writeFileSync(patch, JSON.stringify({ general_comment: { en: 'Updated synthetic data.', zh: '更新合成数据。' } }));
  const update = cli(root, 'flow', 'update', '--input', file, '--patch', patch, '--output', 'staging/update.json');
  assert.equal(update.status, 0, update.stderr || update.stdout);
  const updated = JSON.parse(readFileSync(join(root, 'staging/update.json'), 'utf8'));
  assert.match(JSON.stringify(updated), /Updated synthetic data/);
  assert.equal(cli(root, 'flow', 'validate', 'staging/update.json').status, 0);
  const localGuardrails = JSON.parse(readFileSync(join(root, '.control/flow-guardrails.json'), 'utf8'));
  assert.deepEqual(localGuardrails.banned_generic_waste_uuids, []);
  const syntheticBan = '00000000-0000-4000-8000-000000000499';
  localGuardrails.banned_generic_waste_uuids = [syntheticBan];
  writeFileSync(join(root, '.control/flow-guardrails.json'), JSON.stringify(localGuardrails));
  writeFileSync(spec, JSON.stringify({ ...flowSpec, uuid: syntheticBan }));
  const blocked = cli(root, 'flow', 'build', '--spec', spec, '--output', 'staging/blocked.json');
  assert.equal(blocked.status, 1, blocked.stderr || blocked.stdout);
  assert.equal(JSON.parse(blocked.stdout).files[0].redline_issues[0].code, 'banned-generic-waste-sink');
  assert.equal(existsSync(join(root, 'staging/blocked.json')), false);
});
