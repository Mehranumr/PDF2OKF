---
description: Rebuild the compact version of a document and measure tokens
argument-hint: "<package.okf | document title> [--token-budget N] [--tokenizer NAME]"
allowed-tools: ["Bash(${CLAUDE_PLUGIN_ROOT}/scripts/pdf2okf.sh:*)", "Read"]
---

Run the first line with the Bash tool or, if there is none, the second with the PowerShell tool. Put everything the user typed in single quotes, so that the shell does not interpret it:

```
"${CLAUDE_PLUGIN_ROOT}/scripts/pdf2okf.sh" --data "${CLAUDE_PLUGIN_DATA}" optimize <package> [--token-budget N]
& "${CLAUDE_PLUGIN_ROOT}/scripts/pdf2okf.ps1" --data "${CLAUDE_PLUGIN_DATA}" optimize <package> [--token-budget N]
```

User input: $ARGUMENTS

Report the table as measured. Say whether counts are exact or estimates and which tokenizer was used. For short documents the structured files can be larger than the raw text; state that plainly rather than claiming savings. With a budget, say how many chunks were left out. Finish with the recommendation for the context window in use.

If the command fails, tell the user its `Error:` and `Hint:` lines. The first run installs Python packages and can take a minute or two; allow a timeout of 10 minutes.
