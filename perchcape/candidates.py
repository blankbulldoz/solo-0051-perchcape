from .nodes import selector_matches
from .pods import request
from . import volumes as volume_rules


def _volume_block(pod, node, volumes, minute):
    """返回 (原因列表, 卷判定明细)；旧采样（无附件）的原因结构保持不变。"""
    namespace = pod['namespace']
    referenced = [volumes[f'{namespace}/{name}'] for name in pod['volumes']]
    if not any(volume_rules.sampled(volume) for volume in referenced):
        wrong = [name for name in pod['volumes']
                 if node['zone'] not in volumes[f'{namespace}/{name}']['zones']]
        if wrong:
            return [dict(code='volume_zone', volumes=wrong, zone=node['zone'])], None
        return [], None

    verdicts = [volume_rules.evaluate_volume(name, volumes[f'{namespace}/{name}'], node, minute)
                for name in pod['volumes']]
    reasons = []
    wrong = [item['volume'] for item in verdicts if item['status'] == 'blocked']
    if wrong:
        reasons.append(dict(code='volume_zone', volumes=wrong, zone=node['zone']))
    waiting = [item for item in verdicts if item['status'] == 'waiting']
    if waiting:
        reasons.append(dict(code='volume_attached',
                            volumes=sorted(item['volume'] for item in waiting),
                            available_at=max(item['available_at'] for item in waiting),
                            minute=minute))
    if any(item['status'] == 'blocked' for item in verdicts):
        summary = 'blocked'
    elif waiting:
        summary = 'waiting'
    else:
        summary = 'ready'
    return reasons, {'status': summary, 'verdicts': verdicts}


def evaluate(pod, node, state, volumes, capacity):
    name = node['name']
    reasons = []
    if name in state.offline:
        reasons.append(dict(code='node_offline'))
    if name in state.drained or not node['schedulable']:
        reasons.append(dict(code='node_closed'))
    if not selector_matches(node['labels'], pod['node_selector']):
        reasons.append(dict(code='node_selector', required=pod['node_selector']))
    taints = sorted(set(node['taints']) - set(pod['tolerations']))
    if taints:
        reasons.append(dict(code='taints', values=taints))
    volume_reasons, volume_detail = _volume_block(pod, node, volumes, state.minute)
    reasons.extend(volume_reasons)
    deficit = capacity.available(name).missing(request(pod))
    if deficit:
        reasons.append(dict(code='resources', missing=deficit))
    row = {'node': name, 'eligible': not reasons, 'reasons': reasons}
    if volume_detail is not None:
        row['volumes'] = volume_detail
    return row
