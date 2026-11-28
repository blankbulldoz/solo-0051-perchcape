import argparse
import sys
from pathlib import Path

from .api import API
from .archive import Archive
from .errors import IntegrityError, MissingError
from .store import Store


def serve_writable(args):
    from .http import server
    with server(args.host, args.port, API(Archive(Store(args.state_dir)))) as app:
        print(f'栖岬 · http://{args.host}:{app.server_port}', flush=True)
        try:
            app.serve_forever()
        except KeyboardInterrupt:
            pass


def serve_readonly(args):
    from .http import READONLY_STATIC, server
    from .readonly_api import ReadOnlyAPI
    try:
        api = ReadOnlyAPI(args.readonly_release)
    except (MissingError, IntegrityError) as exc:
        print(f'辅助实例拒绝启动：{exc}', file=sys.stderr, flush=True)
        raise SystemExit(2) from exc
    with server(args.host, args.port, api, READONLY_STATIC) as app:
        print(f'栖岬 · 只读交接实例 · {api.status()["release"][:12]} · '
              f'http://{args.host}:{app.server_port}', flush=True)
        try:
            app.serve_forever()
        except KeyboardInterrupt:
            pass


def main():
    parser = argparse.ArgumentParser(description='栖岬 · Kubernetes 节点撤离预演')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8768)
    parser.add_argument('--state-dir', type=Path, default=Path('.perchcape-state'),
                        help='主实例的证据目录')
    parser.add_argument('--readonly-release', type=Path, metavar='ROOT',
                        help='以辅助实例运行，只读地提供 ROOT/current 指向的发布')
    parser.add_argument('--quick', choices=['all', 'snapshot', 'compare', 'limits', 'volume', 'placement', 'budget',
                                          'wave-run', 'plan', 'risk', 'archive', 'web', 'release'],
                        help='以生产接口运行示例快照')
    args = parser.parse_args()
    if args.quick:
        from .quickstart import demonstrate
        demonstrate(args.quick)
        return
    if args.readonly_release is not None:
        serve_readonly(args)
    else:
        serve_writable(args)


if __name__ == '__main__':
    main()
