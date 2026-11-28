#!/usr/bin/env bash
# Pre/post container checks that must work without a container runtime.
# Used both by the compose healthcheck and by the handover verification suite.
set -euo pipefail

usage() {
    cat >&2 <<'EOF'
usage: probe.sh <base-url> <command> [args]

commands:
  health                 GET /api/perchcape/health
  ids                    print snapshot and rehearsal identifiers as JSON
  verify                 GET /api/perchcape/evidence/verify
  replays                GET /api/perchcape/evidence/replays
  bundle <id>            download a rehearsal bundle to stdout
  replay <id>            GET /api/perchcape/rehearsals/<id>/replay
  seed                   POST bundled example snapshot and two-wave rehearsal
  state                  GET /api/perchcape/evidence (inventory)
EOF
    exit 2
}

base="${1:-}"
command="${2:-}"
[ -n "$base" ] && [ -n "$command" ] || usage
base="${base%/}"

fetch() {
    python3 - "$@" <<'PY'
import json, sys, urllib.request, urllib.error
method, url = sys.argv[1], sys.argv[2]
body = sys.argv[3].encode() if len(sys.argv) > 3 else None
headers = {'Content-Type': 'application/json'} if body is not None else {}
request = urllib.request.Request(url, data=body, headers=headers, method=method)
try:
    with urllib.request.urlopen(request, timeout=10) as response:
        data = response.read()
        code = response.status
except urllib.error.HTTPError as err:
    data, code = err.read(), err.code
sys.stdout.write(json.dumps({'status': code, 'body': json.loads(data)}
                            if data else {'status': code}, ensure_ascii=False))
PY
}

case "$command" in
    health)
        fetch GET "$base/api/perchcape/health"
        ;;
    ids)
        fetch GET "$base/api/perchcape/health"
        ;;
    verify)
        fetch GET "$base/api/perchcape/evidence/verify"
        ;;
    replays)
        fetch GET "$base/api/perchcape/evidence/replays"
        ;;
    state)
        fetch GET "$base/api/perchcape/evidence"
        ;;
    replay)
        [ $# -eq 3 ] || usage
        fetch GET "$base/api/perchcape/rehearsals/$3/replay"
        ;;
    bundle)
        [ $# -eq 3 ] || usage
        python3 - "$base/api/perchcape/rehearsals/$3/bundle" <<'PY'
import sys, urllib.request
with urllib.request.urlopen(sys.argv[1], timeout=10) as response:
    sys.stdout.write(response.read().decode('utf-8'))
PY
        ;;
    seed)
        python3 - "$base" <<'PY'
import json, sys, urllib.request
base = sys.argv[1]
def call(route, payload=None):
    body = json.dumps(payload).encode() if payload is not None else None
    headers = {'Content-Type': 'application/json'} if body is not None else {}
    request = urllib.request.Request(f'{base}/api/perchcape/{route}', data=body, headers=headers)
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read())
sample = call('example')
snapshot = call('snapshots', sample)
waves = [{'nodes': ['gull-ink'], 'wait': 0}, {'nodes': ['gull-sand'], 'wait': 4}]
record = call('rehearsals', {'snapshot': snapshot['id'], 'waves': waves, 'pressure': {}})
print(json.dumps({'snapshot': snapshot['id'], 'rehearsal': record['id'],
                  'status': record['result']['status']}, ensure_ascii=False))
PY
        ;;
    *)
        usage
        ;;
esac
