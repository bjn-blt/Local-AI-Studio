# Local ONNX graph viewer

The model explorer can open a registered ONNX component in an offline Netron
9.3.2 viewer. It displays the operators, tensor connections, stored parameters,
declared shapes, nested graphs and functions present in that file. This is a
view of the saved architecture. It does not run inference, reveal live
activations, measure quality, train a model, or modify its weights. Shape hints
are not measurements from a real input.

Open the graph explicitly when needed and close it afterward. Netron downloads
the entire model into the browser's memory; its loader does not stream tensor
pages with HTTP ranges. Studio therefore admits ONNX files up to 384 MiB and
requires at least 2 GiB available system RAM before opening the viewer or model
data endpoint. If RAM is insufficient, opening the graph is refused; queued
tasks are unchanged. A browser can use considerably more memory than the
model's file size. The lightweight tensor and operator overviews remain useful
when a full graph is too large. Closing the graph removes its iframe so its
buffers and layout worker can be released by the browser.

Only a registered model ID and an exact registered component role can select a
file. Studio verifies its canonical project location, size and SHA256. The
viewer accepts binary ONNX ModelProto only; it does not open arbitrary URLs,
local file pickers, dropped models, pickle formats, JSON models or ORT files.
External/sibling tensor-data files are not served. Self-contained ONNX files
are supported; an ONNX model that depends on separate data files needs a
separately reviewed integration. Disabling a registered model does not remove
its learning view or delete its weights.

No Netron Python server or new service runs. The existing loopback Studio
server serves the pinned static assets and one fixed selected model endpoint.
The upstream Python directory server is deliberately unused: it reads entire
files and exposes sibling files, which does not match Studio's registered-file
boundary. Model bytes pass through Studio's existing streaming file handler,
including its range support; the Netron browser loader itself requests the
whole file. CSP restricts connections to the same origin, frames and objects
are disabled within the viewer, external host actions are disabled, and the
viewer is served with same-origin framing, no-referrer and no-store headers.
A capture guard blocks click, middle-click and context-menu navigation on
anchors except in-page `#` fragments, including direct operator-documentation
and download links. The exact inert `javascript:void(0)` action used by Netron's
sidebar close button keeps its bound click callback; its default URL evaluation
is still prevented. Other JavaScript URLs remain blocked. Graph node interactions
and panning are unchanged.
Consent, analytics, update checks, URL/gist opening and file-opening event
handlers are disabled in the version-locked browser host. No credentials,
uploads, model conversion or remote requests are required.

## Integration contract

`scripts/automation/netron_viewer.py` exports these helpers:

- `viewer(model_id, role)` returns `(UTF-8 HTML bytes, security headers)`.
- `asset(basename)` returns a SHA256-verified static file from the installation
  receipt's allowlist.
- `component(model_id, role)` returns a verified registered ONNX path, subject
  to the size and free-RAM admission checks. It never resolves a supplied path.
- `information(model_id, role)` describes the explicit viewer link and browser
  memory caveat.

HTTP mounts are `/model-viewer/{id}/{role}/`,
`/model-viewer-assets/{basename}` and
`/model-viewer-data/{id}/{role}/{fixed_filename}`. The final route must compare
the decoded filename with the selected component's exact basename. It must not
serve arbitrary siblings. The model information endpoint is
`/models/{id}/viewer?role={role}`.

## Provenance and maintenance

The official [Netron repository](https://github.com/lutzroeder/netron) and
[PyPI 9.3.2 metadata](https://pypi.org/pypi/netron/9.3.2/json) identify this
MIT-licensed release. The original 3,681,765-byte wheel is retained at
`downloads/netron-9.3.2-py3-none-any.whl`, SHA256
`7350cfbfc72e837729a43239fd69d28292ca837b9f3da3ad86c675a55bd0c400`.
No Python package was installed. Static extraction uses the pinned
`scripts/setup/install-netron-viewer.py` and keeps the 75 GiB SSD reserve.

The 173 assets in `apps/netron/9.3.2/assets` total 28,736,476 bytes. Exactly
three upstream assets are modified: `browser.js` restricts opening/networking
and resolves assets plus its layout worker under the fixed mount; `index.js`
resolves module scripts there; `onnx.js` admits binary ONNX ModelProto only.
Original and modified hashes are in `reports/netron-viewer-install.json`.
`apps/netron/9.3.2/LICENSE` and `STUDIO-NOTICE.txt` retain the
[upstream MIT notice](https://github.com/lutzroeder/netron/blob/v9.3.2/LICENSE)
and identify modifications. The original wheel contains all unmodified
upstream files.

A future package must include the assets, LICENSE, STUDIO-NOTICE and
`reports/netron-viewer-install.json`, because asset admission uses that receipt.
This additive installation leaves the completed 23 October offline archive
untouched.

### Dedicated graph screen and license check, 24 October 2026

`/model-graph` is a separate Studio page containing the actual installed Netron
canvas for eligible ONNX components, with model/component selection, pan/zoom, find, node/model inspection,
focus mode and native fullscreen. It can be opened from the Studio's Graph canvas
link, or with an explicit registered selection from the tensor explorer. The
outer page invokes the pinned viewer's public view methods; it does not fabricate
an SVG execution graph or modify the vendored viewer again. Fullscreen keeps the
same frame instead of reloading its full model buffer. Cleanup calls Netron's
view disposal method before removing the frame. No new service or download.

As of 25 October, the same page lists every installed registered model. A separate
dependency-free SVG canvas shows actual tensor containment for GGUF/Safetensors,
registered metadata for opaque components, and declared stage references for
pipelines. These are clearly labeled structural maps, not exported execution
graphs. The Netron integration itself remains ONNX-only with its original
SHA256, 384 MiB and 2 GiB free-RAM requirements. Larger ONNX files can use bounded
metadata maps. The pinned Netron assets and license notice are unchanged.

The exact upstream [9.3.2 MIT license](https://github.com/lutzroeder/netron/blob/v9.3.2/LICENSE)
was checked again against the installed notice. It permits using, modifying,
embedding and distributing Netron, including commercial software, provided the
copyright and permission notice remain with copies/substantial portions. The
original license remains in `apps/netron/9.3.2/LICENSE`, the modification notice
and pinned provenance are retained, and release packaging already includes both.
The graph screen also links to this version-specific license. Netron's license
does not replace the separate licenses of model weights or other bundled software.

## Validation scope

`scripts/benchmark/test_netron_viewer.py` checks registered-file boundaries,
hash changes, RAM and size admission, generated HTML/security headers, and the
static asset allowlist. `scripts/benchmark/test-netron-parser.cjs` uses the
actual installed Netron modules to parse a generated 109-byte ONNX model with
one Relu operator and declared `float32[1,3]` input/output shapes. It verifies
non-ONNX rejection, fixed worker resolution and link-guard behavior against
plain event objects. The actual upstream Sidebar class is also checked with
capture-before-target dispatch for both Find and Model details: closing clears
the sidebar state and restores graph focus without evaluating the inert URL.
These checks run without a browser, DOM implementation, network
server or inference. Modified JavaScript files also pass syntax checks.

These checks do not certify a browser's visual layout, interactive navigation,
large-graph responsiveness or user-agent memory reclamation. No browser or
native-dialog automation was performed. Integrated API/header/range checks are
reported separately by the Studio integration validation.
