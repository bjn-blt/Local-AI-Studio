# Model explorer

Open **Models and Automations → Models → Explore models** for the combined
**Architecture and layers** tab. **Architecture and weights** beside a task's
selected model opens the same view. One model/component selector controls both
the folded Architecture overview and the actual tensor/layer explorer below.
Exploring another model does not change the task draft or its inference settings.

Choose a model and one of its registered components. The explorer reads actual
Safetensors and GGUF headers, ONNX metadata and supported configuration JSON.
It does not load weights into Torch, execute model code, run inference or allocate
GPU tensors. Header inspection checks the registered path and byte size, and
detects files changed while reading. Its displayed SHA256 is the registered
identity, not a claim that header inspection rehashed the entire weight file.

For a dedicated canvas, use **Explore models → Graph canvas** in the same dialog. This opens
a separate local page and preserves the Studio's draft and existing players.
The action sits beside the Model explorer heading, above the shared selectors.
Choose any installed model and click **Load graph**. **All components** opens its
registered component map. Open a component node to explore its stored tensor
groups, or a pipeline stage to visit its configured model. From any component's
**Computation graph** tab, **Open graph screen** selects that component directly;
a pipeline without weight files opens its model-level map. An embedded ONNX
preview is unloaded first to avoid retaining two viewers.

The screen identifies which kind of view is open:

- **ONNX execution graph:** supported registered ONNX components retain the
  actual installed Netron canvas and recorded operator connections.
- **Tensor containment:** GGUF and Safetensors show interactive groups made from
  actual stored names, with shape, dtype, element counts and byte metadata.
  Lines mean containment, not an execution order.
- **Registered component map:** opaque checkpoints/configuration files expose
  their real manifest identity and supported metadata without unpickling them.
- **Configured pipeline components:** links reflect actual declared stage/model
  references, rather than inferred model-to-model dataflow.

Drag to pan, use zoom or Shift/Ctrl + wheel, and select a node to inspect it.
Open groups/components explicitly or double-click them, use breadcrumbs to go
back, and page large structures. **Find** queries stored names/metadata;
**Model details** opens the current registered context. **Actual size** resets
to 100% rather than claiming
to fit every large graph into one screen. **Focus mode** uses the browser window,
and **Fullscreen** requests native browser fullscreen. Escape exits fullscreen.
If the browser refuses that request, focus mode remains available. These display
changes retain the same frame or SVG canvas, model and view state.
**Unload** or closing/navigating away removes the frame and disposes its layout
worker. Browser garbage collection controls when the remaining memory is freed.

- **Layer map:** click a group to explore actual tensor-name prefixes; use
  **Up one group** or **All layers** to navigate. The visual lines mean
  containment, not execution order. Pages show at most 48 groups/tensors.
- **Tensor table:** search names, shapes or data types. Pages show 80 tensors,
  their dimensions, element counts and stored bytes. Raw weight values are not
  loaded or exposed.
- **Computation graph:** every component can open the full graph workspace.
  ONNX components also offer the local MIT-licensed Netron
  viewer. Click nodes to inspect operators, inputs, outputs, attributes and
  declared shapes. This is a stored program, not live activations or an attention
  heatmap. A bounded textual preview also exposes actual main-graph operators
  and producer/consumer edges; nested functions/subgraphs need the full viewer.
- **Configuration, precision and provenance:** inspect registered architecture,
  safe configuration fields, dtype/storage descriptions, graph operator counts
  where present, and theoretical weight-storage sizes at different precisions.
- **Compare models:** compare stored tensor/parameter counts, bytes and data types
  across components. These are storage comparisons, not quality or speed scores.
- **How to read this:** a short glossary explains tensors, components,
  quantization and the difference between a naming hierarchy and a graph.

Stored tensor element counts can include constants and buffers as well as
trainable parameters. Encoded weight bytes exclude activations, KV cache,
workspace, runtime buffers and offloading. They are not a GPU-memory forecast.
ONNX external tensor data is not opened by the metadata reader; unavailable byte
counts are marked. Some safe configuration components have no tensor table.

PyTorch pickle checkpoints (`.pt`/`.pth`), runtime-specific `.bin`, and other
opaque formats remain selectable as registered component maps with their parser
limits stated explicitly. The explorer does not unpickle them or fabricate
neural layers. Safetensors/GGUF files generally store
weights without a recorded computation graph; exporting one would require a
separately reviewed architecture-specific adapter. This feature does not train
or rewrite model layers.

The Netron integration uses pinned local assets on the existing loopback Studio
server, with no separate service, account, telemetry or external model upload.
Only canonical registered ONNX components are served, after full SHA256
verification. The browser loads the whole selected ONNX file, so the viewer
limits it to 384 MiB and requires at least 2 GiB free system RAM. Close the graph,
switch components/tabs or close the dialog to remove its frame. Browser memory
reclamation is controlled by the browser. Existing queue RAM/GPU guards remain
unchanged. See [the local viewer details](netron-viewer.md).

The separate metadata canvas fetches only bounded registered descriptors: 48
nodes per page (renderer cap 80), never raw tensor values. It can inspect models
too large for whole-file Netron loading. Metadata reads check canonical paths,
byte sizes and file changes; registered SHA256 values identify the manifest and
do not mean that opening a component map rehashed every weight file.
`GET /models/{id}/canvas` opens a model map; optional `role`, `parent`, `query`,
`offset` and `limit` select bounded component groups/search. Targets are registered
model IDs and component roles, never arbitrary file paths or remote URLs.

Available engines is now folded and grouped by task with human-readable model
names and availability states. Task and model-tuning checkboxes share a 10 px
gap between the control and its caption, including wrapped labels.

The 23 October full offline archive is preserved. It predates this explorer.
Future release builds include the pinned viewer assets and notices; no large
model or runtime reinstall is required for this UI/metadata addition.
