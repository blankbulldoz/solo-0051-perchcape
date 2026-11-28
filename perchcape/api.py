from . import example, inspection, rules
from .errors import MissingError
from .fields import obj, text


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
            if route == 'contrasts':
                record = text(data.get('record'), '预演档案摘要')
                new = data.get('snapshot')
                if new is not None:
                    new = text(new, '新快照摘要')
                version = data.get('ruleset')
                if version is not None:
                    version = text(version, '规则版本')
                return self.archive.contrast(record, new, version)
        if verb == 'GET':
            if route == 'health':
                return {'status': 'ok'}
            if route == 'example':
                return example.sample()
            if route == 'rulesets':
                return rules.catalogue()
            if route == 'rehearsals':
                return {'ids': self.archive.store.keys('rehearsals')}
            group, _, key = route.partition('/')
            if group == 'snapshots' and key:
                return {'id': key, **self.archive.input(key).data}
            if group == 'rehearsals' and key:
                identity, _, action = key.partition('/')
                operations = {'': self.archive.get, 'bundle': self.archive.bundle,
                              'replay': self.archive.replay, 'contrast': self.archive.contrast}
                if action in operations:
                    return operations[action](identity)
        raise MissingError('接口不存在')
