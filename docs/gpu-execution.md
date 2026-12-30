# GPU execution and memory

Studio prefers compatible acceleration for supported tasks. Check the
[platform and model table](native-compatibility.md) before installing an engine.
NVIDIA memory readings describe the current device. A zero reading can be
normal after models unload. Apple Silicon uses shared memory. Unknown metrics
appear as unavailable.

The queue samples GPU use while a task runs. Peaks can include other GPU
applications and miss short spikes. A telemetry failure does not cancel the job.
Refreshing the page leaves the queue running.

## Device selection

- Ollama manages model placement using its native runtime.
- ComfyUI supports the listed CUDA profiles and compatible Apple Silicon image tasks.
- ONNX speech uses an available provider such as CPU, CoreML or CUDA.
- Whisper can use CUDA with a compatible runtime or fall back to CPU in automatic mode.

CPU work and RAM remain necessary for loading, tokenization, preprocessing, unsupported operators, video assembly, exact-mask recoloring and mesh cleanup. GPU-first execution does not mean filling idle VRAM or promising 100% compute utilization for every model. Small models use less memory; CPU or disk work can temporarily limit GPU throughput.

## RAM and model lifetime

Queued model jobs wait when less than 2 GiB system RAM is available, then resume automatically when memory becomes available. They remain cancellable. This unchanged preflight threshold is not a guarantee that every workload fits. Existing worker memory protections remain active. Old failed jobs remain in history and are not automatically retried. No application is automatically closed to obtain RAM.

The helpers also wait if RAM drops during engine startup, before model submission. For queued ComfyUI music, images, video, 3D and upscaling, execution can pause at the backend's existing cancellation checkpoints when available RAM falls below 2 GiB. The queue shows **Waiting for RAM**. Close unused applications; execution resumes from the same in-memory state after at least 2.25 GiB is available for three consecutive one-second checks. The extra headroom prevents rapid pause/resume cycles. Cancel remains available.

A pause retains models, tensors and the current job's RAM/VRAM. It does not release that memory or save a restartable checkpoint to disk. It does not suspend Windows processes, unload live models, close apps or retry the inference. Already-issued native operations must reach a supported checkpoint; individual large allocations and genuine RAM/VRAM exhaustion can still fail. Text and speech inference do not have this ComfyUI pause mechanism; their existing runtime guards remain, while queued helpers share the startup wait.

Recovery waits are bounded to 30 minutes each. Available RAM below 256 MiB for five seconds causes a protective stop. The existing below-1-GiB guard remains if a ComfyUI job cannot acknowledge a cooperative pause. Recovery time is excluded from the helpers' 600-second computation budget; the queue's overall one-hour bound remains. Stop/reboot/crash cannot resume in-memory state. Interrupted or failed jobs can be requeued from the dashboard.

The ComfyUI recovery hook waits at cancellation checkpoints only for Studio
jobs. Other clients remain independent. Heavy jobs run sequentially.

Provider compatibility follows the [ONNX Runtime CUDA documentation](https://onnxruntime.ai/docs/execution-providers/CUDA-ExecutionProvider.html). Ollama placement checks use its [GPU support](https://docs.ollama.com/gpu) and [placement guidance](https://docs.ollama.com/faq).
