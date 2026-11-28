from . import example, inspection
from .errors import MissingError
from .fields import array, obj


PREFIX = '/api/perchcape/'


class API:
    def __init__(self, archive):
        self.archive = archive

    def route(self, verb, route, raw=None):
        if verb == 'POST':
            data = obj(raw, '请求')
            if route == 'snapshots':
                return self.archive.freeze(data)
            if route == 'snapshots/upgrade':
                return self.archive.upgrade(data.get('snapshot'))
            if route == 'snapshots/supplement':
                return self.archive.supplement(data.get('snapshot'),
                                               array(data.get('bindings'), '卷绑定补录'))
            if route == 'inspect':
                return inspection.inspect(self.archive.input(data.get('snapshot')), data.get('pressure', {}),
                                          data.get('pod'))
            if route == 'compare':
                return inspection.compare(self.archive, data.get('left'), data.get('right'))
            if route == 'rehearsals':
                return self.archive.record(data.get('snapshot'), data, data.get('pressure', {}))
        if verb == 'GET':
            if route == 'health':
                return {'status': 'ok'}
            if route == 'example':
                return example.sample()
            if route == 'rehearsals':
                return {'ids': self.archive.store.keys('rehearsals')}
            group, _, key = route.partition('/')
            if group == 'snapshots' and key:
                identity, _, action = key.partition('/')
                if action == 'lineage':
                    return self.archive.lineage(identity)
                if not action:
                    return {'id': identity, **self.archive.input(identity).data}
            if group == 'rehearsals' and key:
                identity, _, action = key.partition('/')
                operations = {'': self.archive.get, 'bundle': self.archive.bundle, 'replay': self.archive.replay}
                if action in operations:
                    return operations[action](identity)
        raise MissingError('接口不存在')
