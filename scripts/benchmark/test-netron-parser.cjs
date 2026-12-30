/* Parses a generated ONNX protobuf with the actual pinned Netron modules.
 * No browser, DOM, model execution, external data, server or UI automation.
 */
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

async function main() {
    const root = path.resolve(__dirname, '../..');
    const assets = path.join(root, 'apps/netron/9.3.2/assets');
    const load = (name) => import(pathToFileURL(path.join(assets, name)).href);
    const { BinaryStream } = await load('base.js');
    const { BinaryReader } = await load('protobuf.js');
    const { ModelFactory } = await load('onnx.js');
    const variable = (number) => {
        const bytes = [];
        do {
            bytes.push((number & 127) | (number > 127 ? 128 : 0));
            number = Math.floor(number / 128);
        } while (number);
        return bytes;
    };
    const scalar = (field, value) => [...variable(field * 8), ...variable(value)];
    const message = (field, value) => [...variable(field * 8 + 2), ...variable(value.length), ...value];
    const string = (field, value) => message(field, Buffer.from(value, 'utf8'));
    const shape = [1, 3].flatMap((dimension) => message(1, scalar(1, dimension)));
    const type = message(1, [...scalar(1, 1), ...message(2, shape)]);
    const value = (name) => [...string(1, name), ...message(2, type)];
    const node = [...string(1, 'X'), ...string(2, 'Y'), ...string(3, 'relu_fixture'), ...string(4, 'Relu')];
    const graph = [...message(1, node), ...string(2, 'Studio fixture'), ...message(11, value('X')), ...message(12, value('Y'))];
    const fixture = Uint8Array.from([
        ...scalar(1, 8), ...string(2, 'StudioFixture'),
        ...message(7, graph), ...message(8, scalar(2, 13))
    ]);
    let fetches = 0;
    const requestedModules = [];
    const context = (data, identifier = 'studio-fixture.onnx') => ({
        identifier, stream: new BinaryStream(data),
        set(type, value) { this.type = type; this.value = value; return type; },
        async tags(kind) {
            if (kind === 'pb') return BinaryReader.open(data).signature();
            if (kind === 'pb+') return BinaryReader.open(data).decode();
            return new Map();
        },
        async peek() { return null; },
        async read(kind) {
            assert.equal(kind, 'protobuf.binary');
            return BinaryReader.open(data);
        },
        async require(name) {
            assert.equal(name, './onnx-proto');
            requestedModules.push(name);
            return load('onnx-proto.js');
        },
        async asset(name) {
            assert.equal(name, 'onnx-metadata.json');
            return fs.readFileSync(path.join(assets, name), 'utf8');
        },
        async fetch() { fetches++; throw new Error('External or sibling model reads are forbidden'); }
    });
    const factory = new ModelFactory();
    const source = context(fixture);
    assert.equal(await factory.match(source), 'onnx.proto');
    const model = await factory.open(source);
    assert.equal(model.format, 'ONNX v8');
    assert.equal(model.producer, 'StudioFixture');
    assert.equal(model.modules.length, 1);
    const actual = model.modules[0];
    assert.equal(actual.name, 'Studio fixture');
    assert.equal(actual.nodes.length, 1);
    assert.equal(actual.nodes[0].type.name, 'Relu');
    assert.equal(actual.nodes[0].name, 'relu_fixture');
    assert.equal(actual.inputs[0].value[0].name, 'X');
    assert.equal(actual.outputs[0].value[0].name, 'Y');
    assert.equal(actual.inputs[0].value[0].type.toString(), 'float32[1,3]');
    assert.equal(actual.outputs[0].value[0].type.toString(), 'float32[1,3]');
    // A pickle signature must not cause any pickle/ORT factory or module load.
    assert.equal(await factory.match(context(Uint8Array.from([128, 4, 149, 0, 0, 0, 0, 0]))), null);
    const jsonSource = context(Uint8Array.from(Buffer.from('{"irVersion":"8"}')));
    jsonSource.tags = async () => new Map();
    jsonSource.peek = async (kind) => kind === 'json' ? { irVersion: '8' } : null;
    assert.equal(await factory.match(jsonSource), null);
    assert.deepEqual(requestedModules, ['./onnx-proto']);
    assert.equal(fetches, 0);
    const browserSource = fs.readFileSync(path.join(assets, 'browser.js'), 'utf8');
    assert.ok(browserSource.includes('new window.Worker(this._url(`${id}.js`)'));
    assert.ok(!browserSource.includes('await age();\n        await consent();'));
    assert.ok(browserSource.includes("if (name === 'open' || name === 'report-issue') return;"));
    assert.ok(browserSource.includes("target.pathname === approved.pathname"));
    assert.ok(browserSource.includes("for (const name of ['click', 'auxclick', 'contextmenu'])"));
    const guardStart = browserSource.indexOf('        const protectLink = (event) => {');
    const guardEnd = browserSource.indexOf('\n        };', guardStart);
    assert.ok(guardStart > 0 && guardEnd > guardStart);
    // Execute just the pure link predicate against plain event objects. This
    // does not instantiate Host, a document, DOM, browser, iframe or UI.
    const guard = new Function(`${browserSource.slice(guardStart, guardEnd + 11)}\nreturn protectLink;`)();
    for (const [href, preventedExpected, stoppedExpected] of [
        ['#node', false, false], ['#', false, false],
        ['javascript:void(0)', true, false],
        ['javascript:alert(1)', true, true], ['javascript:void(0);alert(1)', true, true],
        ['https://example.com', true, true], ['/model-viewer-data/model/file.onnx', true, true],
        ['blob:local-download', true, true], ['mailto:test@example.com', true, true],
        ['file:///C:/private', true, true], ['data:text/html,test', true, true], ['', true, true], [null, true, true]
    ]) {
        let prevented = 0;
        let stopped = 0;
        const event = {
            target: { closest(selector) { assert.equal(selector, 'a[href]'); return { getAttribute(name) { assert.equal(name, 'href'); return href; } }; } },
            preventDefault() { prevented++; }, stopImmediatePropagation() { stopped++; }
        };
        guard(event);
        assert.equal(prevented, Number(preventedExpected), String(href));
        assert.equal(stopped, Number(stoppedExpected), String(href));
    }
    guard({ target: { closest() { return null; } } }); // Non-anchor node/pan target.
    // Run the actual upstream Sidebar class against small plain event-target
    // objects. Dispatch capture before its real bound target callback: this
    // catches a navigation guard preventing Find/Model details from closing.
    // No browser, DOM implementation, iframe, model load or UI automation.
    const viewSource = fs.readFileSync(path.join(assets, 'view.js'), 'utf8');
    const sidebarStart = viewSource.indexOf('view.Sidebar = class {');
    const sidebarEnd = viewSource.indexOf('\nview.Control = class {', sidebarStart);
    assert.ok(sidebarStart > 0 && sidebarEnd > sidebarStart);
    const Sidebar = new Function('view', `${viewSource.slice(sidebarStart, sidebarEnd)}\nreturn view.Sidebar;`)({});
    const html = fs.readFileSync(path.join(assets, 'index.html'), 'utf8');
    const closeMatch = html.match(/<a id="sidebar-closebutton"[^>]*href="([^"]*)"/);
    assert.ok(closeMatch, 'Actual close button must be present');
    const targets = new Map();
    const makeTarget = (id) => ({
        id, style: {}, listeners: new Map(), focused: false,
        addEventListener(type, handler) { this.listeners.set(type, handler); },
        removeEventListener(type, handler) { if (this.listeners.get(type) === handler) this.listeners.delete(type); },
        replaceChildren(...children) { this.children = children; },
        cloneNode() { return makeTarget(id); },
        parentNode: { replaceChild(replacement) { targets.set(id, replacement); } },
        focus() { this.focused = true; },
        getAttribute(name) { assert.equal(name, 'href'); return closeMatch[1]; }
    });
    for (const id of ['sidebar', 'sidebar-content', 'sidebar-closebutton', 'sidebar-title', 'target']) targets.set(id, makeTarget(id));
    const documentEvents = makeTarget('document');
    documentEvents.getElementById = (id) => { assert.ok(targets.has(id), id); return targets.get(id); };
    const sidebar = new Sidebar({ document: documentEvents });
    let sidebarCloses = 0;
    for (const title of ['Find', 'Model details']) {
        const content = { element: {}, render() {}, deactivate() { sidebarCloses++; } };
        sidebar.open(content, title);
        assert.equal(targets.get('sidebar').style.opacity, 1);
        assert.equal(sidebar._stack.length, 1);
        const anchor = targets.get('sidebar-closebutton');
        let prevented = false;
        let stopped = false;
        const event = {
            // Emulate a nested icon target resolving to the actual anchor.
            target: { closest(selector) { assert.equal(selector, 'a[href]'); return anchor; } },
            preventDefault() { prevented = true; },
            stopImmediatePropagation() { stopped = true; }
        };
        guard(event);
        if (!stopped) anchor.listeners.get('click')(event);
        assert.equal(prevented, true, `${title}: neutral JavaScript URL must never evaluate`);
        assert.equal(stopped, false, `${title}: capture must allow the actual close callback`);
        assert.equal(sidebar._stack.length, 0, `${title}: actual sidebar state must close`);
        assert.equal(targets.get('sidebar').style.opacity, 0);
        assert.equal(targets.get('target').style.width, '100%');
        assert.equal(targets.get('target').focused, true);
        assert.equal(anchor.listeners.has('click'), false);
    }
    assert.equal(sidebarCloses, 2);
    console.log(JSON.stringify({
        passed: true, parser: 'Netron 9.3.2 ONNX', fixture_bytes: fixture.length,
        operators: ['Relu'], input: 'float32[1,3]', output: 'float32[1,3]',
        non_onnx_rejected: true, worker_asset_mount: true, anchor_navigation_guard: true,
        actual_sidebar_close_capture_dispatch: ['Find', 'Model details'], neutral_js_default_prevented: true,
        sibling_reads: fetches,
        browser_or_dom: false, inference: false
    }));
}
main().catch((error) => { console.error(error); process.exitCode = 1; });
