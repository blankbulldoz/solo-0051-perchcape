from .identity import scoped
from .quantities import parse
from .snapshot import COLLECTIONS


def _comparable(item, kind):
    """归一化对比视图：资源量换算为基准单位整数，使跨 Schema 的等价数值可直接比较。"""
    result = dict(item)
    if kind == 'nodes':
        capacity = result['capacity']
        result['capacity'] = {
            'cpu': parse(capacity['cpu'], 'CPU', 'cpu') if isinstance(capacity['cpu'], dict)
            else capacity['cpu'],
            'memory': parse(capacity['memory'], '内存', 'memory')
            if isinstance(capacity['memory'], dict) else capacity['memory'],
            'slots': capacity['slots'],
        }
    elif kind == 'pods':
        request = result['request']
        result['request'] = {
            'cpu': parse(request['cpu'], 'CPU 请求', 'cpu') if isinstance(request['cpu'], dict)
            else request['cpu'],
            'memory': parse(request['memory'], '内存请求', 'memory')
            if isinstance(request['memory'], dict) else request['memory'],
        }
        # Schema 1 没有显式绑定状态，对比时统一标记为未表达而非把新字段误报为变更。
        result.setdefault('volume_binding', '<schema1:未表达>')
    return result


def compare(left, right):
    changes = {}
    for kind in COLLECTIONS:
        old = {scoped(item) if kind != 'nodes' else item['name']: _comparable(item, kind)
               for item in left.data[kind]}
        new = {scoped(item) if kind != 'nodes' else item['name']: _comparable(item, kind)
               for item in right.data[kind]}
        entries = []
        for key in sorted(old.keys() | new.keys()):
            before, after = old.get(key), new.get(key)
            if before == after:
                continue
            if before is None or after is None:
                status = 'added' if before is None else 'removed'
                entries.append(dict(key=key, status=status, before=before, after=after))
                continue
            # 同名换 UID 即重建，无论资源量是否等价。
            status = 'replaced' if before.get('uid') != after.get('uid') else 'changed'
            fields = {k: [before.get(k), after.get(k)] for k in sorted(before.keys() | after.keys())
                      if before.get(k) != after.get(k)}
            entries.append(dict(key=key, status=status, fields=fields))
        changes[kind] = entries
    return {'left': left.id, 'right': right.id, 'schema': [left.data['schema'], right.data['schema']],
            'changes': changes}
