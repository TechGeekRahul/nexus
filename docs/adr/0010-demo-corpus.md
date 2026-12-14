# ADR 0010: Replayable demo corpus

The demo is a frozen sample in `deploy/demo`, not a live download of a public repository. `project.json` is a small original project, `nexus-demo/billing`, with one issue, one pull request, and one review. `slack/` is a Slack workspace export whose thread cites that issue and that pull request. `make demo` loads both and prints only the counts.

`NEXUS_DEMO_REPO` renames `nexus-demo/billing` inside those documents when it is set. A Slack export ZIP is read by the same message mapper as the live Slack connector. Names that leave the archive, and files over the size cap, are rejected without the file text being copied into the error.
