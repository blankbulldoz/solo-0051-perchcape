from . import example, inspection
from .errors import MissingError
from .fields import obj


PREFIX = '/api/perchcape/'


class API:
    def __init__(self, archive):
        self.archive = archive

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
        if verb == 'GET':
            if route == 'health':
                return {'status': 'ok'}
            if route == 'example':
                return example.sample()
            if route.startswith('example/'):
                return example.sample(route.partition('/')[2])
            if route == 'rehearsals':
                return {'ids': self.archive.store.keys('rehearsals')}
            group, _, key = route.partition('/')
            if group == 'snapshots' and key:
                return {'id': key, **self.archive.input(key).data}
            if group == 'rehearsals' and key:
                identity, _, action = key.partition('/')
                operations = {'': self.archive.get, 'bundle': self.archive.bundle,
                              'replay': self.archive.replay, 'services': self.archive.service_view}
                if action in operations:
                    return operations[action](identity)
        if verb == 'POST':
            group, _, key = route.partition('/')
            if group == 'rehearsals':
                identity, _, action = key.partition('/')
                if action == 'retry':
                    return self.archive.retry(identity, raw)
        raise MissingError('接口不存在')
