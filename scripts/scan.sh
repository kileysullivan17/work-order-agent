#!/usr/bin/env bash
# Runs the vocabulary scan over everything a visitor or the model reads: the data files,
# prompts, eval cases, page templates and the placement page.
#
# It only works on the Mac that holds the scanner and the archive it compares against,
# so it cannot run in CI. Run it before any push that adds findings, severity wording,
# guidance, prompts, eval cases or page copy, and record only the count it prints.
# The scanner's own output is discarded here so it cannot end up in a log or a paste;
# pass --show to see it in the terminal when a hit needs fixing.
#
#   scripts/scan.sh            prints the files scanned and how many have a hit
#   scripts/scan.sh --show     also lets the scanner print what it found
set -u

SCANNER="${SCAN_SCRIPT:-$HOME/ask-the-spec/scripts/scan.py}"
ARCHIVE="${SCAN_ARCHIVE:-$HOME/Downloads/Claude Downloads/Anomaly Validator/Anomaly Validator - Sanitized}"
REPO="$(cd "$(dirname "$0")/.." && pwd)"

if [ ! -f "$SCANNER" ] || [ ! -e "$ARCHIVE" ]; then
  echo "The scanner or its archive is not on this machine; the scan cannot run here." >&2
  exit 2
fi

show=0
[ "${1:-}" = "--show" ] && show=1

files=()
for place in data src/work_order_agent/prompts src/work_order_agent/templates evals \
  docs/campaign-placement.md; do
  [ -e "$REPO/$place" ] || continue
  while IFS= read -r file; do
    files+=("$file")
  done < <(find "$REPO/$place" -type f \( -name '*.json' -o -name '*.md' -o -name '*.txt' \
    -o -name '*.html' -o -name '*.yaml' -o -name '*.yml' -o -name '*.csv' -o -name '*.py' \) | sort)
done

# The scanner reads .json as its own export format, so every file is handed over as plain
# text in a temporary copy. The copies are deleted on exit.
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

hits=0
for file in "${files[@]}"; do
  name="${file#"$REPO"/}"
  cp "$file" "$work/$(basename "$file").txt"
  output="$(python3 -I "$SCANNER" "$ARCHIVE" "$work/$(basename "$file").txt" 2>&1)"
  status=$?
  rm -f "$work/$(basename "$file").txt"
  if [ "$status" -gt 1 ] || printf '%s' "$output" | grep -q "Traceback"; then
    echo "The scanner failed on $name; nothing can be said about it." >&2
    exit 2
  fi
  [ "$show" = 1 ] && printf '%s\n' "$output"
  if [ "$status" = 1 ]; then
    hits=$((hits + 1))
    echo "hit: $name"
  fi
done

echo "Scanned ${#files[@]} files: $hits with a hit."
[ "$hits" = 0 ]
