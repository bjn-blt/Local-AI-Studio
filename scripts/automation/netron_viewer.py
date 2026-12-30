"""Offline static Netron viewer gated to registered ONNX components only.

The queue owns HTTP/ranges. This module never starts Netron's broad directory
server, imports model code, converts a model, or runs inference. Netron's browser
loader holds the whole model ArrayBuffer, so admission is intentionally bounded.
"""
import hashlib
import html
import json
from pathlib import Path
import re
import threading
import urllib.parse

import psutil
from model_registry import REGISTRY,IDENTIFIER

from platform_runtime import ROOT
VERSION='9.3.2'
ASSET_ROOT=ROOT/'apps/netron'/VERSION/'assets'
MAX_MODEL_BYTES=384*1024**2
MIN_FREE_RAM=2*1024**3
_cache={}
_lock=threading.RLock()
_asset_manifest=None
HEADERS={
    'Content-Type':'text/html; charset=utf-8',
    'Content-Security-Policy':"default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; worker-src 'self' blob:; frame-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'",
    'X-Content-Type-Options':'nosniff','X-Frame-Options':'SAMEORIGIN','Referrer-Policy':'no-referrer',
    'Cross-Origin-Resource-Policy':'same-origin','Cache-Control':'no-store',
}


def _verified(path,expected):
    if path.resolve()!=path.absolute() or path.is_symlink():raise ValueError('Viewer file path changed')
    stat=path.stat()
    if not path.is_file() or stat.st_size!=expected['bytes']:raise ValueError('Viewer file changed or is unavailable')
    key=(str(path),stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns,expected['sha256'])
    with _lock:
        if key not in _cache:
            digest=hashlib.sha256()
            with path.open('rb') as source:
                for block in iter(lambda:source.read(1024**2),b''):digest.update(block)
            after=path.stat()
            if digest.hexdigest()!=expected['sha256'] or (after.st_size,after.st_mtime_ns,after.st_ctime_ns)!=(stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns):raise ValueError('Viewer file failed its integrity check')
            if len(_cache)>512:_cache.clear()
            _cache[key]=True
    return path


def asset(name):
    """Resolve only the pinned extracted static allowlist, never model paths."""
    global _asset_manifest
    if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,150}',name):raise ValueError('Invalid viewer asset')
    if _asset_manifest is None:
        with _lock:
            report=json.loads((ROOT/'reports/netron-viewer-install.json').read_text(encoding='utf-8'))
            if report.get('version')!=VERSION:raise ValueError('Viewer installation version changed')
            _asset_manifest={entry['name']:entry for entry in report['files']}
    if name not in _asset_manifest:raise ValueError('Unsupported viewer asset')
    path=ASSET_ROOT/name
    if path.parent.resolve()!=ASSET_ROOT.absolute():raise ValueError('Viewer asset folder changed')
    return _verified(path,_asset_manifest[name])


def component(identifier,role):
    """Resolve/hash one registered ONNX component; no unregistered siblings."""
    if not isinstance(identifier,str) or not IDENTIFIER.fullmatch(identifier) or not isinstance(role,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}',role):raise ValueError('Choose a registered model and component')
    _,models,_=REGISTRY.manifests()
    item=models.get(identifier)
    if not item:raise ValueError('Unknown registered model')
    entry=next((entry for entry in item['components'] if entry['role']==role),None)
    if not entry:raise ValueError('Unknown registered model component')
    path=REGISTRY.local_path(entry['path'])
    if path.suffix.lower()!='.onnx':raise ValueError('The graph viewer supports actual registered ONNX graphs; use the tensor explorer for other formats')
    if entry['bytes']>MAX_MODEL_BYTES:raise ValueError('This ONNX file exceeds the 384 MiB browser-viewer limit; use its bounded tensor overview')
    if psutil.virtual_memory().available<MIN_FREE_RAM:raise ValueError('Free at least 2 GiB RAM before opening an ONNX graph; this does not affect queued tasks')
    return _verified(path,entry)


def viewer(identifier,role):
    """Return (HTML bytes, security headers) for one fixed registered graph."""
    path=component(identifier,role)
    text=asset('index.html').read_text(encoding='utf-8')
    quoted_id=urllib.parse.quote(identifier,safe='');quoted_role=urllib.parse.quote(role,safe='');quoted_name=urllib.parse.quote(path.name,safe='')
    file_url='/model-viewer-data/'+quoted_id+'/'+quoted_role+'/'+quoted_name
    meta='\n'.join(['<meta name="type" content="Studio">',f'<meta name="version" content="{VERSION}">',
                    '<meta name="file" content="'+html.escape(file_url,quote=True)+'">',
                    '<meta name="identifier" content="'+html.escape(path.name,quote=True)+'">',
                    '<meta name="name" content="'+html.escape(identifier+' · '+role,quote=True)+'">'])
    text,count=re.subn(r'<meta name="version" content="[^"]*">',lambda _:meta,text,count=1)
    if count!=1:raise ValueError('Viewer HTML version marker changed')
    # All loader modules and relative assets use the dedicated allowlisted mount.
    text=text.replace('href="grapher.css"','href="/model-viewer-assets/grapher.css"').replace('src="index.js"','src="/model-viewer-assets/index.js"')
    text=text.replace('href="favicon.ico"','href="/model-viewer-assets/favicon.ico"').replace('href="icon.png"','href="/model-viewer-assets/icon.png"')
    text=text.replace('<title>Netron</title>','<title>Registered ONNX graph · Local AI Studio</title>')
    # Disable direct navigation links; browser.Host.openURL is disabled as well.
    text=re.sub(r'href="https?://[^"]*"','href="#"',text)
    return text.encode('utf-8'),dict(HEADERS)


def information(identifier,role):
    path=component(identifier,role)
    return {'viewer':'Netron','version':VERSION,'format':'onnx','bytes':path.stat().st_size,
            'url':'/model-viewer/'+urllib.parse.quote(identifier,safe='')+'/'+urllib.parse.quote(role,safe='')+'/',
            'local_only':True,'inference':False,'whole_file_in_browser':True,
            'note':'Actual ONNX operators and tensor connections. Browser memory holds the model; close the graph to release it. No inference, conversion or training.'}
