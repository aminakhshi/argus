# `context/` — the AI-context layer

These files are **read by the ARGUS skills** when the assistant translates your
plain-language question into analysis code. As a lab member you don't open them
directly — your human how-tos live in [`../docs/guides/`](../docs/guides/), and you
drive everything through plain language or the slash commands (`/analyze`,
`/ask`, `/summarize`, `/onboard`, `/notebook`, `/guide`).

Each domain has the same four files:

| File | What it holds (for the AI) |
|---|---|
| `ANALYSIS_MENU.md` | The catalogue of analyses you can ask for, each mapped to the ARGUS recipe that produces it. |
| `DOMAIN_KNOWLEDGE.md` | Neuroscience context for interpreting results correctly (chance levels, signal shapes, known effects). |
| `DATA_DICTIONARY.md` | Column meanings and the validated formulas (ITI, WSLS, entropy, dF/F) — the math contract. |
| `FUNCTION_REGISTRY.md` | The ARGUS `Dataset` / leaf API map: which function computes what, and which path is canonical. |

- `behavioral/` — matching-pennies behaviour.
- `photometry/` — fiber photometry.

Editing these changes how the AI writes analysis code, so treat them as part of
the system's contract — see [`../docs/ARGUS_SYSTEM_DESIGN.md`](../docs/ARGUS_SYSTEM_DESIGN.md).
