"""独立复算已下载的证据包，不经过任何在线接口。

审计只依赖 Python 标准库和 :mod:`perchcape` 的公开函数。输入是
``GET rehearsals/{id}/bundle`` 原样落盘的 JSON，以及预期的档案标识。
审计重新计算摘要、用档案内的原快照与方案再跑一遍试算，并核对引用配对，
从而区分"读到旧原件、错误替换、缺件、文件不完整"四类路径。

返回结构化结果，供 HTTP 检查和人工复核共用。
"""
import json

from . import RULESET
from .canonical import fingerprint
from .errors import InputError
from .rehearsal import simulate
from .scenario import pressure, read as read_plan
from .snapshot import read as read_snapshot


class AuditFailure(RuntimeError):
    """离线审计无法确认证据链。"""


def _load(path):
    try:
        return json.loads(path.read_bytes())
    except FileNotFoundError as exc:
        raise AuditFailure('missing') from exc
    except (ValueError, UnicodeError) as exc:
        raise AuditFailure('incomplete') from exc


def audit_file(path, expected_identity):
    """审计落盘的 bundle 文件，返回各项核对结论。

    抛出 :class:`AuditFailure` 时，``args[0]`` 为机器可读的失败类别：
    ``missing``（缺件）、``incomplete``（文件不完整/无法解析）、
    ``malformed``（结构不完整或快照不满足 Schema 1）或
    ``conflict``（错误替换/摘要不匹配/复算不一致）。
    """
    bundle = _load(path)
    if not isinstance(bundle, dict) or set(bundle) != {'evidence', 'snapshot'}:
        raise AuditFailure('malformed')
    evidence, snapshot_raw = bundle['evidence'], bundle['snapshot']
    if not isinstance(evidence, dict) or set(evidence) < {'id', 'inputs', 'result'}:
        raise AuditFailure('malformed')
    inputs, result = evidence.get('inputs'), evidence.get('result')
    if not isinstance(inputs, dict) or not isinstance(result, dict):
        raise AuditFailure('malformed')
    if not {'snapshot', 'waves', 'pressure', 'ruleset'} <= set(inputs):
        raise AuditFailure('malformed')
    if not isinstance(snapshot_raw, dict):
        raise AuditFailure('malformed')

    checks = {}
    # 1. 下载件与请求的档案标识一致，且档案自摘要成立。
    checks['evidence_id_stable'] = evidence.get('id') == expected_identity
    record = {key: value for key, value in evidence.items() if key != 'id'}
    checks['evidence_digest'] = fingerprint(record) == expected_identity

    # 2. 内嵌快照是一份自洽的 Schema 1 快照，且摘要等于档案引用。
    try:
        snapshot = read_snapshot(snapshot_raw)
    except InputError as exc:
        raise AuditFailure('malformed') from exc
    checks['snapshot_digest'] = snapshot.id == inputs.get('snapshot')
    checks['snapshot_embedded_matches'] = fingerprint(snapshot_raw) == snapshot.id

    # 3. 档案引用的规则版本与当前复算规则一致，否则拒绝跨版本复算。
    checks['ruleset_current'] = inputs.get('ruleset') == RULESET

    # 4. 用档案内的原快照、原波次和原压力变体独立再试算一遍。
    try:
        waves = read_plan({'waves': inputs['waves']}, snapshot)
        stress = pressure(inputs['pressure'], snapshot)
    except InputError as exc:
        raise AuditFailure('malformed') from exc
    rerun = simulate(snapshot, waves, stress)
    checks['replay_matches'] = rerun == result
    checks['result_carries_ruleset'] = result.get('ruleset') == RULESET

    # 5. 结果自摘要必须与档案标识一致，防止结果被替换后只改外层。
    checks['result_bound_to_identity'] = fingerprint(
        dict(inputs=inputs, result=result)) == expected_identity

    if not all(checks.values()):
        raise AuditFailure('conflict')
    return {'identity': expected_identity, 'checks': checks,
            'snapshot_id': snapshot.id, 'status': result['status'],
            'wave_count': len(result['waves'])}
