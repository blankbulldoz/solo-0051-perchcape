"""并发读与写入完整性验证（独立脚本，数据目录与源码分离）。"""
import multiprocessing as mp
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from perchcape.errors import IntegrityError
from perchcape.sqlite_store import SqliteStore
from perchcape.store import FileStore

DB = '/tmp/perchcape-migration-e2e/sqlite-state/evidence.sqlite3'
LEGACY = '/tmp/perchcape-migration-e2e/legacy-archive'


def reader(pid, queue):
    store = SqliteStore(DB)  # 子进程独立连接
    ids = store.keys('rehearsals')
    record = store.get('rehearsals', ids[0])
    queue.put((pid, len(ids), sorted(record.keys())))
    store.close()


if __name__ == '__main__':
    ctx = mp.get_context('fork')
    queue = ctx.Queue()
    procs = [ctx.Process(target=reader, args=(i, queue)) for i in range(4)]
    for proc in procs:
        proc.start()
    results = [queue.get() for _ in procs]
    for proc in procs:
        proc.join()
    assert len({row[1] for row in results}) == 1, results
    print('4 进程并发读一致，各见证据数:', results[0][1])

    store = SqliteStore(DB)
    legacy = FileStore(LEGACY)
    snap_id = legacy.keys('snapshots')[0]
    payload = legacy.get('snapshots', snap_id)
    store.put('snapshots', snap_id, payload)  # 同内容重复写，幂等
    try:
        store.put('snapshots', snap_id, {'tampered': True})
        raise AssertionError('内容冲突未被拦截')
    except IntegrityError:
        print('身份篡改被拦截: IntegrityError')
    print('迁移后写入路径正常:', store.meta()['evidence'])
    store.close()
