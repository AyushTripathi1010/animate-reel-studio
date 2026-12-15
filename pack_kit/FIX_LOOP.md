# Fix loop

The Studio checks every pasted pack and shows: errors (E, must fix), fixes it made itself (F), warnings (W:
stand-ins, dropped or unreadable values, length off target), and notes (I). "Ready · n warnings to check" means
Apply works, but the fix request would make the reel better.

1. Click **Copy fix request**. The text starts with `REEL STUDIO FIX REQUEST · pack <id> · attempt <n>`.
2. Paste it into the same chat. The AI answers with a patch: `%% REELPACK BEGIN v3 patch %%`, only the changed files,
   `%% REELPACK END %%`.
3. Paste the answer into the same Paste AI pack box. The patch is merged into the pending pack and checked again.
4. Repeat until the panel shows no errors, then Apply. Warnings do not block Apply.

Cut-off answers: the panel shows E `P02` and the fix request asks the AI to restart the cut file. You can also type
"continue" in the chat and paste whatever comes back; a raw continuation is joined to the cut file.

Lost the chat? Start a new chat with `PASTE_INTO_AI.md`, paste the pack text you already have, then the fix request.

Codes in the panel:

| Code | Meaning |
|---|---|
| P01-P11 | reading the answer (markers, fences, YAML, cut-off, versions) |
| S01-S11 | structure (missing fields, wrong types, unknown keys, ids, limits, languages) |
| R01-R08 | references (unknown character, location, value; planned values; reserved ids) |
| V01-V05 | voices |
| A01-A04 | images (empty slot, refused image, keyed background) |
| D01-D05 | direction (hook movement, neighbouring shots, length) |
| X01-X04 | safety (size, file types, text encoding) |
