import argparse
from pathlib import Path

from .api import API
from .archive import Archive
from .emergency import EmergencyArchive
from .http import server
from .store import Store


def build_api(state_dir):
    store = Store(state_dir)
    return API(Archive(store), EmergencyArchive(store))


def main():
    parser = argparse.ArgumentParser(description='栖岬 · Kubernetes 节点撤离预演')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8768)
    parser.add_argument('--state-dir', type=Path, default=Path('.perchcape-state'))
    parser.add_argument('--quick', choices=['all', 'snapshot', 'compare', 'limits', 'volume', 'placement', 'budget',
                                          'wave-run', 'plan', 'risk', 'archive', 'web',
                                          'failover-far', 'failover-reflow'],
                        help='以生产接口运行示例快照')
    args = parser.parse_args()
    if args.quick:
        from .quickstart import demonstrate
        demonstrate(args.quick)
        return
    with server(args.host, args.port, build_api(args.state_dir)) as app:
        print(f'栖岬 · http://{args.host}:{app.server_port}', flush=True)
        try:
            app.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
