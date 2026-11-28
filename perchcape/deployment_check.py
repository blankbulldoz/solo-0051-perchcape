"""一次发布与回退的操作验证。

在临时目录中启动一个主实例与一个辅助实例，走完：

1. 新建档案在主实例产生（新快照 + 新预演）；
2. 辅助实例按发布批次采纳：先发布一份旧快照的档案，再采纳第二份；
3. 只读班组导出合规证据并离线复算；
4. 包不完整时旧证据继续可查，退回前一有效版本。

退出码 0 表示全部断言通过。
"""
import json
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .api import API, PREFIX
from .archive import Archive
from .errors import InputError, IntegrityError, MissingError
from .http import READONLY_STATIC, server
from .readonly_api import ReadOnlyAPI
from .release import verify_export
from .release_tool import adopt, publish, verify_live
from .store import Store


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


class Client:
    def __init__(self, port, readonly=False):
        self.base = f'http://127.0.0.1:{port}'
        self.readonly = readonly

    def request(self, route, payload=None, status=200, api=True):
        headers = {'Content-Type': 'application/json'} if payload is not None else {}
        body = json.dumps(payload).encode() if payload is not None else None
        path = PREFIX + route if api else route
        try:
            result = urlopen(Request(self.base + path, data=body, headers=headers), timeout=5)
        except HTTPError as err:
            result = err
        with result:
            require(result.status == status,
                    f'{path} 期望 HTTP {status}，实际 {result.status}')
            return json.load(result) if api else result.read()

    def download(self, route):
        with urlopen(self.base + PREFIX + route, timeout=5) as response:
            return json.loads(response.read())


class Running:
    def __init__(self, api, static=None):
        self.app = server('127.0.0.1', 0, api, static)
        self.worker = Thread(target=self.app.serve_forever)
        self.worker.start()
        self.port = self.app.server_port

    def close(self):
        self.app.shutdown()
        self.worker.join()


def sample(shift=0):
    source = Path(__file__).resolve().parents[1] / 'examples' / 'estuary.json'
    data = json.loads(source.read_bytes())
    data['label'] = f'河口池 · 交接批次 {shift + 1}'
    for node in data['nodes']:
        node['uid'] = f'{node["uid"]}-batch{shift + 1}'
    data['snapshots'] = shift
    return data


def rehearse(client, snapshot, waves=None, pressure=None):
    waves = waves or [dict(nodes=['gull-ink'], wait=0), dict(nodes=['gull-sand'], wait=4)]
    return client.request('rehearsals', dict(snapshot=snapshot, waves=waves,
                                             pressure=pressure or {}))


def _results_only(source, packages):
    """Copy a release, drop every original snapshot and rewrite the manifest.

    The result is internally consistent as a file bundle (every file named by
    the manifest exists with the right digest) but no longer closes over the
    snapshots its records reference.
    """
    from .canonical import encode, fingerprint

    path = packages / 'results-only'
    if path.exists():
        shutil.rmtree(path)
    shutil.copytree(source, path)
    for entry in (path / 'snapshots').glob('*.json'):
        entry.unlink()
    manifest = json.loads((path / 'release.json').read_bytes())
    manifest['snapshots'] = []
    raw = encode(manifest)
    (path / 'release.json').write_bytes(raw)
    identity = fingerprint(manifest)
    return {'path': path, 'id': identity}


def run(root):
    root = Path(root)
    state = root / 'primary-state'
    release_root = root / 'release-root'
    release_root.mkdir(parents=True)

    primary = Running(API(Archive(Store(state))))
    readonly = None
    try:
        writer = Client(primary.port)
        first_raw = writer.request('example')
        first = writer.request('snapshots', first_raw)
        first_record = rehearse(writer, first['id'])
        require(first_record['result']['status'] == 'completed', '首批预演应可推进')

        # 发布批次 1：只含第一份档案。
        first_publish = publish(release_root, state, rehearsals=[first_record['id']])
        require(first_publish['published'] and first_publish['serving'], '首次发布应成功')
        require(first_publish['checks']['replay'], '首次发布应通过复算')

        readonly = Running(ReadOnlyAPI(release_root), READONLY_STATIC)
        reader = Client(readonly.port, readonly=True)
        status = reader.request('release')
        require(status['release'] == first_publish['release'] and status['readonly'], '辅助实例版本标识不符')
        listed = reader.request('rehearsals')['ids']
        require(listed == [first_record['id']], '辅助实例证据集合不符')
        bundle = reader.download(f'rehearsals/{first_record["id"]}/bundle')
        require(bundle['snapshot']['id'] == first['id'], '档案必须随附原快照')
        require(bundle['evidence']['result'] == first_record['result'], '随附结果与主实例不同')
        reader.request('releases', payload=None, status=404)

        # 只读：写入被拒，且不会产生证据。
        writer_write = reader.request('rehearsals', dict(snapshot=first['id'], waves=[]), status=405)
        require('只读' in writer_write['error'], '辅助实例应拒绝写入')
        reader.request('snapshots', first_raw, status=405)

        live = verify_live(release_root, first_publish['release'], f'http://127.0.0.1:{readonly.port}')
        require(live['serving'], '发布后核对应确认辅助实例在提供该版本')

        # 主实例继续接收新试算：新快照 + 新档案，但主实例仍在服务。
        second_raw = sample(1)
        second = writer.request('snapshots', second_raw)
        require(second['id'] != first['id'], '新快照摘要应不同')
        second_record = rehearse(writer, second['id'])
        require(second_record['id'] != first_record['id'], '新档案摘要应不同')
        require(writer.request('rehearsals')['ids'].count(second_record['id']) == 1, '主实例应持续受理新预演')

        # 辅助实例仍停留在批次 1，不夸大已看到的新历史。
        require(reader.request('rehearsals')['ids'] == [first_record['id']],
                '未采纳前辅助实例不应看到新档案')
        reader.request(f'rehearsals/{second_record["id"]}/bundle', status=404)

        # 分批采纳：把第二份 bundle 作为新发布批次叠加在批次 1 上。
        bundle_path = root / 'second-bundle.json'
        bundle_path.write_bytes(json.dumps(writer.download(f'rehearsals/{second_record["id"]}/bundle'),
                                          ensure_ascii=False).encode())
        adopted = adopt(release_root, bundle_path)
        require(adopted['activated'] and adopted['release'],
                '采纳批次应激活新版本')
        require(second_record['id'] in adopted['rehearsals'], '采纳版本应包含新档案')
        require(first_record['id'] in adopted['rehearsals'], '采纳版本应保留旧档案')
        live = verify_live(release_root, adopted['release'], f'http://127.0.0.1:{readonly.port}')
        require(live['serving'], '采纳后辅助实例应提供两个档案')
        listed = reader.request('rehearsals')['ids']
        require(sorted(listed) == sorted([first_record['id'], second_record['id']]),
                '采纳后证据集合不符')

        # 只读班组导出合规证据并离线复算。
        exported = reader.download('evidence')
        require(exported['verified'] and exported['count'] == 2, '汇总导出应验证两份档案')
        for entry in exported['entries']:
            report = verify_export(entry['bundle'])
            require(report['verified'] and report['matches'], '单份导出应可离线复算')
        require(verify_export(exported)['verified'], '汇总导出应整体可复算')
        evidence_file = root / 'compliance.json'
        evidence_file.write_bytes(json.dumps(exported, ensure_ascii=False).encode())
        require(verify_export(json.loads(evidence_file.read_bytes()))['verified'],
                '下载后的合规证据应仍可复算')

        # 包不完整：篡改新包中的原快照，activate 必须在指针移动前失败。
        previous_release = release_root / 'releases' / adopted['release']
        broken_package = release_root / 'packages' / 'broken'
        shutil.copytree(previous_release, broken_package)
        snapshot_id = second['id']
        target = broken_package / 'snapshots' / f'{snapshot_id}.json'
        target.write_bytes(target.read_bytes()[:-2] + b'} ')
        current_before = (release_root / 'current').resolve().name
        try:
            from .release import activate
            activate(release_root, broken_package, adopted['release'])
        except (IntegrityError, InputError, MissingError):
            pass
        else:
            raise RuntimeError('不完整的发布包不应被激活')
        current_after = (release_root / 'current').resolve().name
        require(current_after == current_before == adopted['release'],
                '失败的发布不得改变 current')
        still = reader.request('rehearsals')['ids']
        require(sorted(still) == sorted([first_record['id'], second_record['id']]),
                '旧证据在发布失败后应继续可查')
        still_bundle = reader.download(f'rehearsals/{first_record["id"]}/bundle')
        require(still_bundle['snapshot']['id'] == first['id'], '旧档案仍应带原快照')

        # 缺少原快照的包：拒绝并保持旧版本。
        missing = release_root / 'packages' / 'missing-snapshot'
        shutil.copytree(previous_release, missing)
        (missing / 'snapshots' / f'{snapshot_id}.json').unlink()
        try:
            from .release import activate
            activate(release_root, missing, adopted['release'])
        except (IntegrityError, InputError, MissingError):
            pass
        else:
            raise RuntimeError('缺少原快照的发布包不应被激活')
        require((release_root / 'current').resolve().name == adopted['release'],
                '缺少原快照的发布失败不得改变 current')

        # 只有结果、没有原快照的目录：清单与文件集合自洽，但引用闭合失败。
        results_only = _results_only(previous_release, release_root / 'packages')
        try:
            from .release import activate
            activate(release_root, results_only['path'], results_only['id'])
        except IntegrityError as exc:
            require('原快照' in str(exc), f'拒绝理由应指明原快照缺失：{exc}')
        else:
            raise RuntimeError('只有结果的发布包不应被激活')
        require((release_root / 'current').resolve().name == adopted['release'],
                '只有结果的包被拒后 current 不得改变')

        # 只有结果、没有原快照的采纳包：同样拒绝，且不影响当前版本。
        no_snapshot = root / 'result-only-bundle.json'
        result_only_bundle = writer.download(f'rehearsals/{second_record["id"]}/bundle')
        result_only_bundle.pop('snapshot')
        no_snapshot.write_bytes(json.dumps(result_only_bundle).encode())
        try:
            adopt(release_root, no_snapshot, activate=False)
        except (InputError, IntegrityError) as exc:
            require('snapshot' in str(exc) or '原快照' in str(exc), '拒绝理由应指明缺少原快照')
        else:
            raise RuntimeError('没有原快照的采纳包不应被接受')

        # 只读班组页面：可查阅，但没有导入、比对或预演入口。
        page = reader.request('/', api=False).decode('utf-8')
        require('旧预演查阅' in page and '只读' in page, '只读页面缺少交接标识')
        require('/app.js' not in page and '导入快照' not in page, '只读页面不应提供写入入口')
        reader.request('/readonly.js', api=False)
        reader.request('/app.js', api=False, status=404)

        # 发布中的文件被改动：只读实例拒绝提供未经校验的字节。
        served = release_root / 'releases' / adopted['release']
        tampered = served / 'rehearsals' / f'{second_record["id"]}.json'
        original = tampered.read_bytes()
        tampered.write_bytes(original[:-2] + b'} ')
        try:
            reader.request('release', status=409)
        finally:
            tampered.write_bytes(original)
        require(reader.request('release')['release'] == adopted['release'],
                '恢复文件后应继续提供原版本')

        # 退回前一有效版本。
        from .release import rollback
        back = rollback(release_root)
        require(back['release'] == first_publish['release'], '回退应回到批次 1')
        require((release_root / 'current').resolve().name == first_publish['release'],
                '回退后 current 应指向批次 1')
        live = verify_live(release_root, first_publish['release'], f'http://127.0.0.1:{readonly.port}')
        require(live['serving'], '回退后辅助实例应提供批次 1')
        listed = reader.request('rehearsals')['ids']
        require(listed == [first_record['id']], '回退后不应再列出批次 2 的档案')
        reader.request(f'rehearsals/{second_record["id"]}/bundle', status=404)

        activation_log = json.loads((release_root / 'activations.json').read_bytes())['entries']
        actions = [entry['action'] for entry in activation_log]
        require(actions.count('publish') >= 2 and 'rollback' in actions, '激活记录应含发布与回退')

        return {
            'first': first_record['id'],
            'second': second_record['id'],
            'publish_1': first_publish['release'],
            'adopt': adopted['release'],
            'rollback': back['release'],
            'evidence_verified': exported['verified'],
            'evidence_count': exported['count'],
            'evidence_recomputed_offline': True,
            'results_only_rejected': True,
            'missing_snapshot_rejected': True,
            'broken_package_rejected': True,
            'tampered_serving_rejected': True,
            'primary_still_accepting': True,
            'readonly_web': page.strip().startswith('<!doctype html>'),
            'activation_log': actions,
        }
    finally:
        if readonly is not None:
            readonly.close()
        primary.close()


def main():
    with TemporaryDirectory(prefix='perchcape-release-') as directory:
        result = run(directory)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
