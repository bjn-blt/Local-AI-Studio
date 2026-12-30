const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

// Structural source checks only. This does not launch a browser or an n8n instance.
const html = fs.readFileSync(path.resolve(__dirname, '../control-panel/index.html'), 'utf8');
const root = { tag: 'document', attrs: {}, children: [], text: '' };
const stack = [root], ids = new Map();
const voidTags = new Set(['area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr']);
for (const token of html.matchAll(/<!--[\s\S]*?-->|<![^>]*>|<\/?([a-z][a-z0-9-]*)\b([^>]*)>|([^<]+)/gi)) {
  if (token[3]) { stack.at(-1).text += token[3]; continue; }
  if (!token[1]) continue;
  const tag = token[1].toLowerCase();
  if (token[0].startsWith('</')) {
    assert.equal(stack.at(-1).tag, tag, `Mismatched closing ${tag}`);
    stack.pop();
    continue;
  }
  const attrs = Object.fromEntries([...token[2].matchAll(/([\w:-]+)(?:="([^"]*)")?/g)].map(match => [match[1], match[2] ?? '']));
  const node = { tag, attrs, children: [], text: '', parent: stack.at(-1) };
  stack.at(-1).children.push(node);
  if (attrs.id) ids.set(attrs.id, [...(ids.get(attrs.id) || []), node]);
  if (!voidTags.has(tag)) stack.push(node);
}
assert.equal(stack.length, 1, 'All HTML elements close');
const walk = node => [node, ...node.children.flatMap(walk)];
const hasClass = (node, name) => (node.attrs.class || '').split(/\s+/).includes(name);
const one = id => { assert.equal(ids.get(id)?.length, 1, `Unique ${id}`); return ids.get(id)[0]; };
const groupOf = node => !node ? null : hasClass(node, 'platform-group') ? node : groupOf(node.parent);
const panel = walk(root).find(node => hasClass(node, 'platform-panel'));
const groups = walk(panel).filter(node => hasClass(node, 'platform-group'));

test('parent contains two clearly named, accessible child sections', () => {
  assert.equal(panel.tag, 'details');
  assert.equal(panel.children.find(node => node.tag === 'summary').text.trim(), 'Models and Automations');
  assert.equal(panel.attrs.id, 'platform-controls');
  assert.equal(groups.length, 2);
  assert.equal(groups[0].parent, groups[1].parent);
  assert.equal(groups[0].parent.parent, panel);
  assert.deepEqual(groups.map(group => one(group.attrs['aria-labelledby']).text.trim()), ['Models', 'Automations']);
  assert.equal(groups[0].tag, 'section');
  assert.equal(groups[1].tag, 'details');
  assert.equal(groups[1].attrs.id, 'platform-automations');
  assert.equal(one('platform-automations-heading').tag, 'summary');
  assert.ok(!Object.hasOwn(groups[1].attrs, 'open'));
  for (const group of groups) {
    assert.equal(one(group.attrs['aria-labelledby']).parent, group);
    assert.ok(!Object.hasOwn(group.attrs, 'hidden'));
  }
});

test('Models has three clear entries with the graph canvas integrated inside the explorer dialog', () => {
  const actions = [
    ['open-model-library', 'Manage models'],
    ['open-model-learning', 'Explore models'],
    ['open-model-import', 'Load your own model']
  ];
  for (const [id, label] of actions) {
    assert.equal(groupOf(one(id)), groups[0]);
    assert.equal(one(id).tag, 'button');
    assert.equal(one(id).attrs.type, 'button');
    assert.equal(one(id).text.trim(), label);
  }
  assert.deepEqual(walk(groups[0]).filter(node => ['button', 'a'].includes(node.tag)).map(node => node.attrs.id), actions.map(([id]) => id));
  assert.equal(groupOf(one('open-model-graph')), null);
  assert.ok(walk(one('model-dialog')).includes(one('open-model-graph')));
  assert.equal(one('open-model-graph').attrs.href, '/model-graph');
  assert.equal(one('open-model-graph').attrs.target, '_blank');
  assert.match(one('open-model-graph').attrs.rel, /noopener/);
  assert.match(one('open-model-graph').attrs.rel, /noreferrer/);
  assert.ok(hasClass(one('open-model-graph'), 'secondary'));
  assert.ok(hasClass(one('open-model-graph'), 'action-link'));
  const css = fs.readFileSync(path.resolve(__dirname, '../control-panel/style.css'), 'utf8');
  assert.match(css, /\.action-link:visited\s*\{[^}]*color:\s*(?:#fff(?:fff)?|white|var\(--text\))\s*;/i, 'visited graph actions retain the monochrome text color');
});

test('the existing wizard belongs to the Automations fold with no redundant launch button', () => {
  assert.equal(ids.has('open-n8n'), false);
  const controls = one('n8n-controls');
  assert.equal(controls.tag, 'div');
  assert.ok(!controls.children.some(node => node.tag === 'summary'));
  assert.equal(controls.parent, groups[1]);
  for (const id of ['n8n-refresh', 'n8n-start', 'n8n-stop', 'n8n-source', 'n8n-url', 'n8n-check', 'n8n-key', 'n8n-verify', 'n8n-import', 'n8n-download', 'n8n-preview', 'n8n-message']) {
    assert.equal(groupOf(one(id)), groups[1]);
    assert.ok(walk(controls).includes(one(id)), `${id} stays inside the existing wizard`);
  }
});

test('existing wizard has one intentional Automations disclosure and no redundant hidden wrapper', () => {
  const ancestors = [];
  for (let node = one('n8n-controls').parent; node; node = node.parent) ancestors.push(node);
  assert.deepEqual(ancestors.filter(node => node.tag === 'details'), [groups[1], panel]);
  assert.ok(ancestors.every(node => !Object.hasOwn(node.attrs, 'hidden')));
  assert.equal(one('n8n-key').attrs.type, 'password');
  assert.equal(one('n8n-key').attrs.autocomplete, 'off');
  assert.ok(Object.hasOwn(one('n8n-import').attrs, 'disabled'));
});

test('grouping introduces no duplicate IDs or new task/queue/dialog nesting', () => {
  for (const [id, nodes] of ids) assert.equal(nodes.length, 1, `Unique ${id}`);
  assert.equal(groupOf(one('model-dialog')), null);
  assert.ok(walk(panel).every(node => node.tag !== 'form' && node.tag !== 'dialog'));
  assert.equal(groups[0].children.filter(node => hasClass(node, 'platform-actions')).length, 1);
  assert.equal(groups[1].children.filter(node => hasClass(node, 'platform-actions')).length, 0);
});

test('engine status labels have explicit space before their stable scrollbar gutter', () => {
  const css = fs.readFileSync(path.resolve(__dirname, '../control-panel/style.css'), 'utf8');
  const engineRule = css.match(/\.engine-groups\s*\{([^}]+)\}/)[1];
  assert.match(engineRule, /scrollbar-gutter:\s*stable/);
  assert.match(engineRule, /padding-right:\s*20px/);
});


test('model dialog contains three clear views with architecture and layers combined', () => {
  const nav = one('model-dialog-tabs');
  assert.deepEqual(nav.children.map(node => [node.attrs['data-view'], node.text.trim()]), [
    ['library', 'Model library'], ['explorer', 'Architecture and layers'], ['import', 'Import weights']
  ]);
  const graph = one('model-graph-entry');
  assert.ok(hasClass(graph.parent, 'model-dialog-content'));
  assert.equal(graph.parent.parent, one('model-dialog'));
  assert.equal(one('model-dialog-body').parent, graph.parent);
  assert.equal(one('open-model-graph').parent, graph);
  assert.ok(Object.hasOwn(graph.attrs, 'hidden'));
});
