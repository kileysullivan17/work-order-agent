#!/usr/bin/env bash
# Runs the vocabulary scan over every text file in the repository that git does not ignore:
# data, prompts, eval cases, page templates, tests, docs and code.
#
# It only works on the Mac that holds the scanner and the archive it compares against,
# so it cannot run in CI. Run it before any push that adds findings, severity wording,
# guidance, prompts, eval cases or page copy, and record only the count it prints.
# The scanner's own output is discarded here so it cannot end up in a log or a paste;
# pass --show to see it in the terminal when a hit needs fixing.
#
#   scripts/scan.sh            prints how many files it read and how many have a hit
#   scripts/scan.sh --show     also lets the scanner print what it found
#
# Exit 0: no file has a hit. Exit 1: at least one does. Exit 2: the scan could not run.
set -u

SCANNER="${SCAN_SCRIPT:-$HOME/ask-the-spec/scripts/scan.py}"
ARCHIVE="${SCAN_ARCHIVE:-$HOME/Downloads/Claude Downloads/Anomaly Validator/Anomaly Validator - Sanitized}"
REPO="$(cd "$(dirname "$0")/.." && pwd)"

show=0
case "${1:-}" in
  "") ;;
  --show) show=1 ;;
  *)
    echo "Unknown argument: $1 (the only one is --show)." >&2
    exit 2
    ;;
esac

if [ ! -f "$SCANNER" ] || [ ! -e "$ARCHIVE" ]; then
  echo "The scanner or its archive is not on this machine; the scan cannot run here." >&2
  exit 2
fi

# The scanner reads .json as its own export format, so every file is handed over as plain
# text in a temporary copy. The copies are deleted on exit.
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

read=0
hits=0
while IFS= read -r name; do
  file="$REPO/$name"
  [ -f "$file" ] || continue
  [ "$name" = "uv.lock" ] && continue
  grep -Iq . "$file" || continue # empty or binary
  read=$((read + 1))
  cp "$file" "$work/copy.txt"
  output="$(python3 -I "$SCANNER" "$ARCHIVE" "$work/copy.txt" 2>&1)"
  status=$?
  if [ "$status" -gt 1 ] || printf '%s' "$output" | grep -q "Traceback"; then
    echo "The scanner failed on $name; nothing can be said about the repository." >&2
    exit 2
  fi
  [ "$show" = 1 ] && printf '%s: %s\n' "$name" "$output"
  if [ "$status" = 1 ]; then
    hits=$((hits + 1))
    echo "hit: $name"
  fi
done < <(git -C "$REPO" ls-files --cached --others --exclude-standard | sort)

if [ "$read" = 0 ]; then
  echo "Found nothing to scan." >&2
  exit 2
fi

echo "Scanned $read files: $hits with a hit."
[ "$hits" = 0 ]
