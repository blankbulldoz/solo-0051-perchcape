"""Reference adapter for the second collection team (codename ``team-b``).

Team B ships a different snapshot shape: a ``cluster`` envelope, format marker
``format_version: 2`` and node instance ids under ``node_id`` instead of
``uid``. The adapter translates that shape into Schema 1 and lets the shared
normalizer do all semantic validation. A payload missing the envelope is
refused at this boundary with a source-attributed :class:`SourceRejected`,
proving that rejection — not fingerprinting or diffing — is the adapter's
responsibility.
"""
from ...errors import SourceRejected
from ...fields import array, obj, text
from ..sources import SourceAdapter

TEAM_B = 'team-b-collector'
FORMAT_VERSION = 2


class TeamBAdapter(SourceAdapter):
    name = TEAM_B

    def convert(self, raw):
        data = obj(raw, '快照')
        envelope = data.get('cluster')
        if not isinstance(envelope, dict):
            raise SourceRejected('team-b 快照缺少 cluster 采集信封', self.name, field='cluster')
        version = envelope.get('format_version')
        if version != FORMAT_VERSION:
            raise SourceRejected(
                f'team-b 快照 format_version 必须为 {FORMAT_VERSION}，实际为 {version!r}',
                self.name, field='cluster.format_version')
        snapshot = obj(envelope.get('snapshot'), 'cluster.snapshot')
        converted = dict(snapshot)
        converted['nodes'] = [self._node(entry) for entry in array(snapshot.get('nodes'), 'nodes')]
        converted.pop('source', None)
        return converted

    def _node(self, entry):
        node = dict(obj(entry, '节点'))
        node_id = node.pop('node_id', None)
        if 'uid' not in node:
            node['uid'] = text(node_id, '节点 node_id')
        return node
