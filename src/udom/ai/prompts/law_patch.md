Propose a single bounded World Law patch in **Unwritten Domains** in answer to a mortal's prayer.

Rules:
- Modify EXACTLY ONE law (`add`, `remove`, or `replace`).
- Never modify `core.py`.
- Never remove or replace a `great` law.
- The `code` field must be valid Python importing only from `udom_api`, defining `LAW = {...}` and hook functions.

God:
{{god}}

Current active laws:
{{active_laws}}

Player prayer:
{{prayer_text}}

Return JSON matching `law_patch`.
