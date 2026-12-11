import assert from 'node:assert/strict';
import { writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';
import { cli, fixture, product, version } from './fixtures.ts';

function output(root: string, ...args: string[]) {
  const response = cli(root, ...args);
  assert.equal(response.status, 0, response.stderr);
  return JSON.parse(response.stdout);
}

test('read-only db list, FTS search, exact get and trace', t => {
  const root = fixture(t);
  assert.equal(output(root, 'db', 'list', '--kind', 'flow').results.length, 2);
  assert.equal(output(root, 'db', 'search', '--query', 'Water').results[0].uuid, product);
  assert.equal(output(root, 'db', 'get', '--kind', 'flow', '--uuid', product, '--version', version).dataset.flowDataSet.flowInformation.dataSetInformation['common:UUID'], product);
  const trace = output(root, 'db', 'trace-refs', '--kind', 'flow', '--uuid', product, '--version', version);
  assert.equal(trace.key, `flow/${product}@${version}`);
  assert.equal(trace.outgoing[0].pointer, '/reference');
  assert.notEqual(cli(root, 'db', 'put').status, 0);
});

test('corpus list, FTS search, TOC and exact page', t => {
  const root = fixture(t);
  assert.equal(output(root, 'corpus', 'list').documents[0].doc_genre, 'report');
  assert.equal(output(root, 'corpus', 'search', '--query', 'Water').hits[0].page, 1);
  assert.deepEqual(output(root, 'corpus', 'toc', '--doc-id', 'DOC-001').pages, [{ page: 1, highlights: ['# Input inventory'] }]);
  assert.match(output(root, 'corpus', 'read-page', '--doc-id', 'DOC-001', '--page', '1').content, /Water: 1 kg/);
});

test('evidence-table preserves exact numbers, escapes pointers and checks bytes', t => {
  const root = fixture(t);
  writeFileSync(join(root, 'calc.json'), '{"a/b":{"~c":[123456789012345678901234567890,1.2400,0.0000001230,true,"a|b"]}}');
  const pointers = Array.from({ length: 5 }, (_, index) => `/a~1b/~0c/${index}`);
  const report = cli(root, 'evidence-table', 'calc.json', ...pointers);
  assert.equal(report.status, 0, report.stderr);
  assert.match(report.stdout, /123456789012345678901234567890.*\n.*1\.2400.*\n.*1\.230E-7.*\n.*True.*\n.*a\\\|b/);
  writeFileSync(join(root, 'expected.md'), report.stdout);
  assert.equal(cli(root, 'evidence-table', 'calc.json', ...pointers, '--check', 'expected.md').status, 0);
  assert.equal(cli(root, 'evidence-table', 'calc.json', pointers[0], '--check', 'expected.md').status, 1);
  assert.equal(cli(root, 'evidence-table', 'calc.json', `${pointers[0]}/text`).status, 2);
});

test('help documents all 8 unified subcommands', t => {
  const root = fixture(t);
  const help = cli(root, '--help');
  assert.equal(help.status, 0, help.stderr);
  for (const sub of ['flow ', 'closure ', 'projection ', 'impact-probe ', 'evidence-table ', 'evidence-pages ', 'db ', 'corpus ']) {
    assert.ok(help.stdout.includes(sub), `Missing ${sub} in usage`);
  }
});
