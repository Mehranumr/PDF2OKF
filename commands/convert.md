---
description: Convert a PDF into an Open Knowledge Format (OKF) bundle
argument-hint: "<file.pdf> [--output DIR] [--ocr auto|off|force] [--ocr-lang eng+urd] [--force]"
allowed-tools: ["Bash(${CLAUDE_PLUGIN_ROOT}/scripts/pdf2okf.sh:*)", "Read"]
---

Run the first line with the Bash tool or, if there is none, the second with the PowerShell tool. Put everything the user typed in single quotes, so that the shell does not interpret it:

```
"${CLAUDE_PLUGIN_ROOT}/scripts/pdf2okf.sh" --data "${CLAUDE_PLUGIN_DATA}" convert '<file.pdf>' [options]
& "${CLAUDE_PLUGIN_ROOT}/scripts/pdf2okf.ps1" --data "${CLAUDE_PLUGIN_DATA}" convert '<file.pdf>' [options]
```

User input: $ARGUMENTS

- If no PDF is named, ask which one. Do not guess.
- Pass on options the user gave. `convert --help` lists all of them.
- The bundle is written next to the PDF. If it already exists, ask before adding `--force`.
- Add `--llm anthropic` or `--llm openai` only if the user asks for it, and say first that the document text is sent to that company and billed.

Report the bundle path, page and concept counts, and every warning. Pages that could not be read matter most: say which ones, and what would fix it. Token figures marked ESTIMATED are estimates; say so.

If the command fails, tell the user its `Error:` and `Hint:` lines. The first run installs Python packages and can take a minute or two; allow a timeout of 10 minutes.
