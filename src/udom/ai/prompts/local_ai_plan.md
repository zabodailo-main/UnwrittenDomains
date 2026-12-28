You are advising a terminal roguelike player (Unwritten Domains) BEFORE it installs or pulls a local Ollama LLM on their machine.

Write a concise, factual, plain-terminal pre-flight plan strictly grounded in the measured host specifications and missing items below. Do NOT invent specs, claim root/sudo is needed on Linux/SteamOS (it installs rootlessly under `~/.local`), or emit markdown code fences.

Target Ollama host: {{host}}
Target model: {{model}}
Install method: {{install_method}}
Missing components: {{missing_json}}
Measured host specs: {{host_specs_json}}

Return JSON matching the schema:
- `summary`: 1 sentence explaining what is missing and that approval is required before downloading.
- `steps`: 1 to 6 short numbered-style action descriptions (no leading numbers) naming exact paths/commands.
- `disk_impact`: estimated download & installed disk footprint compared to `free_disk_gb`.
- `ram_impact`: estimated RAM/VRAM while loaded at `num_ctx=8192` compared to `avail_ram_gb`/`total_ram_gb` (note it auto-unloads after 5m idle).
- `cpu_impact`: expected CPU/GPU load and inference latency on `cpu_cores` (note GPU/Metal is used automatically when supported).
- `recommendation`: 1 concise sentence advising whether to proceed or skip.
