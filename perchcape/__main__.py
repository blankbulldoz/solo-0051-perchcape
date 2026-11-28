"""Perchcape CLI: serve rehearsal evidence, run self checks, administer state.

Container deployments call ``serve``; the handover runbook uses ``verify``,
``replays``, ``inventory``, ``resume``, ``clean``, ``export`` and ``restore``.
Global options may be given before or after the command name.
"""

import argparse
import json
import sys
from pathlib import Path

from . import PLAYBOOK, RULESET, quickstart
from .api import API
from .archive import Archive
from .canonical import encode
from .errors import InputError, IntegrityError, MissingError, StateUnavailable
from .http import server
from .maintenance import Maintenance
from .store import Store


COMMANDS = ('serve', 'verify', 'replays', 'inventory', 'resume', 'clean',
            'export', 'restore', 'seed', 'playbook')
QUICK = ('all', 'snapshot', 'compare', 'limits', 'volume', 'placement',
         'budget', 'wave-run', 'plan', 'risk', 'archive', 'web')
VALUE_OPTIONS = {'--state-dir': 'state_dir', '--host': 'host', '--port': 'port',
                 '--quick': 'quick', '--output': 'output'}
TEXT = {'serve': '启动 HTTP 服务', 'verify': '核对全部证据摘要与原快照',
        'replays': '对每个预演复算并与历史比较',
        'inventory': '列出已存快照、预演、碎片与日志',
        'resume': '列出未完成的操作与恢复建议',
        'clean': '把中断留下的临时片段移出正式目录',
        'export': '打包预演档案及原快照', 'restore': '从备份恢复证据',
        'seed': '用内置示例生成交接用的固定预演', 'playbook': '打印交接验证步骤'}


def parser():
    result = argparse.ArgumentParser(prog='perchcape', description='栖岬 · Kubernetes 节点撤离预演')
    result.add_argument('command', nargs='?', choices=COMMANDS, default='serve',
                        help='；'.join(f'{name}：{TEXT[name]}' for name in COMMANDS))
    result.add_argument('arguments', nargs='*', help='export 的预演标识或 restore 的备份文件')
    result.add_argument('--state-dir', type=Path, default=Path('.perchcape-state'),
                        help='证据目录；容器部署用 --state-dir /state')
    result.add_argument('--host', default='127.0.0.1', help='监听地址，默认仅本机')
    result.add_argument('--port', type=int, default=8768)
    result.add_argument('--quick', choices=QUICK, help='以生产接口运行内置示例后退出')
    result.add_argument('--output', type=Path, help='export 的输出文件；缺省打印到标准输出')
    return result


def normalize(argv):
    """Let --state-dir appear before or after the command name."""
    options, positionals = [], []
    index = 0
    while index < len(argv):
        token = argv[index]
        name, equal, inline = token.partition('=')
        if name in VALUE_OPTIONS:
            if equal:
                options.extend([name, inline])
                index += 1
                continue
            if index + 1 >= len(argv):
                raise SystemExit(f'{name} 需要一个值')
            options.extend([name, argv[index + 1]])
            index += 2
            continue
        positionals.append(token)
        index += 1
    return options + positionals


def build(path, writable):
    store = Store(path)
    if writable:
        store.ensure()
    elif not store.directory.is_dir():
        raise StateUnavailable(f'状态目录 {store.directory} 不存在；请先启动服务或创建该目录')
    return store, Archive(store), Maintenance(store)


def dump(value):
    print(json.dumps(value, ensure_ascii=False, sort_keys=True), flush=True)


def main(argv=None):
    try:
        return dispatch(argv)
    except InputError as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False), file=sys.stderr, flush=True)
        return 2
    except (StateUnavailable, IntegrityError, MissingError) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False), file=sys.stderr, flush=True)
        return 1


def dispatch(argv=None):
    args = parser().parse_args(normalize(sys.argv[1:] if argv is None else argv))
    state = Path(args.state_dir).expanduser()
    if args.quick:
        if args.command != 'serve':
            parser().error('--quick 不能与子命令组合')
        from .quickstart import demonstrate
        demonstrate(args.quick)
        return 0
    if args.command == 'serve':
        return serve(args, state)
    if args.command == 'seed':
        dump(quickstart.seed(build(state, writable=True)[1]))
        return 0
    if args.command == 'verify':
        dump(build(state, writable=False)[2].verify())
        return 0
    if args.command == 'replays':
        _, archive, maintenance = build(state, writable=False)
        dump(maintenance.replays(archive))
        return 0
    if args.command == 'inventory':
        dump(build(state, writable=False)[2].inventory())
        return 0
    if args.command == 'resume':
        store, archive, maintenance = build(state, writable=False)
        dump(maintenance.resume(archive))
        return 0
    if args.command == 'clean':
        dump(build(state, writable=True)[2].clean())
        return 0
    if args.command == 'export':
        if not args.arguments:
            raise InputError('export 需要至少一个预演标识')
        payload = build(state, writable=False)[2].export(list(args.arguments))
        if args.output:
            args.output.write_bytes(encode(payload) + b'\n')
            dump(dict(output=str(args.output), exported=payload['exported']))
        else:
            sys.stdout.buffer.write(encode(payload) + b'\n')
            sys.stdout.flush()
        return 0
    if args.command == 'restore':
        if len(args.arguments) != 1:
            raise InputError('restore 需要一个备份文件')
        backup = Path(args.arguments[0]).expanduser()
        try:
            payload = json.loads(backup.read_bytes())
        except FileNotFoundError as exc:
            raise InputError(f'备份文件 {backup} 不存在') from exc
        except ValueError as exc:
            raise InputError(f'备份文件 {backup} 不是合法 JSON') from exc
        dump(build(state, writable=True)[2].restore(payload, source=str(backup)))
        return 0
    if args.command == 'playbook':
        dump(PLAYBOOK)
        return 0
    parser().error(f'未知命令 {args.command}')


def serve(args, state):
    store, archive, _ = build(state, writable=True)
    with server(args.host, args.port, API(archive)) as app:
        print(json.dumps({'perchcape': RULESET, 'url': f'http://{args.host}:{app.server_port}',
                          'state': str(store.directory),
                          'snapshots': len(store.keys('snapshots')),
                          'rehearsals': len(store.keys('rehearsals'))},
                         ensure_ascii=False, sort_keys=True), flush=True)
        try:
            app.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == '__main__':
    sys.exit(main())
