from . import example, inspection
from .errors import MissingError
from .fields import obj
from .maintenance import Maintenance


PREFIX = '/api/perchcape/'


class API:
    def __init__(self, archive):
        self.archive = archive
        self.maintenance = Maintenance(archive.store)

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
            if route == 'evidence/export':
                return self.maintenance.export(data.get('ids'))
            if route == 'evidence/import':
                return self.maintenance.restore(data, source=data.get('source', 'import'))
            if route == 'evidence/clean':
                return self.maintenance.clean(data.get('destination'))
        if verb == 'GET':
            if route == 'health':
                return self.probe()
            if route == 'example':
                return example.sample()
            if route == 'rehearsals':
                return {'ids': self.archive.store.keys('rehearsals')}
            if route == 'evidence':
                return self.maintenance.inventory()
            if route == 'evidence/verify':
                return self.maintenance.verify()
            if route == 'evidence/replays':
                return self.maintenance.replays(self.archive)
            if route == 'evidence/resume':
                return self.maintenance.resume(self.archive)
            group, _, key = route.partition('/')
            if group == 'snapshots' and key:
                return {'id': key, **self.archive.input(key).data}
            if group == 'rehearsals' and key:
                identity, _, action = key.partition('/')
                operations = {'': self.archive.get, 'bundle': self.archive.bundle, 'replay': self.archive.replay}
                if action in operations:
                    return operations[action](identity)
        raise MissingError('接口不存在')

    def probe(self):
        store = self.archive.store
        counts = {kind: len(store.keys(kind)) for kind in ('snapshots', 'rehearsals')}
        return {'status': 'ok', 'state_directory': str(store.directory), **counts}
