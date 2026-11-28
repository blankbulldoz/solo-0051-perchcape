from .nodes import selector_matches
from .pods import request
from .volumes import incompatible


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
    wrong = incompatible(pod, node, volumes)
    if wrong:
        reason = (dict(code='volume_binding_unknown', volumes=wrong)
                  if pod.get('volume_binding') == 'unknown'
                  else dict(code='volume_zone', volumes=wrong, zone=node['zone']))
        reasons.append(reason)
    deficit = capacity.available(name).missing(request(pod))
    if deficit:
        reasons.append(dict(code='resources', missing=deficit))
    return {'node': name, 'eligible': not reasons, 'reasons': reasons}
