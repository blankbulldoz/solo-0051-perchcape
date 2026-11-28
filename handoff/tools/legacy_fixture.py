"""The prior-shift snapshot the handoff package refers to but does not ship.

`build_package.py` and `make_upstream.py` both import this so the snapshot and
rehearsal identifiers indexed in the package are exactly the ones that exist in
the upstream archive.
"""
from __future__ import annotations

from copy import deepcopy

LEGACY_LABEL = '河口池 · r2 · 旧班组'


def legacy_snapshot(original):
    payload = deepcopy(original)
    payload['label'] = LEGACY_LABEL
    for node in payload['nodes']:
        if node['name'] == 'gull-sand':
            node['uid'] = 'node-gull-sand-7'
            node['capacity']['cpu'] = 1800
    payload['pods'].append(dict(
        name='beacon-3', namespace='estuary', uid='pod-beacon-3-1', node='tern-reed',
        owner='beacon', mode='managed', ready=False,
        labels={'app': 'beacon', 'tier': 'core'},
        request={'cpu': 600, 'memory': 720},
        node_selector={'pool': 'shore'}, volumes=['soundings'],
    ))
    for workload in payload['workloads']:
        if workload['name'] == 'beacon':
            workload['desired'] = 4
            workload['warmup'] = 3
    return payload


# The one plan the outgoing shift left as a summary in the package.
LEGACY_PLAN = [dict(nodes=['gull-sand'], wait=0)]
