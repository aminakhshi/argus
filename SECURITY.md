# Security policy

Please report vulnerabilities privately through GitHub's security-advisory flow rather
than opening a public issue. Include a minimal reproduction, affected configuration,
impact, and any suggested mitigation.

The current supported line is Argus 1.x. Security fixes are applied to the latest 1.x
release; this repository does not promise fixes for historical development snapshots.

Never include API keys, private documents, raw participant data, local `.argus` state,
or trace files in a report. Synthetic reproductions are preferred.

The repository threat model is maintained in
[`docs/architecture/THREAT_MODEL.md`](docs/architecture/THREAT_MODEL.md). It documents
the controls included here and the additional isolation, authorization, and monitoring
required before a sensitive multi-tenant deployment.
