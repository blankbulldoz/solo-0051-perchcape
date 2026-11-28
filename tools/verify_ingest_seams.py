import json
import sys

sys.path.insert(0, '/workspace')

from perchcape import snapshot, difference
from perchcape.snapshot import Snapshot, read, COLLECTIONS, verify_references
from perchcape.ingest import (Ingestion, Registry, Normalizer,
                              LineagePolicy, registry, SCHEMA_1)
from perchcape.ingest.adapters import install, TEAM_B
from perchcape.errors import InputError, SourceRejected

original = json.load(open('/workspace/examples/estuary.json', encoding='utf-8'))

# 1) Backward-compatible facade gives the exact baseline fingerprint.
base = read(original)
assert base.id == 'debc029414e17abc617f17903bb8e03941560d58295ec080c0034af2a9b51dc9'
assert verify_references(base) is None and snapshot.COLLECTIONS is COLLECTIONS

# 2) Old malformed-shape message is unchanged (normalization, not adapter).
for bad in ([], 'x', 42):
    try:
        read(bad)
    except InputError as exc:
        assert type(exc) is InputError and str(exc) == '快照 必须是对象'
    else:
        raise AssertionError('expected rejection')

# 3) Reorder is identity-equivalent at the normalization stage.
reordered = dict(original, nodes=list(reversed(original['nodes'])),
                 pods=list(reversed(original['pods'])))
assert read(reordered).id == base.id

# 4) Replaceable lineage policy: a policy ignoring UID classifies recreation as changed.
recreated = json.loads(json.dumps(original))
recreated['nodes'][0]['uid'] = 'node-gull-ink-recreated-2'
other = read(recreated)
default_diff = difference.compare(base, other)['changes']['nodes'][0]
assert default_diff['status'] == 'replaced'


class IgnoreUid(LineagePolicy):
    def is_recreation(self, before, after):
        return False


swapped = difference.compare(base, other, policy=IgnoreUid())['changes']['nodes'][0]
assert swapped['status'] == 'changed' and 'uid' in swapped['fields']

# 5) Source adapter is a separately injectable seam; default registry stays Schema 1 only.
assert registry.names() == [SCHEMA_1]
custom = Registry()
install(custom)
assert custom.names() == sorted([SCHEMA_1, TEAM_B])
pipeline = Ingestion(sources=custom)
team_b = json.load(open('/workspace/examples/sources/team_b_equivalent.json', encoding='utf-8'))
assert pipeline.normalize(team_b) == base.data
assert Snapshot(pipeline.normalize(team_b)).id == base.id

# 6) Adapter refusal is attributed to the source, before any fingerprint exists.
rejected = json.load(open('/workspace/examples/sources/team_b_rejected.json', encoding='utf-8'))
try:
    pipeline.normalize(rejected)
except SourceRejected as exc:
    assert exc.source == TEAM_B and exc.field == 'cluster.format_version'
    assert exc.details()['source'] == TEAM_B
    assert isinstance(exc, InputError)
else:
    raise AssertionError('adapter should refuse')

# 7) Unknown source name is itself a source-attributed rejection.
try:
    pipeline.normalize(original, source='team-c')
except SourceRejected as exc:
    assert exc.source == 'team-c'

# 8) A custom normalizer can be injected without touching source or lineage.
class TaggedNormalizer(Normalizer):
    def normalize(self, raw):
        data = super().normalize(raw)
        return {**data, 'label': data['label'] + ' · 自定义规范化'}


tagged = Ingestion(normalizer=TaggedNormalizer()).normalize(original)
assert tagged['label'].endswith('自定义规范化') and tagged['nodes'] == base.data['nodes']

print('all seam and compatibility checks passed')
