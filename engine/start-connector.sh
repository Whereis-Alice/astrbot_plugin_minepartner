#!/bin/sh
set -eu
cd "$(dirname "$0")"
if ! command -v npm >/dev/null || ! node -e "process.exit(Number(process.versions.node.split('.')[0]) >= 22 ? 0 : 1)"; then
  echo 'Install Node.js 22+ and npm first.' >&2
  exit 1
fi
if [ ! -f node_modules/mineflayer/package.json ]; then npm run setup; fi
if [ ! -f connector.json ]; then node pair.js; fi
exec node connector.js
