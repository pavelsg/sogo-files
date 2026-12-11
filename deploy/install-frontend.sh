#!/usr/bin/env bash
set -euo pipefail
src="$(cd "$(dirname "${BASH_SOURCE[0]}")/../frontend" && pwd)"
resources="${1:-/usr/share/GNUstep/SOGo/WebServerResources}"
if [[ ! -d "$resources" ]]; then
    echo "SOGo resource directory not found: $resources" >&2
    exit 1
fi
install -d -m 0755 "$resources/js/sogo-files"
install -m 0644 "$src/files.js" "$src/files.css" "$resources/js/sogo-files/"
echo "Installed frontend in $resources/js/sogo-files. Merge deploy/sogo.conf.example into SOGo config and restart SOGo."
