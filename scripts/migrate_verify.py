#!/usr/bin/env python3
"""端到端迁移演练：旧文件目录 → SQLite，全程只读旧目录并保留回退路径。

用法：
    python3 -I scripts/migrate_verify.py [--workdir /tmp/perchcape-migration]

脚本与数据目录分离；所有对档案目录的访问都通过包的生产接口完成。
退出码 0 表示全部断言通过。
"""
import argparse
import json
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# 数据目录与脚本目录分离：只有工作区源码进入 sys.path，夹具目录永不进入，
# 避免数据中的 json.py 之类被解释器加载。
sys.path.insert(0, str(ROOT))


def run(*args, check=True):
    proc = subprocess.run([sys.executable, '-I', '-c',
                           'import sys; sys.path.insert(0, %r); '
                           'from perchcape.__main__ import main; main()' % str(ROOT),
                           *args],
                          cwd=ROOT, text=True, capture_output=True)
    if check and proc.returncode != 0:
        raise SystemExit(f'命令失败: {args}\n{proc.stderr}\n{proc.stdout}')
    return proc


def http_get(url):
    with urllib.request.urlopen(url, timeout=5) as response:
        return json.loads(response.read().decode())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--workdir', default='/tmp/perchcape-migration-e2e')
    args = parser.parse_args()
    work = Path(args.workdir)
    legacy = work / 'legacy-archive'
    state = work / 'sqlite-state'

    print('== 1. 构造旧文件档案目录（共享快照/悬挂档案/截断记录） ==')
    fixture = json.loads(run('--state-dir', str(work / 'unused'),
                             'fixture', '--output', str(legacy)).stdout)
    print(json.dumps(fixture, ensure_ascii=False, indent=2))
    shared = fixture['shared_snapshot']
    truncated = fixture['rehearsals']['r5_truncated_unparseable']
    dangling = fixture['rehearsals']['r4_dangling_missing_snapshot']

    print('== 2. 中断演练：迁入 1 条后停止 ==')
    interrupted = json.loads(run('--state-dir', str(state),
                                 'migrate', '--source', str(legacy),
                                 '--fail-after', '1').stdout)
    assert interrupted['summary']['interrupted'] is True
    print(json.dumps(interrupted['summary'], ensure_ascii=False))

    print('== 3. 重启续跑完成迁移 ==')
    report = json.loads(run('--state-dir', str(state),
                            'migrate', '--source', str(legacy)).stdout)
    print(json.dumps(report['summary'], ensure_ascii=False))
    assert report['summary']['needs_repair'] == 1
    assert report['needs_repair'][0]['id'] == truncated
    assert report['not_replayable'][0]['rehearsal'] == dangling
    assert any(row['snapshot'] == shared and row['rehearsals'] == 2
               for row in report['summary']['shared_snapshots'])

    print('== 4. 重复迁入：必须全部幂等跳过、身份集合不变 ==')
    rerun = json.loads(run('--state-dir', str(state),
                           'migrate', '--source', str(legacy)).stdout)
    skipped = rerun['summary']['skipped_already_present']
    assert sum(skipped.values()) > 0
    assert sum(rerun['summary']['migrated'].values()) == 0
    print(json.dumps(rerun['summary'], ensure_ascii=False))

    print('== 5. 身份/内容 parity 校验 ==')
    parity = json.loads(run('--state-dir', str(state),
                            'verify', '--source', str(legacy)).stdout)
    assert parity['all_valid_identities_preserved']
    assert parity['missing_in_sqlite'] == {'snapshots': [], 'rehearsals': []}
    assert len(parity['unparseable_files']['rehearsals']) == 1
    print('parity OK:', {k: len(v) for k, v in parity['identical'].items()})

    print('== 6. 切换后值班台（SQLite 后端）读路径抽查 ==')
    launcher = ('import sys; sys.path.insert(0, %r); '
                'from perchcape.__main__ import main; main()' % str(ROOT))
    server_proc = subprocess.Popen(
        [sys.executable, '-I', '-c', launcher, '--port', '8791',
         '--state-dir', str(state), '--backend', 'sqlite'],
        cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        base = 'http://127.0.0.1:8791/api/perchcape'
        for _ in range(50):
            try:
                http_get(base + '/health')
                break
            except OSError:
                import time
                time.sleep(0.1)
        ids = http_get(base + '/rehearsals')['ids']
        assert truncated not in ids, '截断记录不应对值班台可见'
        assert dangling in ids, '悬挂证据本身应可列出、可下载'
        bundle = http_get(base + f'/rehearsals/{dangling}/bundle')
        assert bundle['replayable'] is False
        replay = http_get(base + f'/rehearsals/{dangling}/replay')
        assert replay['matches'] is None and replay['reason'] == 'missing_snapshot'
        sample_id = next(i for i in ids if i != dangling)
        clean_replay = http_get(base + f'/rehearsals/{sample_id}/replay')
        assert clean_replay['matches'] is True
        status = http_get(base + '/migration-status')
        assert status['backend'] == 'sqlite'
        print('SQLite 读路径 OK：列表', len(ids), '条；迁移轮次',
              len(status['migration_runs']))
    finally:
        server_proc.terminate()
        server_proc.wait(timeout=5)

    print('== 7. 回退路径：旧文件目录仍可直接起服务（迁移未改写旧目录） ==')
    fallback = subprocess.Popen(
        [sys.executable, '-I', '-c', launcher, '--port', '8792',
         '--state-dir', str(legacy), '--backend', 'file'],
        cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        for _ in range(50):
            try:
                old_ids = http_get('http://127.0.0.1:8792/api/perchcape/health')
                break
            except OSError:
                import time
                time.sleep(0.1)
        old_ids = http_get('http://127.0.0.1:8792/api/perchcape/rehearsals')['ids']
        assert truncated in old_ids, '回退时旧目录原貌必须保留（含截断文件名）'
        print('回退读路径 OK：旧目录列表', len(old_ids), '条，原文件未被迁移修改')
    finally:
        fallback.terminate()
        fallback.wait(timeout=5)

    print('\n全部迁移断言通过。')


if __name__ == '__main__':
    main()
