# Native compatibility

Native preview packages share the UI, persistent queue, file/result handling,
model library, graph explorer and n8n connector. Engine availability depends on
the operating system, installed runtime, model and hardware. A package for an OS
does not imply that every CUDA-only model can run there.

| Task or component | Windows x64 | macOS Apple Silicon | Intel macOS | Linux x64 | Linux ARM64 |
|---|---|---|---|---|---|
| Studio core, uploads/results, Netron/maps, n8n connector | Yes | Yes | Yes | Yes | Yes |
| Ollama text, vision and embeddings | Compatible GPU/CPU | Metal/CPU | Compatible CPU | Compatible GPU/CPU | Compatible GPU/CPU |
| Kokoro, Piper, Kitten speech | ONNX CPU; CUDA with a compatible provider | CoreML/CPU | CoreML/CPU where available | ONNX CPU; CUDA with a compatible provider | ONNX CPU |
| Whisper transcription | CTranslate2 CUDA/CPU | CPU | CPU | CTranslate2 CUDA/CPU | CPU |
| ComfyUI image/upscaling | CUDA | MPS, macOS 14+ | Pinned runtime unavailable | NVIDIA CUDA | Pinned runtime unavailable |
| Bundled video, music, 3D presets | CUDA | Unavailable | Unavailable | NVIDIA CUDA | Unavailable |
| Laya/NCM research adapters | CUDA | Unavailable | Unavailable | NVIDIA CUDA | Unavailable |
| Complete video pipeline | CUDA stages plus enrolled FFmpeg | Unavailable | Unavailable | CUDA stages plus enrolled FFmpeg | Unavailable |

The installer targets Windows 10/11 x64, macOS 13+ for the core (14+ for the
Apple Silicon ComfyUI wheel set), and glibc Linux. Current native speech wheels
can require a newer OS/glibc than the core; the plan rejects a target without a
matching pinned wheel. Intel macOS speech uses its own older compatible ONNX
Runtime/CTranslate2 wheel set. musl/Alpine and Windows ARM64 are not supported by
this release. Folder dialogs use the Windows shell, macOS native chooser, or
Zenity/KDialog on a Linux desktop. Linux without those tools can use default
output folders; selecting input files still uses the browser's native picker.

GPU drivers belong to the host and are not installed or upgraded by Studio.
Existing Windows `C:\AI` keeps its strict CUDA defaults; fresh installs prefer
compatible acceleration for supported tasks and clearly report CPU use.
Explicit accelerator requests refuse a missing provider. macOS shared system
memory is not presented as a fictional dedicated VRAM counter. ComfyUI CPU use
requires an explicit local `backend: "cpu"` configuration and may be impractical
for large models; the bundled media presets are intended for their listed GPUs.

All native installs retain the 75 GiB free-disk reserve and model-loading RAM
guards. Real model inference on each target GPU is a separate hardware
acceptance check; simulated platform branches and software fixtures do not
certify model quality or GPU drivers.

## Optional media assembly

Studio does not redistribute a third-party FFmpeg binary in the small release.
For complete video on supported CUDA hosts, install FFmpeg separately from a
source appropriate to your OS and its license requirements, then enroll the
existing pair with the installation's Python:

```sh
python scripts/native/configure_media.py --ffmpeg /absolute/path/to/ffmpeg --ffprobe /absolute/path/to/ffprobe
```

Windows executable paths end in `.exe`. Enrollment records SHA-256 identities,
changes no global PATH and refuses to switch an existing selection silently.
Both binaries are reverified before assembly. Other tasks do not require this
optional configuration. The existing workstation retains its original verified
FFmpeg receipt and binaries.

## Release acceptance

Windows software fixtures, isolated fresh-source checks and any recorded Linux
WSL checks are development evidence. The GitHub Actions matrix runs separately
on five native architectures and retains its artifacts/reports. macOS clean
installation, desktop-picker gestures, signing/notarization and target GPU
inference must be verified on suitable machines before calling this a stable
cross-platform release. The current package version is a preview.
