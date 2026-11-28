"""多团队替代维护安排的审批登记处。

候选档案提交后保持原样：同一团队再次提交只会让旧候选进入 superseded，
已确认（confirmed）的安排不会被新候选悄悄替换。撤销后所有待决候选立即
按新的共享时刻表重新评估。
"""
import threading
from contextlib import contextmanager

from . import RULESET, merger, rehearsal, scenario
from .canonical import fingerprint
from .errors import ConflictError, InputError, MissingError
from .fields import identity, obj, text

PENDING = 'pending'
CONFIRMED = 'confirmed'
REJECTED = 'rejected'
SUPERSEDED = 'superseded'
REVOKED = 'revoked'
ACTIVE_STATES = (PENDING, CONFIRMED)
LEDGER = 'ledger'


def read_team(raw):
    data = obj(raw, '候选安排')
    team = identity(data.get('team'), '团队标识')
    proposal = text(data.get('title', team), '候选标题')
    snapshot = text(data.get('snapshot'), '快照摘要')
    if len(snapshot) != 64:
        raise InputError('快照摘要必须为 64 位十六进制字符')
    pressure = data.get('pressure', {})
    return team, proposal, snapshot, pressure or {}


class Registry:
    def __init__(self, store):
        self.store = store
        self.lock = threading.RLock()

    @contextmanager
    def transaction(self):
        # 同一进程内串行化所有审批写入；HTTP 服务本身是多线程的。
        with self.lock:
            yield

    def _load(self):
        try:
            ledger = self.store.named_get('proposals', LEDGER)
        except MissingError:
            ledger = dict(version=1, proposals={}, order=[])
        return ledger

    def _save(self, ledger):
        self.store.named_put('proposals', LEDGER, ledger)

    def _get(self, ledger, key):
        try:
            return ledger['proposals'][key]
        except KeyError as exc:
            raise MissingError(f'找不到候选安排 {key}') from exc

    @staticmethod
    def _identity(team, snapshot, waves, stress):
        return fingerprint(dict(team=team, snapshot=snapshot, waves=waves, pressure=stress))[:16]

    def submit(self, archive, raw):
        team, title, snapshot_key, pressure_raw = read_team(raw)
        base = archive.input(snapshot_key)
        waves = scenario.read(raw, base)
        stress = scenario.pressure(pressure_raw, base)
        key = self._identity(team, snapshot_key, waves, stress)
        with self.transaction():
            ledger = self._load()
            existing = ledger['proposals'].get(key)
            if existing is not None and existing['status'] in ACTIVE_STATES:
                return existing, False
            record = dict(
                proposal=key, team=team, title=title, snapshot=snapshot_key, waves=waves,
                pressure=stress, status=PENDING, ruleset=RULESET,
                standalone=rehearsal_id(archive, base, waves, stress),
                supersede=None, conflicts=[], confirmable=True, created_seq=len(ledger['order']))
            # 同团队的旧待决候选留作证据，标记为被取代，不触碰已确认安排。
            for other in ledger['proposals'].values():
                if other['team'] == team and other['status'] == PENDING:
                    other['status'] = SUPERSEDED
                    other['supersede'] = key
            ledger['proposals'][key] = record
            if key not in ledger['order']:
                ledger['order'].append(key)
            self._save(ledger)
            self._revalidate(archive, ledger)
            return self._get(self._load(), key), True

    def listing(self):
        with self.transaction():
            ledger = self._load()
            return [self._view(ledger['proposals'][key]) for key in ledger['order']]

    def detail(self, key):
        with self.transaction():
            ledger = self._load()
            return self._view(self._get(ledger, key))

    @staticmethod
    def _view(record):
        return {field: record[field] for field in (
            'proposal', 'team', 'title', 'snapshot', 'waves', 'pressure', 'status',
            'ruleset', 'standalone', 'supersede', 'conflicts', 'confirmable', 'created_seq')}

    def preview(self, archive, key):
        with self.transaction():
            ledger = self._load()
            record = self._get(ledger, key)
            base = archive.input(record['snapshot'])
            current = self._confirmed(ledger)
            alone = merger.evaluate(base, [record])
            combined = merger.evaluate(base, current + [record])
            return dict(proposal=key, status=record['status'], standalone=alone,
                        merged=combined, conflicts=combined['conflicts'],
                        confirmable=self._confirmable(record, combined))

    def confirm(self, archive, key):
        with self.transaction():
            ledger = self._load()
            record = self._get(ledger, key)
            if record['status'] == CONFIRMED:
                return self._view(record)
            if record['status'] != PENDING:
                raise InputError(f'候选 {key} 处于 {record["status"]} 状态，不能确认')
            base = archive.input(record['snapshot'])
            confirmed = self._confirmed(ledger)
            if any(other['snapshot'] != record['snapshot'] for other in confirmed):
                conflicts = [dict(code='snapshot_mismatch', proposals=[key])]
                record['conflicts'] = conflicts
                record['confirmable'] = False
                self._save(ledger)
                raise ConflictError(self._conflict_message(conflicts), conflicts)
            evaluation = merger.evaluate(base, confirmed + [record])
            if evaluation['conflicts']:
                self._save(ledger)
                raise ConflictError(self._conflict_message(evaluation['conflicts']),
                                    evaluation['conflicts'])
            record['status'] = CONFIRMED
            record['conflicts'] = []
            record['confirmable'] = True
            self._save(ledger)
            self._revalidate(archive, ledger)
            return self._get(self._load(), key)

    def reject(self, key):
        with self.transaction():
            ledger = self._load()
            record = self._get(ledger, key)
            if record['status'] != PENDING:
                raise InputError(f'候选 {key} 处于 {record["status"]} 状态，不能驳回')
            record['status'] = REJECTED
            self._save(ledger)
            return self._view(record)

    def revoke(self, archive, key):
        with self.transaction():
            ledger = self._load()
            record = self._get(ledger, key)
            if record['status'] != CONFIRMED:
                raise InputError(f'候选 {key} 处于 {record["status"]} 状态，不能撤销')
            record['status'] = REVOKED
            self._save(ledger)
            # 撤销改变共享时刻表，所有待决候选必须按新时刻表重新评估。
            self._revalidate(archive, ledger)
            return self._get(self._load(), key)

    def schedule(self, archive):
        with self.transaction():
            ledger = self._load()
            confirmed = self._confirmed(ledger)
            if not confirmed:
                return dict(proposals=[], merged=None, conflicts=[])
            snapshots = {record['snapshot'] for record in confirmed}
            if len(snapshots) != 1:
                raise InputError('已确认安排引用了不同快照，无法合并时刻表')
            base = archive.input(snapshots.pop())
            evaluation = merger.evaluate(base, confirmed)
            return dict(proposals=[record['proposal'] for record in confirmed],
                        merged=evaluation, conflicts=evaluation['conflicts'])

    @staticmethod
    def _confirmed(ledger):
        return [ledger['proposals'][key] for key in ledger['order']
                if ledger['proposals'][key]['status'] == CONFIRMED]

    @staticmethod
    def _confirmable(record, evaluation):
        return record['status'] == PENDING and not evaluation['conflicts']

    def _revalidate(self, archive, ledger):
        """依据当前已确认时刻表重算每个待决候选的合并冲突。"""
        confirmed = self._confirmed(ledger)
        for record in ledger['proposals'].values():
            if record['status'] != PENDING:
                record['confirmable'] = record['status'] == CONFIRMED
                continue
            base = archive.input(record['snapshot'])
            if any(other['snapshot'] != record['snapshot'] for other in confirmed):
                evaluation = dict(conflicts=[dict(code='snapshot_mismatch',
                                                   proposals=[record['proposal']])])
            else:
                evaluation = merger.evaluate(base, confirmed + [record])
            record['conflicts'] = evaluation['conflicts']
            record['confirmable'] = not evaluation['conflicts']
        self._save(ledger)

    @staticmethod
    def _conflict_message(conflicts):
        head = conflicts[0]
        if head['code'] == 'maintenance_overlap':
            return (f'维护目标重叠：节点 {head["node"]} 被多个团队在同一时段承诺 '
                    f'（{"、".join(head["teams"])}）')
        if head['code'] == 'merged_rehearsal_blocked':
            blocker = head['blocker']
            return f'合并预演在第 {head["wave"]} 波阻断：{blocker["code"]}'
        if head['code'] == 'snapshot_mismatch':
            return '候选与已确认安排基于不同快照，不能进入同一时刻表'
        return f'审批冲突：{head["code"]}'


def rehearsal_id(archive, base, waves, stress):
    """候选单独执行时对应的预演档案标识，用于与合并预演互相印证。"""
    inputs = dict(snapshot=base.id, waves=waves, pressure=stress, ruleset=RULESET)
    payload = dict(inputs=inputs, result=rehearsal.simulate(base, waves, stress))
    return fingerprint(payload)
