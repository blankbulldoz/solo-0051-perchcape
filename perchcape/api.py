from . import example, inspection
from .errors import MissingError
from .fields import obj


PREFIX = '/api/perchcape/'


class API:
    def __init__(self, archive, emergencies=None):
        self.archive = archive
        self.emergencies = emergencies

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
            if route == 'emergencies':
                if self.emergencies is None:
                    raise MissingError('应急切区接口未启用')
                return self.emergencies.record(self.archive, data.get('snapshot'), data.get('policy', {}))
        if verb == 'GET':
            if route == 'health':
                return {'status': 'ok'}
            if route == 'example':
                return example.sample()
            if route == 'rehearsals':
                return {'ids': self.archive.store.keys('rehearsals')}
            if route == 'emergencies':
                if self.emergencies is None:
                    raise MissingError('应急切区接口未启用')
                return self.emergencies.list()
            group, _, key = route.partition('/')
            if group == 'snapshots' and key:
                return {'id': key, **self.archive.input(key).data}
            if group == 'rehearsals' and key:
                identity, _, action = key.partition('/')
                operations = {'': self.archive.get, 'bundle': self.archive.bundle, 'replay': self.archive.replay}
                if action in operations:
                    return operations[action](identity)
            if group == 'emergencies' and key and self.emergencies is not None:
                identity, _, action = key.partition('/')
                if action == '':
                    return self.emergencies.get(identity)
                if action == 'bundle':
                    return self.emergencies.bundle(identity, self.archive)
                if action == 'replay':
                    return self.emergencies.replay(identity, self.archive)
        raise MissingError('接口不存在')
