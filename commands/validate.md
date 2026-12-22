---
description: Check an OKF package for structural and citation problems
argument-hint: "<package.okf | document title> [--strict]"
allowed-tools: ["Bash(${CLAUDE_PLUGIN_ROOT}/scripts/pdf2okf.sh:*)", "Read"]
---

Run the first line with the Bash tool or, if there is none, the second with the PowerShell tool. Put everything the user typed in single quotes, so that the shell does not interpret it:

```
"${CLAUDE_PLUGIN_ROOT}/scripts/pdf2okf.sh" --data "${CLAUDE_PLUGIN_DATA}" validate '<package>'
& "${CLAUDE_PLUGIN_ROOT}/scripts/pdf2okf.ps1" --data "${CLAUDE_PLUGIN_DATA}" validate '<package>'
```

User input: $ARGUMENTS

Exit code 1 means the check worked and the package is invalid; it is not a tool failure.

Lead with valid or invalid. Explain errors first, then warnings, grouped by cause, with the pages concerned and a remedy: convert again for damaged packages, `--ocr` options for unread or poorly read pages, `--engine docling` for bad tables. Never edit package files to make a check pass.

If the command fails, tell the user its `Error:` and `Hint:` lines. The first run installs Python packages and can take a minute or two; allow a timeout of 10 minutes.
