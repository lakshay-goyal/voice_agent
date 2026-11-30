#!/usr/bin/env bash
# Mechanical repo checks on ADDED lines only (old debt is not reported).
# Usage: repo-checks.sh <worktree-or-repo-path> <base-ref>
# Prints one "FAIL <check>: <file>: <line>" per hit, or OK.
set -u
wt="${1:?path}"; base="${2:?base ref}"
tmp=$(mktemp); trap 'rm -f "$tmp"' EXIT

# Collect "file<TAB>added line" for tracked changes and untracked files.
git -C "$wt" diff -U0 "$base" | awk '
  /^\+\+\+ b\//{file=substr($0,7); next}
  /^\+\+\+ /{file=""; next}
  /^\+/{ if(file!="") print file "\t" substr($0,2) }' > "$tmp"
git -C "$wt" ls-files --others --exclude-standard | while IFS= read -r f; do
  [ -f "$wt/$f" ] && awk -v f="$f" '{print f "\t" $0}' "$wt/$f"
done >> "$tmp"
# Agent config and feature docs are not product code.
grep -vE '^([.]claude|docs/features)/' "$tmp" > "$tmp.f"; mv "$tmp.f" "$tmp"

fail=0
# check <name> <file-regex> <line-regex> [file-exclude-regex] [line-exclude-regex]
# Write regexes with [.] and [(] instead of backslashes (awk -v eats them).
check() {
  local hits
  hits=$(awk -F'\t' -v fr="$2" -v lr="$3" -v ex="${4:-^$}" -v lx="${5:-^$}" \
    '$1 ~ fr && $1 !~ ex && $2 ~ lr && $2 !~ lx {print $1 ": " $2}' "$tmp" | head -20)
  [ -n "$hits" ] && { echo "$hits" | sed "s/^/FAIL $1: /"; fail=1; }
  return 0
}

PY='^(services|shared|scripts)/.*[.]py$'
check "no-print"             "$PY" '^[[:space:]]*print[(]' '^scripts/'
check "settings-not-environ" "$PY" 'os[.](environ|getenv)' '^shared/config[.]py$'
check "no-fstring-sql"       "$PY" 'f["'"'"'][[:space:]]*(SELECT|INSERT|UPDATE|DELETE|WITH)[[:space:]]'
check "no-bare-except"       "$PY" '^[[:space:]]*except[[:space:]]*:'
check "no-broad-except"      "$PY" 'except[[:space:]]+Exception[[:space:]]*:' '^shared/(worker_runner|events/base_consumer)[.]py$'
check "no-direct-redis-publish" "$PY" '[.]xadd[(]' '^(shared/events|services/outbox_relay)/'
# The legacy usage-summary API returns numbers; its final presentation mapper
# keeps that response contract. Business pricing and new APIs still use Decimal.
check "no-float-money"       "$PY" 'float[(][^)]*(amount|price|cost|total)' '^services/api_service/admin/usage_summary[.]py$' '[.](inc|observe|set)[(]'
check "no-if-elif-event-dispatch" "$PY" 'elif[[:space:]]+event[.]event_type[[:space:]]*=='
check "no-skipped-tests"     '^tests/.*[.]py$' '@pytest[.]mark[.]skip[(]|pytest[.]skip[(]"todo'
# Applied migrations are never edited: only new files may appear under db/migrations.
edited=$(git -C "$wt" diff --name-only --diff-filter=MDR "$base" -- db/migrations)
[ -n "$edited" ] && { echo "$edited" | sed 's/^/FAIL migration-edited: /'; fail=1; }


[ "$fail" -eq 0 ] && echo "OK"
exit "$fail"
