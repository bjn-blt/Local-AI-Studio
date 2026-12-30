# Models, controls and internal structure

Open **Models and Automations → Models** for Manage models, Explore models and
Load your own model. These open Model library, Architecture and layers, and
Import weights respectively.
Explore models includes the tensor explorer and Graph canvas entry; a selected
ONNX component also offers Open graph screen. The sibling **Automations** section
is its own dropdown containing the n8n controls.

The Models and architecture window has three tabs: **Model library**,
**Architecture and layers**, and **Import weights**. Architecture and layers
shares one model/component selection between a folded architectural explanation
and the actual stored tensor explorer; it also provides Graph canvas access.

Install an engine and compatible weights from the [model library](native-installation.md#add-engines-and-models) first. Use the Model menu in Create something. Generation settings exposes bounded
inference controls for the chosen architecture. Temperature/top-p change text
sampling; diffusion steps, guidance, sampler and noise schedule change denoising.
The speech choices expose their actual voice/noise/volume controls. These controls
do not train, fine-tune, modify neural layers or rewrite pretrained weights.

Architecture and weights explains the execution components, limits, license and
provenance. Stored tensor structure reads actual safetensors/GGUF headers and
small configurations: tensor counts, parameter counts, shapes and data types.
It does not load tensor values, trace live activations or certify model quality.
The counts describe stored tensors and cannot be used as a VRAM requirement.

| Task | Optional model choices |
|---|---|
| Text and image understanding | Qwen 3.5 4B and 2B |
| Image | SDXL-Lightning separately distilled 4-step and 8-step checkpoints |
| Short video | LTX 2B 0.9.8 FP8 and 0.9.6 distilled |
| Music | ACE-Step 1.5 turbo and base, with the Qwen 1.7B planner |
| Speech | Kokoro 82M, Piper LJSpeech-high and Kitten Nano |
| Transcription | Whisper small and large-v3-turbo |
| Embedding search | Qwen3-Embedding 0.6B and Nomic Embed v1.5; indexes are model-specific |
| Image to 3D | Hunyuan3D mini turbo and fast, untextured geometry |
| Upscale | RealESRGAN x2plus and x4plus |
| Structured decisions | Laya multilingual and English (English has a 512-token limit) |
| Short summary | Experimental NCM XSum and a clearly labeled Qwen autoregressive alternative |

The complete video task has independent model/tuning choices for planning,
images, animation, narration, transcription and music. Resume verifies the same
weights, controls, topic, style and cached artifacts. It assembles short scenes;
it does not generate a single uninterrupted minutes-long shot. Recolor and mesh
cleanup are deterministic utilities and have no invented model alternatives.

Manage models can disable a model for new tasks without deleting weights or
changing captured jobs. Requeue retains original model IDs and controls. Changed
or missing weights/manifests are rejected rather than silently substituted.

Weights are the pretrained numerical values a model learned. **Import weights**
adds an already-downloaded compatible file as another Studio choice. It does not
download, train or convert the model. Studio copies the file into managed model
storage, checks its format and hash, and preserves the original file.

The guided form accepts complete four-channel SDXL safetensors and supported
single text-only GGUF up to 6B stored parameters. Choose a compatible preset,
drop or browse for the weight file, and supply a readable name and its actual
license. The preset supplies existing runtime settings and limits; matching its
sampling requirements matters for SDXL. GGUF imports check actual tensor-data
bounds and alignment; malformed, truncated or unrecognized encodings are rejected
before registration. GGUF imports remain text-only even when
the base preset also has vision. New weights are not automatically selected for
the creation draft and are not inferred or quality-tested by importing.

For this browser-based local workflow, a file picker/drop with a verified managed
copy is the supported integration path. No arbitrary local-path input or
automatic executable/model-code loading is offered. Other architectures, LoRAs,
partial SDXL components and arbitrary ONNX/PyTorch models need a reviewed adapter.

Advanced options retain editable registry identity/description and optional JSON
pack metadata for experienced users. A JSON manifest is no longer required for
ordinary imports. Existing metadata uses this form:

```json
{
  "template_id": "sdxl-lightning-4step",
  "id": "my-sdxl-model",
  "name": "My SDXL model",
  "license": "Record the actual model license here",
  "files": [{"role": "checkpoint", "name": "my-model.safetensors"}]
}
```

For GGUF, use a compatible text model template and role `model`. A fresh local
Ollama tag is created; old tags and weights are preserved. Imports are streamed,
checked and hashed; no command, Python module, custom node or executable is
accepted from the manifest. The 10 GB individual limit and 75 GiB disk reserve
remain in force. A matching architecture/file extension is not a quality or
hardware guarantee. Unknown architectures need a reviewed adapter; Studio cannot
automatically run every model released on the internet.

Other registered families use the fixed adapter and complete component manifest
in `scripts/automation/model_registry.py`. Adding compatible weights there is an
advanced reviewed integration, not an unrestricted executable-plugin loader.
Keep original manifest IDs immutable and use a new ID for changed weights.

Search accepts an uploaded JSON index with `documents` (unique `id` and `text`).
An index made with another embedding model is rebuilt separately from its original
documents; it is never queried with incompatible vectors. On a fresh package,
the optional default corpus describes Studio features rather than personal data.

All model jobs share the sequential GPU guard. Models unload after queue jobs;
idle zero VRAM is normal. CUDA handles supported neural operators while tokenizing,
file handling, media assembly and some control operators still use CPU and RAM.
Available RAM must stay above the existing safety thresholds. Small validation
runs prove execution only; generated facts, lyrics, music and geometry need review.

The [visual model explorer](model-explorer.md) adds actual stored tensor maps,
searchable shapes/data types, weight-storage comparisons and local Netron ONNX
graphs. It is read-only and does not change the model selected for a task.
The separate Graph canvas now includes all installed registered models:
computation graphs for supported ONNX, stored tensor groups for safe weight
formats, and explicit component metadata for opaque formats and pipelines.
