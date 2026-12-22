---
description: Check an OKF bundle for structural and citation problems
argument-hint: "<bundle.okf | document title> [--strict]"
allowed-tools: ["Bash(${CLAUDE_PLUGIN_ROOT}/scripts/pdf2okf.sh:*)", "Read"]
---

Run the first line with the Bash tool or, if there is none, the second with the PowerShell tool. Put everything the user typed in single quotes, so that the shell does not interpret it:

```
"${CLAUDE_PLUGIN_ROOT}/scripts/pdf2okf.sh" --data "${CLAUDE_PLUGIN_DATA}" validate '<bundle>'
& "${CLAUDE_PLUGIN_ROOT}/scripts/pdf2okf.ps1" --data "${CLAUDE_PLUGIN_DATA}" validate '<bundle>'
```

User input: $ARGUMENTS

Exit code 1 means the check worked and the bundle is invalid; it is not a tool failure.

Lead with valid or invalid. Explain errors first, then warnings, grouped by cause, with the pages concerned and a remedy: convert again for damaged bundles, `--ocr` options for unread or poorly read pages, `--engine docling` for bad tables. Never edit bundle files to make a check pass.

If the command fails, tell the user its `Error:` and `Hint:` lines. The first run installs Python packages and can take a minute or two; allow a timeout of 10 minutes.
