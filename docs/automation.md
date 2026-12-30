# Automation interfaces

Use the persistent Studio queue at **http://127.0.0.1:8002** for normal automation.
The queue captures model/settings selections and coordinates one heavy job at a
time through the same resource, file and cancellation guards as the web UI.
Start it through the [native launcher](native-installation.md#start-and-stop).

## Submit and inspect a task

```powershell
$request = @{kind='text'; input=@{prompt='What is 6 times 7?'}} | ConvertTo-Json -Depth 8
$job = Invoke-RestMethod 'http://127.0.0.1:8002/jobs' -Method Post -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($request))
Invoke-RestMethod "http://127.0.0.1:8002/jobs/$($job.id)"
Invoke-RestMethod "http://127.0.0.1:8002/jobs/$($job.id)/result"
```

The result route is ready only after completion. Do not treat queue acceptance as
completed output. Jobs may wait for RAM; normal polling does not cancel them.

| Route | Purpose |
|---|---|
| `GET /health` | Queue readiness and active-task state |
| `GET /models` | Task contracts, defaults, required fields and upload policy |
| `GET /model-catalog` | Registered model choices and inference controls |
| `GET /jobs` | Recent tasks and calendar counts; Today/Yesterday support bounded paging |
| `POST /jobs` | Submit `{kind,input}` with optional captured file/destination session |
| `GET /jobs/<id>` and `/result` | Progress, settings, status and result |
| `POST /jobs/<id>/cancel` | Request cancellation |
| `POST /jobs/<id>/requeue` | New task from a failed/cancelled/interrupted record's verified inputs |
| `POST /estimate` | Rough run-time range without inference or uploading files |
| `GET /system/resources` | Local resource readings |

See [Studio](studio.md) for exact file fields, supported task kinds, status
responses, API aliases and pipeline resume rules. Use the model registry's fixed
adapter choices; a manifest cannot introduce arbitrary commands or model code.

## Files and results

The browser uses file pickers and drag/drop. Uploaded originals are preserved;
managed copies are scoped to the task. File-producing tasks can choose a native
save folder, or use the default `C:\AI\outputs`. Readable tasks such as text and
transcription do not require an output-folder choice.

API file sessions are prepared using `/files/prepare` or a destination returned by
`/storage/choose` or `/storage/default`. Stream bytes to `/files/upload` and use
the returned opaque upload reference with its task session. Arbitrary filesystem
destination strings are not accepted. Results expose registered artifact URLs
with byte-range support; `/jobs/<id>/save` can copy completed results to a newly
chosen destination without regeneration or overwrite. Legacy project-path calls
remain for compatibility; new UI workflows do not require an `inputs` folder.

## n8n

Open **Models and Automations → Automations** for guided instance selection,
inactive workflow templates and manual/API import. Studio supports an existing
n8n instance and a separate optional Studio-owned profile. It never starts/stops
or reads the existing instance's local profile. The owned profile has previously
executed a queued deterministic task; this does not establish every external
authentication/deployment configuration.

The current workflow examples in `workflows/n8n` submit queued jobs and poll their
status. Import creates a new inactive workflow; users review and run it. Native,
container and Cloud addresses differ: a container's `127.0.0.1` is not the Windows
host. No public listener/tunnel is created automatically. Read [n8n integration](n8n-integration.md)
for authentication, licensing and supported connection boundaries.

## Direct engines and compatibility helpers

Ollama (`127.0.0.1:11434`), ComfyUI (`127.0.0.1:8188`) and speech
(`127.0.0.1:8001`) retain their native interfaces. Direct engine calls bypass
Studio's FIFO and must be coordinated separately. Queue integration is preferred
for n8n and other automation clients.

PowerShell modality helpers and the older `content-pipeline.py` and
`content-video-pipeline.py` remain supported command-line compatibility tools.
They are not dead files merely because the current UI uses `studio_pipeline.py`.
The CLI still validates its permitted inputs and uses owned-service/resource
guards; see the scripts' argument help before changing a workflow.
