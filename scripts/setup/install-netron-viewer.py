"""Extract pinned Netron static assets only; no Python installation or server.

3,681,765 download bytes were announced before installation. The source wheel
is retained, SHA256 checked and never imported/executed by this installer.
"""
import hashlib
import json
from pathlib import Path
import shutil
import urllib.request
import zipfile

ROOT=Path(__file__).resolve().parents[2]
VERSION='9.3.2'
WHEEL='netron-9.3.2-py3-none-any.whl'
SIZE=3681765
SHA256='7350cfbfc72e837729a43239fd69d28292ca837b9f3da3ad86c675a55bd0c400'
# Exact earlier Studio assets from this implementation, before fixed worker
# resolution, binary-ModelProto admission and neutral action-link propagation.
# Never replace unknown edits.
PRIOR_PATCH_HASHES={
    'browser.js':{'886013be2c431d12a26bda80a736531428239b1a4585874637bf041da903c4fc',
                  'b1bdc7da865b71670a3d6247f3bf34d845441557c7ef4ee46ef383ac5530c00a',
                  '2e068252958221e6a7b8ac93d8122676e67d6459d8690f993bc85796dfd1c647'},
    'onnx.js':{'14e941e1c73e3eceffb8afce5c38c275a96ebd2206fc74851776658ffc265593'},
}
URL='https://files.pythonhosted.org/packages/5f/7e/c0831c9d4d9e46ad1c17cfaa9241378dde36a3c5c26026cac5dcb5cd3b03/'+WHEEL
LICENSE='''MIT License

Copyright (c) Lutz Roeder

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:
The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.
THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
'''


def digest(data):return hashlib.sha256(data).hexdigest()


def replace_once(text,old,new):
    if text.count(old)!=1:raise ValueError('Pinned Netron source patch no longer matches')
    return text.replace(old,new,1)


def patch_browser(text):
    text=replace_once(text,'        this._view = view;\n        const age = async () => {','''        this._view = view;
        // Scope navigation protection to this viewer document. Graph pan/node
        // interactions are unchanged; only actual anchor navigation is guarded.
        const protectLink = (event) => {
            const target = event.target;
            const anchor = target && typeof target.closest === 'function' ? target.closest('a[href]') : null;
            if (anchor) {
                const href = anchor.getAttribute('href');
                if (typeof href !== 'string' || !href.startsWith('#')) {
                    event.preventDefault();
                    // Netron binds its sidebar close callback to this exact
                    // inert action URL. Block its URL evaluation, but let the
                    // bound callback run; every other URL stays blocked.
                    if (href !== 'javascript:void(0)') {
                        event.stopImmediatePropagation();
                    }
                }
            }
        };
        for (const name of ['click', 'auxclick', 'contextmenu']) {
            document.addEventListener(name, protectLink, true);
        }
        const age = async () => {''')
    text=replace_once(text,'        await age();\n        await consent();\n        await telemetry();\n        await capabilities();',
                      '        // Studio offline mode: no age gate, cookies, telemetry or remote calls.')
    # Exit before all URL/gist/file-picker/drop handlers. Pan/zoom, graph
    # navigation and tensor details belong to View and remain unchanged.
    needle='        const window = this.window;\n        const document = this.document;\n        const search = window.location.search;'
    text=replace_once(text,needle,'        return; // Only the registered model selected by Studio may open.\n'+needle)
    text=replace_once(text,'    async execute(name /*, value */) {\n        switch (name) {',
                      "    async execute(name /*, value */) {\n        if (name === 'open' || name === 'report-issue') return;\n        switch (name) {")
    text=replace_once(text,'    openURL(url) {\n        const window = this.window;\n        window.location = url;\n    }',
                      '    openURL(/* url */) {\n        // External navigation is disabled in the local registered-model viewer.\n    }')
    text=replace_once(text,"        return new window.Worker(`${id}.js`, { type: 'module' });",
                      "        return new window.Worker(this._url(`${id}.js`), { type: 'module' });")
    start=text.index('    _url(file) {');end=text.index('\n    async _openModel',start)
    text=text[:start]+'''    _url(file) {
        return new URL(file, `${this.window.location.origin}/model-viewer-assets/`).href;
    }
''' + text[end:]
    needle='    async _request(url, headers, encoding, callback, timeout) {\n        const window = this.window;'
    text=replace_once(text,needle,'''    async _request(url, headers, encoding, callback, timeout) {
        const window = this.window;
        const target = new URL(url, window.location.href);
        const approved = new URL(this._meta.file[0], window.location.origin);
        if (target.origin !== window.location.origin ||
            !(target.pathname.startsWith('/model-viewer-assets/') || target.pathname === approved.pathname)) {
            throw new Error('Only local viewer assets and the selected registered ONNX file may be read.');
        }''')
    return '// Modified for Local AI Studio: offline registered-ONNX viewer; see STUDIO-NOTICE.txt.\n'+text


def install():
    if shutil.disk_usage(str(ROOT)).free-40*1024**2<75*1024**3:raise ValueError('Keep at least 75 GiB free')
    source=ROOT/'downloads'/WHEEL;source.parent.mkdir(exist_ok=True)
    if not source.exists():
        temporary=source.with_suffix('.whl.part')
        with urllib.request.urlopen(URL,timeout=30) as response,temporary.open('xb') as output:
            while data:=response.read(1024**2):output.write(data)
        temporary.rename(source)
    raw=source.read_bytes()
    if len(raw)!=SIZE or digest(raw)!=SHA256:raise ValueError('Pinned Netron wheel verification failed')
    target=ROOT/'apps/netron'/VERSION;assets=target/'assets';assets.mkdir(parents=True,exist_ok=True)
    if assets.resolve()!=assets.absolute():raise ValueError('Netron asset folder changed')
    allowed={'.html','.js','.json','.css','.ico','.png','.svg','.woff','.woff2','.ttf'}
    files=[];patches=[]
    with zipfile.ZipFile(source) as archive:
        for name in archive.namelist():
            parts=Path(name).parts
            if len(parts)!=2 or parts[0]!='netron' or Path(parts[1]).suffix not in allowed:continue
            if '/' in parts[1] or '\\' in parts[1] or ':' in parts[1] or parts[1] in ('.','..'):raise ValueError('Invalid Netron asset name')
            data=archive.read(name);original=digest(data)
            if parts[1]=='browser.js':data=patch_browser(data.decode('utf-8')).encode('utf-8')
            elif parts[1]=='onnx.js':
                text=data.decode('utf-8');start=text.index('            const entries = [');end=text.index('            for (const entry of entries)',start)
                text=text[:start]+'            const entries = [onnx.ProtoReader]; // Studio: actual ONNX protobuf only; no pickle/JSON/ORT fallback.\n'+text[end:]
                text=replace_once(text,'                if (reader) {\n                    return context.set(reader.name, reader);',
                                  "                if (reader && reader.encoding === 'binary' && reader.type === 'model') {\n                    return context.set(reader.name, reader);")
                data=('// Modified for Local AI Studio: registered ONNX protobuf only.\n'+text).encode('utf-8')
            elif parts[1]=='index.js':
                text=replace_once(data.decode('utf-8'),"    var base = window.location.href || '';","    var base = window.location.origin + '/model-viewer-assets/';")
                data=('// Modified for Local AI Studio local asset mount.\n'+text).encode('utf-8')
            path=assets/parts[1]
            if path.exists() and path.read_bytes()!=data:
                before=digest(path.read_bytes())
                if before!=original and before not in PRIOR_PATCH_HASHES.get(parts[1],set()):raise ValueError('Existing Netron assets differ; inspect before replacing')
                path.write_bytes(data)
            elif not path.exists():path.write_bytes(data)
            item={'name':parts[1],'bytes':len(data),'sha256':digest(data)};files.append(item)
            if original!=item['sha256']:patches.append({**item,'upstream_sha256':original})
    (target/'LICENSE').write_text(LICENSE,encoding='utf-8')
    notice='Netron '+VERSION+' by Lutz Roeder, MIT.\nLocal AI Studio modifies browser.js, index.js and onnx.js: local URL mount; anchor navigation allowed only for in-page fragments; exact javascript:void(0) action anchors retain their bound callbacks while URL evaluation is prevented; no external URLs, local-file opening, cookies, updates, telemetry or non-protobuf/pickle ONNX fallbacks. No inference/conversion or Python server.\nOriginal pinned wheel retained under downloads; see reports/netron-viewer-install.json for hashes.\n'
    (target/'STUDIO-NOTICE.txt').write_text(notice,encoding='utf-8')
    receipt={'version':VERSION,'studio_patch_revision':'sidebar-close-1','license':'MIT','license_url':'https://github.com/lutzroeder/netron/blob/v9.3.2/LICENSE',
             'source_url':URL,'source_bytes':SIZE,'source_sha256':SHA256,'asset_directory':'apps/netron/'+VERSION+'/assets',
             'files':files,'patched_files':patches,'installed_bytes':sum(item['bytes'] for item in files),
             'python_installed':False,'new_services':False,'model_execution':False}
    report=ROOT/'reports/netron-viewer-install.json';report.write_text(json.dumps(receipt,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({'version':VERSION,'verified':True,'assets':len(files),'installed_bytes':receipt['installed_bytes'],'patched_files':[x['name'] for x in patches]}))
    return receipt


if __name__=='__main__':install()
