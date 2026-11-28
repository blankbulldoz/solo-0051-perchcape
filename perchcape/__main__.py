import argparse
from pathlib import Path

from .api import API
from .archive import Archive
from .http import server
from .importer import run_cli
from .store import Store


def main():
    parser = argparse.ArgumentParser(description='栖岬 · Kubernetes 节点撤离预演')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8768)
    parser.add_argument('--state-dir', type=Path, default=Path('.perchcape-state'))
    parser.add_argument('--import-manifest', nargs='+', metavar='PATH',
                        help='离线导入原生 Kubernetes JSON 文件或目录，输出 Schema 1 快照与转换发现')
    parser.add_argument('--notes', type=Path, help='采集团队补充说明（与 --import-manifest 配合）')
    parser.add_argument('--output', type=Path, help='导入报告输出文件，默认写到标准输出')
    parser.add_argument('--accept', nargs='+', metavar='FINDING_ID',
                        help='受理指定的转换发现，标记维护人员决定')
    parser.add_argument('--quick', choices=['all', 'snapshot', 'compare', 'limits', 'volume', 'placement', 'budget',
                                          'wave-run', 'plan', 'risk', 'archive', 'web', 'import'],
                        help='以生产接口运行示例快照')
    args = parser.parse_args()
    if args.import_manifest:
        raise SystemExit(run_cli(args))
    if args.quick:
        from .quickstart import demonstrate
        demonstrate(args.quick)
        return
    with server(args.host, args.port, API(Archive(Store(args.state_dir)))) as app:
        print(f'栖岬 · http://{args.host}:{app.server_port}', flush=True)
        try:
            app.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
