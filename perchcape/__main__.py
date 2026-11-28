import argparse
import json
from pathlib import Path

from .api import API
from .archive import Archive
from .http import server
from .migration import migrate, verify_parity
from .sqlite_store import open_store


def build_parser():
    parser = argparse.ArgumentParser(description='栖岬 · Kubernetes 节点撤离预演')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8768)
    parser.add_argument('--state-dir', type=Path, default=Path('.perchcape-state'),
                        help='证据目录；SQLite 后端在其中创建 evidence.sqlite3')
    parser.add_argument('--backend', choices=['auto', 'file', 'sqlite'], default='auto',
                        help='证据后端（auto=有 evidence.sqlite3 用 SQLite，否则用文件目录）')
    parser.add_argument('--quick', choices=['all', 'snapshot', 'compare', 'limits', 'volume', 'placement',
                                            'budget', 'wave-run', 'plan', 'risk', 'archive', 'web',
                                            'migration'],
                        help='以生产接口运行示例快照')
    sub = parser.add_subparsers(dest='command')
    move = sub.add_parser('migrate', help='把文件档案目录迁入 SQLite（旧目录保持只读）')
    move.add_argument('--source', type=Path, required=True, help='旧文件档案目录')
    move.add_argument('--fail-after', type=int, default=None,
                      help='演练用：成功迁入 N 条后中断，验证可续跑')
    check = sub.add_parser('verify', help='对比旧目录与 SQLite 的身份集合和证据内容')
    check.add_argument('--source', type=Path, required=True)
    fixture = sub.add_parser('fixture', help='构造含共享快照、截断记录与悬挂档案的旧目录')
    fixture.add_argument('--output', type=Path, required=True)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.quick:
        from .quickstart import demonstrate
        result = demonstrate(args.quick)
        if result is not None:
            print(json.dumps({'workflow': args.quick, 'result': result}, ensure_ascii=False))
        return
    if args.command == 'migrate':
        report = migrate(args.source, args.state_dir, fail_after=args.fail_after)
        print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
        return
    if args.command == 'verify':
        store = open_store(args.state_dir, 'sqlite')
        print(json.dumps(verify_parity(args.source, store), ensure_ascii=False, indent=2))
        store.close()
        return
    if args.command == 'fixture':
        from .fixture import build_legacy_fixture
        print(json.dumps(build_legacy_fixture(args.output), ensure_ascii=False, indent=2))
        return
    store = open_store(args.state_dir, args.backend)
    with server(args.host, args.port, API(Archive(store))) as app:
        print(f'栖岬 · http://{args.host}:{app.server_port} · 证据后端 {store.backend}', flush=True)
        try:
            app.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
