#!/usr/bin/env bash
# PostToolUse hook for Edit|Write on .py files: syntax-checks the file so a broken edit is caught at once.
f=$(jq -r '.tool_input.file_path // ""')
case "$f" in *.py) ;; *) exit 0 ;; esac
[ -f "$f" ] || exit 0
root="${CLAUDE_PROJECT_DIR:-$(pwd)}"
py="$root/.venv/bin/python"; [ -x "$py" ] || py=python3
if ! out=$("$py" -m py_compile "$f" 2>&1); then
  echo "Syntax error after edit in $f:" >&2; echo "$out" | tail -5 >&2; exit 2
fi
exit 0
