#!/bin/sh
set -eu
base=$(CDPATH='' cd -P "$(dirname "$0")" && pwd)
case "${1:-}" in
  --check) exec node "$base/forge-connector.js" --check "$base" ;;
  --start|'') exec node "$base/forge-connector.js" --start "$base" ;;
  --import) exec node "$base/forge-connector.js" --import "$base" "${2:?Select a forge-pc file}" ;;
  *) exec node "$base/forge-connector.js" --import "$base" "$1" ;;
esac
