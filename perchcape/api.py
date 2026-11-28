from . import example, inspection
from .errors import MissingError
from .fields import obj, text
from .proposals import Registry


PREFIX = '/api/perchcape/'


class API:
    def __init__(self, archive):
        self.archive = archive
        self.registry = Registry(archive.store)

    def route(self, verb, route, raw=None):
        if verb == 'POST':
            data = obj(raw, '请求')
            if route == 'snapshots':
                return self.archive.freeze(data)
            if route == 'inspect':
                return inspection.inspect(self.archive.input(data.get('snapshot')), data.get('pressure', {}),
                                          data.get('pod'))
            if route == 'compare':
                return inspection.compare(self.archive, data.get('left'), data.get('right'))
            if route == 'rehearsals':
                return self.archive.record(data.get('snapshot'), data, data.get('pressure', {}))
            if route == 'proposals':
                record, created = self.registry.submit(self.archive, data)
                return {'created': created, **record}
            if route == 'proposals/preview':
                return self.registry.preview(self.archive, text(data.get('proposal'), '候选标识'))
            if route == 'proposals/confirm':
                return self.registry.confirm(self.archive, text(data.get('proposal'), '候选标识'))
            if route == 'proposals/reject':
                return self.registry.reject(text(data.get('proposal'), '候选标识'))
            if route == 'proposals/revoke':
                return self.registry.revoke(self.archive, text(data.get('proposal'), '候选标识'))
        if verb == 'GET':
            if route == 'health':
                return {'status': 'ok'}
            if route == 'example':
                return example.sample()
            if route == 'rehearsals':
                return {'ids': self.archive.store.keys('rehearsals')}
            if route == 'proposals':
                return {'proposals': self.registry.listing()}
            if route == 'schedule':
                return self.registry.schedule(self.archive)
            group, _, key = route.partition('/')
            if group == 'snapshots' and key:
                return {'id': key, **self.archive.input(key).data}
            if group == 'proposals' and key:
                return self.registry.detail(key)
            if group == 'rehearsals' and key:
                identity, _, action = key.partition('/')
                operations = {'': self.archive.get, 'bundle': self.archive.bundle, 'replay': self.archive.replay}
                if action in operations:
                    return operations[action](identity)
        raise MissingError('接口不存在')
