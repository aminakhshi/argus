# Argus documentation

## Agentic RAG platform

- **[architecture/ARGUS_RAG_ARCHITECTURE.md](architecture/ARGUS_RAG_ARCHITECTURE.md)** — indexing, retrieval, agent state machine, provider seams, and scaling.
- **[architecture/THREAT_MODEL.md](architecture/THREAT_MODEL.md)** — trust boundaries, controls, and residual risks.
- **[guides/RAG_EVALUATION.md](guides/RAG_EVALUATION.md)** — evaluation-set format, metrics, and regression workflow.

Two audiences, two starting points.

## 🔬 Lab members — analyzing your data

You never write code — you ask in plain language (or use the slash commands like `/analyze`, `/summarize`, `/onboard`). These guides explain the workflow and what happens underneath.

- **[guides/HOW_TO_ANALYZE_VIA_ARGUS.md](guides/HOW_TO_ANALYZE_VIA_ARGUS.md)** — analyze a behavioral experiment through ARGUS.
- **[guides/HOW_TO_ANALYZE_PHOTOMETRY_VIA_ARGUS.md](guides/HOW_TO_ANALYZE_PHOTOMETRY_VIA_ARGUS.md)** — analyze fiber-photometry through ARGUS.
- **[guides/HOW_TO_ADD_A_BEHAVIORAL_EXPERIMENT.md](guides/HOW_TO_ADD_A_BEHAVIORAL_EXPERIMENT.md)** — onboard a new behavioral experiment, end-to-end.
- **[guides/HOW_TO_ADD_A_PHOTOMETRY_EXPERIMENT.md](guides/HOW_TO_ADD_A_PHOTOMETRY_EXPERIMENT.md)** — onboard a new photometry experiment, end-to-end.
- **[guides/DATA_MANAGEMENT.md](guides/DATA_MANAGEMENT.md)** — where your raw files go; what's committed vs. kept in the lab store.

The AI maps your plain-language request to a recipe using the menus in [`context/behavioral/`](../context/behavioral/) and [`context/photometry/`](../context/photometry/) — these are the **AI-context layer**, not docs you open yourself (see [`context/README.md`](../context/README.md)).

## 🛠 Developers — building ARGUS itself

- **[ARGUS_SYSTEM_DESIGN.md](ARGUS_SYSTEM_DESIGN.md)** — the unified whole-system design + audit baseline. **Start here.**
- **[ARGUS_BOUNDARY.md](ARGUS_BOUNDARY.md)** — what ARGUS owns vs. the math leaves (the data-safety contract).
- **[ARGUS_v0.35_DECISIONS.md](dev/ARGUS_v0.35_DECISIONS.md)** — the ADR log (architectural decisions).
- **[ARGUS_v0.35_DEFERRED.md](dev/ARGUS_v0.35_DEFERRED.md)** — deferred spec items, each with a concrete trigger to revisit.
- **[dev/ARGUS_Design_v0.35_MD/](dev/ARGUS_Design_v0.35_MD/)** — the supervisor's canonical spec. Wins on any conflict. *(Do not edit.)*
- **[dev/PHOTOMETRY_ANALYSIS_GUIDE.md](dev/PHOTOMETRY_ANALYSIS_GUIDE.md)** — legacy reference for the `photometry_analysis` math leaf (predates ARGUS).
- **[dev/migration_horizon1/](dev/migration_horizon1/)** — the finished v0.35 migration's trackers, frozen for history.
