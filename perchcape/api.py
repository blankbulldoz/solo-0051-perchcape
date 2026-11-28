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
            if route == 'runbooks':
                return self.archive.derive(data.get('rehearsal'))
            group, _, key = route.partition('/')
            if group == 'runbooks' and key:
                identity, _, action = key.partition('/')
                if action == 'backfills':
                    return self.archive.backfill(identity, data)
        if verb == 'GET':
            if route == 'health':
                return {'status': 'ok'}
            if route == 'example':
                return example.sample()
            if route == 'rehearsals':
                return {'ids': self.archive.store.keys('rehearsals')}
            if route == 'runbooks':
                return {'ids': self.archive.store.keys('runbooks')}
            group, _, key = route.partition('/')
            if group == 'snapshots' and key:
                return {'id': key, **self.archive.input(key).data}
            if group == 'rehearsals' and key:
                identity, _, action = key.partition('/')
                operations = {'': self.archive.get, 'bundle': self.archive.bundle,
                              'replay': self.archive.replay, 'runbook': self.archive.derive}
                if action in operations:
                    return operations[action](identity)
            if group == 'runbooks' and key:
                identity, _, action = key.partition('/')
                operations = {'': self.archive.worksheet, 'sheet': self.archive.sheet,
                              'view': self.archive.view, 'backfills': self.archive.backfills,
                              'bundle': self.archive.runbook_bundle}
                if action in operations:
                    return operations[action](identity)
        raise MissingError('接口不存在')
