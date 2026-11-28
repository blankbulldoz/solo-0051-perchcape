from . import RULESET, correction, impact, rehearsal, scenario, snapshot
from .canonical import fingerprint
from .errors import IntegrityError


class Archive:
    def __init__(self, store):
        self.store = store

    # ---- snapshots -------------------------------------------------------
    def freeze(self, raw):
        value = snapshot.read(raw)
        self.store.put('snapshots', value.id, value.data)
        return {'id': value.id, **value.data}

    def input(self, key):
        raw = self.store.get('snapshots', key)
        if fingerprint(raw) != key:
            raise IntegrityError('快照内容摘要与引用不同')
        return snapshot.read(raw)

    # ---- partial corrections --------------------------------------------
    def correct(self, key, raw):
        base = self.input(key)
        change = correction.read(base, raw)
        revision = change.apply()
        payload = dict(parent=base.id, label=change.label, content=change.content,
                       snapshot=revision.data, snapshot_id=revision.id,
                       impact=impact.analyse(base, revision, change.overlay),
                       affected=self.affected(base.id, revision.id))
        # Write the closed child snapshot before its correction record: an interrupted write
        # leaves the parent readable and never points a record at a missing revision.
        self.store.put('snapshots', revision.id, revision.data)
        self.store.put('corrections', change.id, payload)
        return self.get_correction(change.id)

    def get_correction(self, key):
        record = self.store.get('corrections', key)
        if fingerprint(record['content']) != key:
            raise IntegrityError('更正记录摘要与引用不同')
        if fingerprint(record['snapshot']) != record['snapshot_id']:
            raise IntegrityError('更正子快照与其内容摘要不同')
        stored = self.store.get('snapshots', record['snapshot_id'])
        if stored != record['snapshot']:
            raise IntegrityError('更正子快照与冻结副本不同')
        return {'id': key, **record}

    def correction(self, key):
        record = self.get_correction(key)
        # Re-derive the child from the frozen parent and the stated overlay: the provenance
        # must reproduce the stored snapshot byte for byte.
        base = self.input(record['parent'])
        change = correction.replay(base, record['content'])
        revision = change.apply()
        if revision.id != record['snapshot_id'] or revision.data != record['snapshot']:
            raise IntegrityError('更正记录无法由父快照与更正内容复现')
        return {'id': key, **record, 'revision': revision}

    def affected(self, parent, child):
        """Archived rehearsals whose stored inputs point at the parent or the corrected child."""
        rows = []
        for identity in self.store.keys('rehearsals'):
            record = self.store.get('rehearsals', identity)
            used = record.get('inputs', {}).get('snapshot')
            if used in (parent, child):
                rows.append(dict(rehearsal=identity, status=record['result']['status'],
                                 snapshot=used,
                                 relation='parent' if used == parent else 'child'))
        return sorted(rows, key=lambda row: (row['rehearsal'], row['relation']))

    def refresh(self, key):
        """Re-run every archived rehearsal that used this correction's parent, on the child."""
        record = self.correction(key)
        revision = record['revision']
        rows = []
        for entry in record['affected']:
            old = self.get(entry['rehearsal'])
            rows.append(impact.refresh(revision, old) | {'relation': entry['relation']})
        return {'id': key, 'parent': record['parent'], 'snapshot': revision.id, 'rehearsals': rows}

    def review_queue(self):
        """Corrections a handover still has to re-check, with the candidates they move."""
        rows = []
        for key in self.store.keys('corrections'):
            record = self.get_correction(key)
            impacted = record['impact']
            rows.append(dict(
                correction=key, parent=record['parent'], snapshot=record['snapshot_id'],
                label=record['label'], affected=record['affected'],
                candidates=[dict(pod=entry['pod'], uid_before=entry['uid_before'],
                                 uid_after=entry['uid_after'],
                                 before=entry['before'], after=entry['after'])
                            for entry in impacted['candidates'] if entry['before'] != entry['after']],
                budgets=[dict(budget=entry['budget'], before=entry['before'], after=entry['after'])
                         for entry in impacted['budgets'] if entry['before'] != entry['after']],
                capacity=[dict(node=entry['node'], free_delta=entry['free_delta'])
                          for entry in impacted['capacity'] if entry['free_delta'] is not None
                          and any(entry['free_delta'].values())],
                replacements=impacted['replacements']))
        return sorted(rows, key=lambda row: row['correction'])

    # ---- rehearsals ------------------------------------------------------
    def record(self, key, plan, pressure):
        base = self.input(key)
        waves = scenario.read(plan, base)
        stress = scenario.pressure(pressure, base)
        inputs = dict(snapshot=base.id, waves=waves, pressure=stress, ruleset=RULESET)
        payload = dict(inputs=inputs, result=rehearsal.simulate(base, waves, stress))
        identity = fingerprint(payload)
        self.store.put('rehearsals', identity, payload)
        return {'id': identity, **payload}

    def get(self, key):
        payload = self.store.get('rehearsals', key)
        if fingerprint(payload) != key:
            raise IntegrityError('预演档案摘要与引用不同')
        return {'id': key, **payload}

    def bundle(self, key):
        record = self.get(key)
        snapshot_used = self.input(record['inputs']['snapshot'])
        # If the snapshot was produced by a partial correction, include the parent and the
        # stated edit so the exported evidence can be re-derived without this archive.
        lineage = []
        for identity in self.store.keys('corrections'):
            change = self.get_correction(identity)
            if change['snapshot_id'] == snapshot_used.id:
                lineage.append(dict(id=identity, parent=change['parent'],
                                    parent_snapshot=self.input(change['parent']).data,
                                    correction=change['content'],
                                    impact=change['impact'], affected=change['affected']))
        return dict(evidence=record, snapshot=snapshot_used.data, lineage=lineage)

    def replay(self, key):
        record = self.get(key)
        inputs = record['inputs']
        if inputs['ruleset'] != RULESET:
            raise IntegrityError('预演使用了不同的规则版本')
        snapshot_used = self.input(inputs['snapshot'])
        result = rehearsal.simulate(snapshot_used, inputs['waves'], inputs['pressure'])
        return {'id': key, 'matches': result == record['result'], 'result': result}
