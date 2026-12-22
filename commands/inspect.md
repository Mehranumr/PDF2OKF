---
description: Show what an OKF package contains
argument-hint: "<package.okf | document title>"
allowed-tools: ["Bash(${CLAUDE_PLUGIN_ROOT}/scripts/pdf2okf.sh:*)", "Read"]
---

Run the first line with the Bash tool or, if there is none, the second with the PowerShell tool. Put everything the user typed in single quotes, so that the shell does not interpret it:

```
"${CLAUDE_PLUGIN_ROOT}/scripts/pdf2okf.sh" --data "${CLAUDE_PLUGIN_DATA}" inspect '<package>'
& "${CLAUDE_PLUGIN_ROOT}/scripts/pdf2okf.ps1" --data "${CLAUDE_PLUGIN_DATA}" inspect '<package>'
```

User input: $ARGUMENTS

Accepts a package folder, or the title, file name or ID of a converted document. If nothing is named, run `stats` and let the user choose.

Summarize the document, its outline, how reliable the extraction was (status, OCR, warnings) and which sections are likely to interest the user. To read a section: `read <package> --section <id>`.

If the command fails, tell the user its `Error:` and `Hint:` lines. The first run installs Python packages and can take a minute or two; allow a timeout of 10 minutes.
