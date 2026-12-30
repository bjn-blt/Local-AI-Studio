# Licenses and third-party notices

## Public preview

Local AI Studio's original code and documentation are distributed under the
[MIT License](../LICENSE), copyright © 2026 bjn-blt. Keep that notice with
copies or substantial portions of the software. Upstream licenses and notices
remain in effect for their respective components.

| Component | Source and terms |
|---|---|
| Netron 9.3.2 | The offline viewer includes [Lutz Roeder’s MIT license](../apps/netron/9.3.2/LICENSE) and a [description of local changes](../apps/netron/9.3.2/STUDIO-NOTICE.txt). |
| ComfyUI integration | The three patches in `configs/` include upstream source context. They target [ComfyUI revision 63be2f9](https://github.com/Comfy-Org/ComfyUI/tree/63be2f9b82ad0dac88a7ceaa28a9cf3154125a18) and adjust ACE conditioning, planner selection and memory recovery. See the [upstream GPLv3 license](licenses/ComfyUI-GPL-3.0.txt). |
| KittenTTS | The speech adapter uses token preparation adapted from [KittenML/KittenTTS](https://github.com/KittenML/KittenTTS) 0.8.1 for local ONNX inference. Its download helper and optional language-processing stack are omitted. See the [Apache 2.0 license](licenses/KittenTTS-Apache-2.0.txt). |
| Engines and models | Model weights and inference environments are downloaded separately. Review the license and platform requirements shown for each selection. Studio's MIT license grants no additional rights to third-party models, engines or n8n. |

The small public ZIPs contain the source, installer entry points and viewer.
They exclude model weights, installed Python environments, FFmpeg and n8n.
The installers fetch pinned dependencies after confirmation. Some CI artifacts
also include a pinned [uv distribution](https://github.com/astral-sh/uv/tree/0.13.3).
The release ZIPs built without that option download uv during installation.

## Legacy private Windows backup

The following notes describe the optional offline backup profile. They do not
describe the contents of the public ZIPs.

The older private package is an unsigned Windows x86-64 research workstation. The complete
offline archive is a private installed-files copy. It is not certified for public
redistribution, commercial deployment, model quality or every recipient's hardware.
The smaller core archive contains project source/configuration, without runnable
Python environments or model weights. Neither package contains an NVIDIA driver.

Each recipient must review and accept the actual included licenses before using
the installed software/models. The original workstation owner's approvals do not
accept terms for another person or company. `install_package.ps1 -ShowLicenses`
lists the bundled notices. Installation requires the explicit `-AcceptLicenses`
switch. This switch does not waive any license obligation or territorial/use limit.

| Component | Terms and distribution notes |
|---|---|
| ComfyUI | GPL-3.0; the installed source, license and project patch files are retained. The deployment hook's original source is retained in its required technical backup. |
| FFmpeg 9.0.2 Gyan essentials | GPLv3 static build; original LICENSE/README and exact build configuration/provenance are retained. README identifies FFmpeg commit `946fcce07b`. Complete matching source/build material for all statically included libraries has not been assembled. A bare FFmpeg source tarball would not close this gap. |
| CPython / Python Standalone Builds | Python and dependency license texts in the bundled interpreter tree apply. Python3.12.15 is preserved without system installation. |
| PowerShell 7.6.5 | Original LICENSE and ThirdPartyNotices are retained. No Windows policy, registry, PATH or autostart modification is performed. |
| uv / Ollama | Their original upstream licenses/notices and bundled dependency terms apply. No Ollama user identity is packaged. |
| Python packages, Torch and CUDA/cuDNN runtime components | Their installed `.dist-info` license/notice files and vendor conditions apply. CUDA redistributable scope must be reviewed before onward distribution; this package does not install a Toolkit or driver. |
| SDXL-Lightning | CreativeML Open RAIL++-M; use/redistribution restrictions apply. See `docs/licenses/sdxl-lightning-LICENSE.md`. |
| LTX-Video | LTXV Open Weights License0.X, with use restrictions and separate commercial-license requirements for qualifying larger entities. See the included license. |
| Hunyuan3D mini | Tencent Community terms, including territorial, attribution and other restrictions. Check eligibility in your territory before downloading. See LICENSE and NOTICE. |
| Whisper, Kokoro, ACE-Step and research models | Separate MIT/Apache and model-specific notices are retained. An open source runtime does not override a model's conditions. Additional registered models retain their own files/terms. |
| Piper / LJSpeech | Piper runtime is GPL-3.0. LJSpeech-high voice card declares MIT and training from the public-domain LJSpeech dataset; the included model card records its provenance. |
| Kitten Nano | Apache-2.0 model and runtime source. Studio uses its local ONNX tokenizer/inference protocol without the upstream download helper or optional NLP stack. |
| n8n | Runtime not bundled. Connector code supports an existing instance and a separately enrolled, installed n8n runtime with its own Studio profile. SUL/OEM conditions remain applicable; no editor is embedded or relicensed. Existing data and credentials are excluded. |
| Netron 9.3.2 | The local static viewer retains its MIT license and Studio patch notice. Its pinned asset receipt is included; model files and their separate licenses are not supplied by the viewer. |

The project does not claim ownership of third-party code, models, trademarks or
generated user content. A release has no purchased signing certificate and is not
uploaded or published automatically. SHA-256 manifests detect damaged/changed
bytes; they are not a publisher signature or proof that an untrusted sender is safe.

Primary distribution references:

- [ComfyUI license](https://github.com/Comfy-Org/ComfyUI/blob/master/LICENSE)
- [FFmpeg licensing and corresponding-source guidance](https://ffmpeg.org/legal.html)
- [Gyan build/source provenance](https://www.gyan.dev/ffmpeg/builds/)
- [Python Standalone Builds distribution/license metadata](https://docs.astral.sh/python-build-standalone/distributions/)
- [NVIDIA CUDA license and redistribution terms](https://docs.nvidia.com/cuda/eula/)

Review third-party source, notices and redistribution terms separately before
sharing any offline backup. The installer performs no publication.
