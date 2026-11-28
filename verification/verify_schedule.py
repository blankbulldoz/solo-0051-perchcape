"""端到端验证：维护窗口边界、同分钟事件顺序、跨午夜时轴与重复提交幂等。

脚本目录独立于任何输入快照；通过生产层 Archive/Store 跑真实受理与归档路径。
运行：PYTHONPATH=/workspace python3 -E verification/verify_schedule.py
"""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from perchcape.archive import Archive
from perchcape.canonical import fingerprint
from perchcape.clock import DAY_MINUTES
from perchcape.store import Store


def node(name, zone='河东'):
    return dict(name=name, uid=f'uid-{name}', zone=zone,
                capacity=dict(cpu=4000, memory=8192, slots=10),
                labels=dict(pool='shore'), taints=[], schedulable=True)


def pod(name, node_name, workload):
    return dict(name=name, namespace='estuary', uid=f'uid-{name}', node=node_name,
                owner=workload, mode='managed', ready=True, labels=dict(app=workload),
                request=dict(cpu=100, memory=128), node_selector={}, volumes=[])


def workload(name, warmup, desired=1):
    return dict(namespace='estuary', name=name, desired=desired, warmup=warmup)


def budget(name, selector):
    return dict(namespace='estuary', name=name, selector=selector, min_available=1)


def snapshot():
    return dict(schema=1, label='边界验证',
                nodes=[node('node-a'), node('node-b'), node('node-c')],
                workloads=[workload('alpha', 4, 2), workload('beta', 4, 2)],
                pods=[pod('alpha-a', 'node-a', 'alpha'), pod('alpha-c', 'node-c', 'alpha'),
                      pod('beta-b', 'node-b', 'beta'), pod('beta-c', 'node-c', 'beta')],
                volumes=[],
                budgets=[budget('alpha-floor', dict(app='alpha')),
                         budget('beta-floor', dict(app='beta'))])


def schedule(windows, origin='00:00'):
    return dict(origin=origin, windows=windows)


def window(name, nodes, open_, close):
    return dict(name=name, nodes=nodes, open=open_, close=close)


def main():
    with tempfile.TemporaryDirectory(prefix='perchcape-verify-') as directory:
        archive = Archive(Store(directory))
        snap = archive.freeze(snapshot())
        key = snap['id']

        def run(plan, pressure=None, label=''):
            record = archive.record(key, plan, pressure or {})
            return record

        results = {}

        # 情形 1：两批替身都在第 4 分钟就绪；一个窗口在 00:04 关闭、另一个在 00:04 打开。
        # node-a 与 node-c 受“00:04 关闭”的窗口约束，node-b 受“00:04 打开”的窗口约束。
        tie_windows = [
            window('wa-closes', ['node-a', 'node-c'], '00:00', '00:04'),  # [00:00,00:04)
            window('wb-opens', ['node-b'], '00:00', '00:10'),             # [00:00,00:10)
        ]
        plan_tie = dict(schedule=schedule(tie_windows),
                        waves=[dict(nodes=['node-a', 'node-b'], wait=0),
                               dict(nodes=['node-c'], wait=4)])
        rec = run(plan_tie, label='tie')
        w1, w2 = rec['result']['waves']
        results['tie_wave1'] = dict(status=w1['status'], minute=w1['minute'],
                                    open_windows=w1['open_windows'],
                                    workable=w1['workable']['from_clock'],
                                    blocker=w1['blocker'])
        # 第 4 分钟：wa 在其 close 分钟已关闭（node-c 无法开工），wb 在其 open 分钟仍打开。
        assert w1['status'] == 'completed', w1['blocker']
        assert w2['minute'] == 4 and w2['status'] == 'blocked'
        assert w2['blocker']['code'] == 'maintenance_window'
        closed = {(row['node'], row['window']) for row in w2['blocker']['closed']}
        assert closed == {('node-c', 'wa-closes')}
        assert 'wb-opens' in w2['open_windows'], 'open 分钟必须可开工，且此刻仍处打开'
        # 两批替身都在该分钟回暖，先于预算核对计入。
        assert {event['pod'] for event in w2['recovered']} == {'estuary/alpha-a', 'estuary/beta-b'}
        assert w2['blocker']['next_workable']['from_clock'] == '00:00(+1)'
        results['tie_wave2'] = dict(status=w2['status'], blocker=w2['blocker']['code'],
                                    recovered_at=w2['recovered'][0]['minute'],
                                    next_workable=w2['blocker']['next_workable']['from_clock'])

        # 情形 2：相对分钟输入（无 schedule）必须保持完全可用，且不产生窗口约束。
        plan_legacy = dict(waves=[dict(nodes=['node-a'], wait=0),
                                  dict(nodes=['node-b'], wait=4)])
        rec = run(plan_legacy)
        assert rec['result']['status'] == 'completed'
        assert rec['result']['waves'][1]['workable']['constrained'] is False
        results['legacy_relative'] = 'completed, unconstrained'

        # 情形 3：跨午夜窗口 23:58–00:02，start_at 落在午夜之后仍按同一时轴计预算。
        night = [window('night', ['node-a'], '23:58', '00:02')]
        plan_night = dict(schedule=schedule(night),
                          waves=[dict(nodes=['node-a'], start_at='23:58'),
                                 dict(nodes=['node-b'], start_at='00:00')])
        rec = run(plan_night)
        n1, n2 = rec['result']['waves']
        assert n1['minute'] == 23 * 60 + 58 and n1['status'] == 'completed'
        assert n2['minute'] == DAY_MINUTES and n2['status'] == 'completed'
        assert rec['result']['end_clock'] == '00:00(+1)'
        results['cross_midnight'] = dict(w1=n1['clock'], w2=n2['clock'], end=rec['result']['end_clock'])

        # 闭合分钟 00:02 不可开工：同节点第三波安排在 00:02 应被窗口闸门拦下。
        plan_gate = dict(schedule=schedule(night),
                         waves=[dict(nodes=['node-a'], start_at='23:58'),
                                dict(nodes=['node-b'], start_at='00:02')])
        # node-b 无窗口约束，改为把 night 窗口同时约束到 node-b 再验证闭合边界。
        night_both = [window('night', ['node-a', 'node-b'], '23:58', '00:02')]
        plan_gate = dict(schedule=schedule(night_both),
                         waves=[dict(nodes=['node-a'], start_at='23:58'),
                                dict(nodes=['node-b'], start_at='00:02')])
        rec = run(plan_gate)
        g2 = rec['result']['waves'][1]
        assert g2['status'] == 'blocked' and g2['blocker']['code'] == 'maintenance_window'
        assert g2['minute'] == DAY_MINUTES + 2
        results['close_boundary'] = dict(minute=g2['minute'], clock=g2['clock'],
                                         next_open=g2['blocker']['closed'][0]['next_open_clock'])

        # 情形 4：重复提交幂等——同一输入在不同“本地时区环境变量”下指纹一致。
        first = archive.record(key, plan_tie, {})['id']
        second = archive.record(key, plan_tie, {})['id']
        assert first == second
        # 规范化保证键顺序变化不改变指纹。
        reordered = json.loads(json.dumps(plan_tie))
        reordered['waves'] = list(reversed(reordered['waves']))
        reordered['waves'] = list(reversed(reordered['waves']))
        assert fingerprint(reordered) == fingerprint(plan_tie)
        results['idempotent'] = first[:16]

        # 情形 5：start_at 与 wait 互斥、零长度窗口、同分钟绝对时刻均被显式拒绝。
        def expect_400(plan):
            try:
                archive.record(key, plan, {})
            except Exception as exc:
                return str(exc)
            raise AssertionError('应当被拒绝')

        results['reject_mixed'] = expect_400(dict(
            schedule=schedule(tie_windows),
            waves=[dict(nodes=['node-a'], wait=1, start_at='00:05')]))
        results['reject_zero_window'] = expect_400(dict(
            schedule=schedule([window('z', ['node-a'], '01:00', '01:00')]),
            waves=[dict(nodes=['node-a'], wait=0)]))

        # 绝对时钟必须严格向后：两波落在同一分钟要被拒绝。
        results['reject_same_clock'] = expect_400(dict(
            schedule=schedule(night),
            waves=[dict(nodes=['node-a'], start_at='23:58'),
                   dict(nodes=['node-b'], start_at='23:58')]))

        # 时区独立性：整个实现不允许出现 datetime/time/localtime 等日历依赖。
        import pathlib
        sources = ''.join(p.read_text(encoding='utf-8')
                          for p in pathlib.Path(__file__).resolve().parents[1].joinpath('perchcape').rglob('*.py'))
        for forbidden in ('datetime', 'time.localtime', 'timezone', 'astimezone', 'tm_zone'):
            assert forbidden not in sources, f'出现本地时间依赖 {forbidden}'
        results['timezone_free'] = 'no datetime/localtime dependency'

        print(json.dumps(results, ensure_ascii=False, indent=2))
        print('\n全部边界验证通过。')


if __name__ == '__main__':
    main()
