from . import example, inspection
from .errors import MissingError
from .fields import obj
from .handover import Handover


PREFIX = '/api/perchcape/'


class API:
    def __init__(self, archive):
        self.archive = archive
        self.handovers = Handover(archive)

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
            if route == 'handovers':
                return self.handovers.create(data)
        if verb == 'GET':
            if route == 'health':
                return {'status': 'ok'}
            if route == 'example':
                return example.sample()
            if route == 'rehearsals':
                return {'ids': self.archive.store.keys('rehearsals')}
            if route == 'handovers':
                return self.handovers.list()
            group, _, rest = route.partition('/')
            if group == 'snapshots' and rest:
                return {'id': rest, **self.archive.input(rest).data}
            if group == 'handovers' and rest:
                identity, _, action = rest.partition('/')
                if action == '':
                    return self.handovers.status(identity)
                if action == 'package':
                    return ('package', identity)
                raise MissingError('接口不存在')
            if group == 'rehearsals' and rest:
                identity, _, action = rest.partition('/')
                operations = {'': self.archive.get, 'bundle': self.archive.bundle, 'replay': self.archive.replay}
                if action in operations:
                    return operations[action](identity)
        raise MissingError('接口不存在')
