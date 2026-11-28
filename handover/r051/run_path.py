#!/usr/bin/env python3
"""r051 交接诊断路径：照回暖表等够后下一波仍撤不了。

一键复演：在仓库根目录执行
    python3 handover/r051/run_path.py
脚本会启动临时栖岬服务（临时状态目录，不碰 .perchcape-state），
冻结 inputs/ 下三份快照，按 inputs/plans.json 顺序执行 7 次预演，
把每轮证据写入 evidence/ 并校验预期签名。全部通过时退出码为 0。
"""
import json
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
EVIDENCE = HERE / 'evidence'
PREFIX = '/api/perchcape/'


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


class Client:
    def __init__(self, port):
        self.base = f'http://127.0.0.1:{port}{PREFIX}'

    def call(self, route, payload=None):
        body = json.dumps(payload).encode() if payload is not None else None
        headers = {'Content-Type': 'application/json'} if body else {}
        req = urllib.request.Request(self.base + route, data=body, headers=headers)
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.load(resp)


def start_server(port, state_dir):
    proc = subprocess.Popen(
        [sys.executable, '-m', 'perchcape', '--port', str(port), '--state-dir', str(state_dir)],
        cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    client = Client(port)
    for _ in range(100):
        try:
            if client.call('health')['status'] == 'ok':
                return proc, client
        except Exception:
            time.sleep(0.1)
    proc.kill()
    raise SystemExit('栖岬服务未能在 10 秒内就绪')


def save(name, payload):
    path = EVIDENCE / name
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n')
    return path


def wave2(record):
    return record['result']['waves'][1]


def check(label, condition, detail):
    mark = 'PASS' if condition else 'FAIL'
    print(f'  [{mark}] {label}: {detail}')
    if not condition:
        raise SystemExit(f'校验失败: {label} — {detail}')


def resources_rows(wave):
    blocker = wave.get('blocker') or {}
    return {row['node']: row for row in blocker.get('candidates', [])
            if any(r['code'] == 'resources' for r in row['reasons'])}


def main():
    plans = json.loads((HERE / 'inputs/plans.json').read_text())
    EVIDENCE.mkdir(exist_ok=True)
    port = free_port()
    with tempfile.TemporaryDirectory(prefix='perchcape-r051-') as state_dir:
        proc, client = start_server(port, state_dir)
        try:
            run(client, plans)
        finally:
            proc.terminate()
            proc.wait(timeout=5)


def run(client, plans):
    frozen = {}
    for key, filename in plans['snapshots'].items():
        raw = json.loads((HERE / 'inputs' / filename).read_text())
        frozen[key] = client.call('snapshots', raw)['id']
        print(f'快照 {key} = {filename} -> {frozen[key]}')

    # 静态视角对照：直接查 beacon-1 的替身候选（含 r2 同款预留）。
    # inspect 只按快照当前状态试算，不含第一波替身落位后的占用，
    # 因此 heron-shale 显示可落位——静态核对不足以发现本案例。
    static = client.call('inspect', {'snapshot': frozen['s0'],
                                     'pressure': {'reserves': {'heron-shale': {'cpu': 300}}},
                                     'pod': 'estuary/beacon-1'})
    save('inspect-beacon-1-static.json', static)
    eligible = sorted(row['node'] for row in static['candidates'] if row['eligible'])
    print(f'\n静态 inspect(estuary/beacon-1, 预留 300m): 可落位 {eligible}（第一波落位前视角）')

    records = {}
    print('\n== 逐步预演 ==')
    for spec in plans['runs']:
        label = spec['label']
        payload = {'snapshot': frozen[spec['snapshot']], 'waves': spec['waves'],
                   'pressure': spec['pressure']}
        record = client.call('rehearsals', payload)
        records[label] = record
        save(f'{label}.json', record)
        result = record['result']
        wave = wave2(record)
        blocker = (wave.get('blocker') or {}).get('code', '-')
        print(f"{label}: 预演 {record['id'][:12]}… 状态 {result['status']} "
              f"第二波 {wave['status']} 阻断 {blocker} 存档分钟 {result['end_minute']}")

    print('\n== 签名校验 ==')
    base = records['baseline']['result']
    check('baseline', base['status'] == 'completed', '无压力且等够回暖时两波都应完成')

    r1rec = records['r1-standin-not-ready']
    r1 = r1rec['result']
    r1w2 = wave2(r1rec)
    check('r1 阻断码', r1w2['blocker']['code'] == 'budget',
          f"第一次阻断来自预算（{r1w2['blocker']['budgets']}）")
    check('r1 替身未就绪', any(p['pod'] == 'estuary/beacon-0' and p['minute'] == 4
                               for p in r1['pending']),
          f"第 3 分钟执行时 beacon-0 替身第 4 分钟才就绪: pending={r1['pending']}")
    check('r1 预算未过', any(not row['allowed'] for row in r1w2['budgets']),
          'beacon-min after=1 < minimum=2')

    r2rec = records['r2-incident-no-placement']
    r2w2 = wave2(r2rec)
    check('r2 预算全部通过', all(row['allowed'] for row in r2w2['budgets']),
          '等够 4 分钟后 beacon-min/core-floor/sounder-floor 全部 allowed=true（最早改变结论的观测）')
    check('r2 阻断码', r2w2['blocker']['code'] == 'no_placement',
          f"预算过了仍撤不了，阻断={r2w2['blocker']['code']} pod={r2w2['blocker']['pod']}")
    r2res = resources_rows(r2w2)
    check('r2 资源签名', list(r2res) == ['heron-shale']
          and r2res['heron-shale']['reasons'][-1]['missing'] == {'cpu': 50},
          f"唯一 resources 拒绝在 heron-shale，缺 cpu 50m: {list(r2res)}")
    r2cand = {row['node']: row for row in r2w2['blocker']['candidates']}
    check('r2 卷区行是背景噪声',
          any(x['code'] == 'volume_zone' for x in r2cand['tern-reed']['reasons']),
          'tern-reed 的 volume_zone 在健康基线中同样存在，不是本次致因')

    r3rec = records['r3-control-volume-zone']
    r3w1 = r3rec['result']['waves'][0]
    r3w2 = wave2(r3rec)
    check('r3 第一波完成', r3w1['status'] == 'completed',
          '对照组第一波正常撤离 tern-reed，与 r2 形状一致')
    check('r3 预算全部通过', all(row['allowed'] for row in r3w2['budgets']),
          '对照组同样等够回暖，预算不是阻断项')
    r3cand = {row['node']: row for row in r3w2['blocker']['candidates']}
    check('r3 卷落区签名', not resources_rows(r3w2) and all(
        any(x['code'] == 'volume_zone' for x in row['reasons']) for row in r3cand.values()),
        '全部候选无一 resources 行，且每个节点都被 volume_zone 拒绝')

    v1 = records['v1-r2-fix-resources']['result']
    check('v1 验证 r2 归因', v1['status'] == 'completed',
          '预留 300->250（释放 50m）后第二波完成，资源不足归因成立')
    v2 = records['v2-r3-fix-zone']['result']
    check('v2 验证 r3 归因', v2['status'] == 'completed',
          'soundings 改回 河东 后同一波次计划完成，卷落区归因成立')
    v3 = records['v3-r2-alt-widen-zone']['result']
    check('v3 r2 备选处置', v3['status'] == 'completed',
          '放宽卷区到 河东+河西 也能解锁 r2：r2 处在两约束交点')

    print('\n== 最终状态对比陷阱 ==')
    finals = {label: (rec['result']['status'], wave2(rec)['status'],
                      (wave2(rec).get('blocker') or {}).get('code'))
              for label, rec in records.items() if label.startswith(('r1', 'r2', 'r3'))}
    for label, summary in finals.items():
        print(f'  {label}: 预演={summary[0]} 第二波={summary[1]} 阻断码={summary[2]}')
    check('最终状态无法区分', len({(s[0], s[1]) for s in finals.values()}) == 1,
          'r1/r2/r3 最终状态行完全相同；r2 与 r3 连阻断码都一样，必须读每波 budgets/candidates')

    print('\n== 复算归档（replay） ==')
    for label in ('r1-standin-not-ready', 'r2-incident-no-placement', 'r3-control-volume-zone'):
        identity = records[label]['id']
        replay = client.call(f'rehearsals/{identity}/replay')
        save(f'{label}.replay.json', replay)
        check(f'replay {label}', replay['matches'], f'{identity[:12]}… 复算一致')
    bundle = client.call(f"rehearsals/{records['r2-incident-no-placement']['id']}/bundle")
    save('r2-incident-no-placement.bundle.json', bundle)
    print(f'\n证据已写入 {EVIDENCE}')


if __name__ == '__main__':
    main()
