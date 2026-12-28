You are diagnosing a local Ollama LLM runtime failure during **Unwritten Domains** startup.

Write clear, grounded plain terminal text (no markdown `**bold**` or backticks). Do NOT guess facts not supported by the specs, error, or log tail below.

Failure phase: {{phase}}
Error: {{error}}
Target host: {{host}}
Target model: {{model}}

Host specs:
{{host_specs_json}}

Requirement report:
{{report_json}}

Recent Ollama log tail:
{{ollama_log_tail}}

Choose strictly one `safe_fix_action` from:
- `restart_ollama_igpu`: when the daemon dropped the integrated Vulkan GPU (missing `OLLAMA_IGPU_ENABLE=1`).
- `restart_ollama_cpu`: when Vulkan/iGPU initialization crashed or hung and CPU mode is safer.
- `pull_model`: when the requested model tag is missing or corrupted.
- `reinstall_ollama`: when the local Ollama binary/libs look broken or missing.
- `disable_local_ai`: when the host lacks RAM/disk or cannot run the local model reliably.
- `none`: when no safe automated runtime action applies.

Document every relevant finding in `steps_documented` so the player sees exactly what was checked on screen.
If the evidence points to a code logic flaw in Unwritten Domains (for example: oversized/uncompacted prompts, wrong API usage, bad timeout or environment handling), set `code_change_proposal.has_flaw` to `true` and fill `title`, `files`, `explanation`, and `proposed_diff_notes`. Otherwise set `has_flaw` to `false` and leave the other fields empty strings / `[]`.

Return JSON matching `local_ai_troubleshoot`.
