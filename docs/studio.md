# Local AI Studio

Start Studio from the [launcher for your operating system](native-installation.md).
Open [the local dashboard](http://127.0.0.1:8002) in your browser. The service
continues running when you close the browser or terminal. Start it again after
restarting the computer.

A fresh installation has no model weights. Under **Models and Automations →
Models → Manage models → Install engines and models**, install the engine for
your task and a compatible model. Choose the task in **Create something** and
fill in the fields. Required file inputs are visible. Optional attachments are
under an Add control. Media saves to a new task folder under `outputs` unless
you choose another folder. Text, transcription and search results appear in the
queue without a save dialog.

## Task queue

The task queue stays within a scrollable panel. Click a row to open its details/results, use Search and the status filter to narrow recent tasks, or Collapse all to fold details. The default view searches the latest forty tasks; Today and Yesterday use local-calendar execution dates and offer bounded history pages. Nothing is deleted. Media in use stays visible when filtering, and polling preserves player state and row expansion. Less-used generation controls are under Advanced settings; these values are still included when a job is submitted.

Task states use distinct colors while retaining their text labels: green for completed, red for failed, orange for cancelled, purple for interrupted, blue for active/running, pale blue for queued, and yellow for waiting for RAM or cancellation in progress. The selected status filter uses the same colors; native dropdown rendering may vary by browser/Windows theme.

Expanded failed, cancelled and interrupted tasks have **Requeue**. It creates a new FIFO job using the original recorded settings and verified attachments; the original task and its outputs remain intact. Previously selected storage is reused within the same granted task folder, with no overwrites. If an original attachment or folder is unavailable, no job is submitted: **Restore form** restores the recorded fields so you can reattach previous files and choose a folder. Legacy file inputs without a recorded content hash require reattachment. Requeue never runs automatically and does not erase another draft in the create form.

**Estimated run** appears before submission and in queue rows. It includes model loading, considers parameters such as resolution, frames, music length, output tokens and scene count, and uses compatible successful local runs when available. It is a broad planning range, not a countdown or guarantee, and excludes queue/RAM waits. Hover the estimate for its basis and limitations. Without input media metadata, transcription initially assumes about 30 seconds of audio; upscale/recolor image size is unknown. Checkpoint reuse may shorten a pipeline substantially. Estimates perform no inference or file uploads.

Acceleration depends on the model, the installed runtime and the [host platform](native-compatibility.md). Zero memory is normal after models unload. The resource card shows current compute/state; new job rows retain sampled GPU peaks. Queued model jobs wait for at least 2 GiB free RAM. See [GPU execution](gpu-execution.md) for device selection, CPU utility stages and memory limits.

If memory falls during startup or a supported ComfyUI operation, the job can show **Waiting for RAM**. Close unused applications; it continues automatically after at least 2.25 GiB remains free for three checks. Its row stays cancellable. The current work stays in memory, so the pause does not free the job's own RAM. Recovery has a 30-minute wait limit and a critical-memory stop; genuine out-of-memory errors may still fail. Existing failed tasks need one new submission.

Below the hardware cards, Top RAM users shows the three largest groups by executable. Hover over a group for its executable name and process count. Values are estimated working sets, include shared pages and do not equal the memory that closing an app would free. The list refreshes about every 10–15 seconds. Cards also show the model RAM threshold, GPU temperature when available, and free space above the 75 GiB disk reserve. This display has no process controls.

## Working with media

On compatible CUDA hosts, **Complete video** assembles a scene plan, images,
short video clips, English narration, subtitles and background audio. Enroll
[FFmpeg and ffprobe](native-compatibility.md#optional-media-assembly) first.
Short motion clips may loop to fit narration. Disable animation for still scenes
or music for a video without a generated soundtrack.

Use `fast` for 768×512 images/384×256 17-frame motion, `balanced` for 1024×576 images/512×320 49-frame motion. `quality` currently aliases balanced, the highest tested sizes. It does not improve the model or justify a second benchmark ranking.

The GUI supports text/vision, images, video, speech synthesis/transcription, music, 3D, upscaling, semantic search, exact-mask recoloring and cleanup of this project's native voxel 3D exports. Prompt, topic, speech, search, lyrics and optional style fields start blank; numeric and preset controls keep their initial settings. File fields use **Drop a file or browse**; there are no path text fields. Attachments are checked for their role, format and size. Images use PNG/JPEG/WebP, transcription accepts common audio/video files, mesh cleanup accepts GLB, and saved stories/search indexes accept JSON. The supplied search index remains a tiny demonstration, not an index of your personal files.

Two experimental tasks are also available. **Structured decision (Laya)** takes state/context, a question and a decision type. For choice or score, enter 2–12 distinct options/scale levels, one per line; score levels start at zero. For yes/no, leave options empty. It returns the answer and probabilities for inspection; these probabilities can be overconfident. **Short summary (NCM)** takes an English news-style article of at most 512 tokenizer tokens and returns up to 48 tokens, with intermediate concept levels in its JSON result. The first real NCM trial invented a cost and repeated a word, so use it to explore the architecture, not for reliable factual summaries. Both use on-demand CUDA workers and display their answers directly; saving is optional afterward.

**Choose save folder…** optionally opens a native folder dialog where supported. Cancel keeps the draft and any previous folder choice intact. Submitting without a selected folder creates a unique task folder under `outputs`; **Use default folder** clears an earlier choice. Text and other readable results still do not request a save folder. A named task subfolder holds **Inputs** and **Results**. Input originals are copied, never moved; existing files are never overwritten. Imported inputs stay in your selected folder. Readable tasks have no pre-submission save control: optional text images/search indexes and required transcription audio use private temporary upload sessions, cleaned after completion or cancellation. Original files remain untouched. New engine input copies use `cache/engine-inputs`, and private readable-task uploads use `cache/private-uploads`. You select required files through the file picker or drag/drop; there is no input-path field or required root input folder. Existing `inputs` files are retained for explicit legacy job/CLI references and historical benchmarks. Engine working outputs and pipeline checkpoints stay inside the project for recovery and resume. The 75 GiB project-drive reserve remains enforced.

After a submission is accepted, the same task type stays selected and the form clears its text/attachments, resets numeric and preset settings, and forgets the previous save folder. A green confirmation means the task was added to the queue; it does not mean generation has completed. Failed submissions preserve the draft. Readable answers remain in task history, with **Save results…** available as an optional later export.

Task names use the task type and creation time rather than random IDs. Expanded rows show submitted settings and recorded engine presets, including the original/effective music conditioning, and use descriptive result labels instead of filenames. Historical tasks show the inputs that were actually recorded; missing old preset snapshots are not invented. **Save results** copies a completed task to another chosen folder without inference or overwriting existing files. Artifact capabilities and folder/settings metadata persist in `state/queue/files.sqlite3`; unchanged content keeps its URL and player even when saved elsewhere. Unavailable storage produces a recovery warning while retaining generated results; reconnect the drive or Save results again.

For music, entering actual lyric words enables vocals. The caption is reconciled with the lyrics by removing conflicting instrumental/no-vocal instructions and adding lead-vocal guidance. Untagged lyrics receive a Verse section without rewriting their words; existing structure is preserved. Choose Vocal language and use a few lines for the supported 10–30 seconds. Blank lyrics retain instrumental generation. This improves the conditioning request; word-perfect singing is not guaranteed.

## Local API

Programmatic requests use the same queue. This PowerShell example requires an installed text model.

```powershell
$job = Invoke-RestMethod 'http://127.0.0.1:8002/jobs' -Method Post -ContentType application/json -Body '{"kind":"text","input":{"prompt":"What is 6 times 7?"}}'
Invoke-RestMethod "http://127.0.0.1:8002/jobs/$($job.id)"
Invoke-RestMethod "http://127.0.0.1:8002/jobs/$($job.id)/result"
# Explicitly cancel this submitted job:
# Invoke-RestMethod "http://127.0.0.1:8002/jobs/$($job.id)/cancel" -Method Post -ContentType application/json -Body '{}'
```

`GET /models` lists contracts, required fields, upload extensions, defaults, backends and per-task `file_policy`. `GET /system/resources` returns live readings. `GET /jobs` lists the last forty jobs; individual IDs remain queryable. Results include paths/hashes and persistent `/files/artifacts/<token>` URLs for selected destinations; existing `/artifacts/...` links remain supported. Media supports byte ranges. POST `/storage/choose` with `{kind}` opens the local user dialog; no API accepts an arbitrary destination path. POST `/files/upload?destination=...&kind=...&slot=...&name=...` streams file bytes as `application/octet-stream`, returning an opaque upload token. For readable tasks, POST `/files/prepare` with `{kind}` creates a private input session; use its ID as the upload destination, then submit `{kind,input,upload_session}` to `/jobs`. Unbound sessions can be released with POST `/files/release` and `{upload_session}`. Sessions are task/field scoped and single-use, and grant no output destination. Media submits `{kind,input,destination}`. POST `/jobs/<id>/save` with `{destination}` exports completed outputs without inference. Legacy programmatic requests without a destination and project-relative input paths remain compatible.

POST `/jobs/<id>/requeue` with `{}` retries only a failed/cancelled/interrupted record and returns a new job ID. Unavailable inputs/storage return409 with `missing_inputs`, `retry_input` and `save_folder_required`; no new job is created. POST `/estimate` with `{kind,input}` accepts partial draft parameters, plus optional `attachments:[slot_names]` for presence hints without reading file paths. It returns rough `low_seconds`, `high_seconds`, `basis`, `samples` and `note`. Job summaries also include `estimate` and `can_retry`.

The queue header counts tasks **started today** across all saved history, using
this PC's local calendar date. It includes runs still active or later failed;
never-started queued/cancelled tasks are excluded. Today and Yesterday filters
show execution-day history in pages of 40 with Previous/Next controls. Search
applies to the shown page, and media already in use remains retained.
`GET /jobs` retains its last-40 contract and adds `calendar` counts/boundaries.
`GET /jobs?period=today&offset=0` (or `yesterday`) selects a bounded day page;
`calendar.has_more`, `offset`, `limit` and `matching` describe pagination. These
are local midnight ranges, not rolling 24-hour windows.

Beside Top RAM users, CPU load shows activity between recent polls; its first
sample or a failed reading is unavailable rather than a fabricated zero. Power
shows the reported AC/battery source and charge, when supported. CPU sampling is
shared across HTTP request threads; power refreshes about every 10 seconds.
Both are read-only local readings and change no power settings.

Statuses: queued, running, cancelling, completed, failed, cancelled, interrupted. Validation errors return 400; a full queue (sixteen pending/active jobs) returns 429. Shutdown refuses pending/active work with 409. Cross-origin requests and arbitrary filesystem reads remain rejected.

Aliases: POST `/generate/text`, `/generate/image`, `/generate/video`, `/generate/speech`, `/generate/music`, `/generate/3d`, `/transcribe`, `/search`, `/pipeline` accept the corresponding input object directly. For upscaling/recolor/cleanup use `/jobs` with kinds `upscale`, `recolor`, `mesh_cleanup`. POST `/jobs` accepts `{kind,input}`. Native Ollama/ComfyUI/speech endpoints remain available; direct native calls bypass FIFO scheduling and must be coordinated manually.

## Resuming and stopping

Queue metadata lives in `state/queue/jobs.sqlite3`; requests, logs, progress and results are retained. A crash marks unfinished work interrupted instead of silently repeating inference. A pipeline can be resubmitted with `input.resume` pointing to its saved `story.json`, together with the same topic, scene count and settings. Completed stage files must still match their hashes. Cancellation preserves partial outputs; an active model request may take a moment to stop. Only this queue's worker tree/request is targeted.

Use the **Stop Local AI Studio** launcher or the [native service controls](native-service-controls.md).
Stop refuses to interrupt queued or running jobs. Unrelated processes and
external n8n instances remain untouched.

## Models and Automations

Choose a model and bounded inference settings in the form. Use Models and
Automations to inspect actual tensor headers/configuration, disable choices or
import compatible SDXL/GGUF packs. See [models.md](models.md) for the installed
choices, architecture boundaries and model-specific limits. The complete-video
form captures separate choices for each model stage and verifies them on resume.

Use [n8n](n8n-integration.md) with an existing instance or a separately enrolled
local profile. Import an inactive template from `workflows/n8n`, review its
settings and run it from the editor. Stopping the workflow does not cancel a
job already in Studio. Cancel that job separately in the queue.

## Quality boundaries

English TTS is supported; Russian/Kazakh TTS and voice cloning are not provided. Kazakh ASR/translation requires correction, including names and entities. The two-stage translation fallback also failed an entity on the evaluated sample. Image lettering/count/semantic edits can fail; exact-mask recoloring is a deterministic alternative when geometry should stay fixed. 3D cleanup smooths the native voxel result and removes topological cracks, but is not texture generation or a printability guarantee. Generated music/vocals need listening review. These limits do not call for automatic new model downloads or repeated blind retries.


Software regression testing, clean-source export and remaining release checks are described in [testing.md](testing.md) and [release-packaging.md](release-packaging.md).
