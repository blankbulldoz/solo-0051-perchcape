import argparse
import json
from pathlib import Path

from .api import API
from .archive import Archive
from .evidence_audit import AuditFailure, audit_file
from .http import server
from .store import Store


def main():
    parser = argparse.ArgumentParser(description='栖岬 · Kubernetes 节点撤离预演')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8768)
    parser.add_argument('--state-dir', type=Path, default=Path('.perchcape-state'))
    parser.add_argument('--audit-bundle', type=Path, metavar='BUNDLE',
                        help='离线复算已下载的证据包 JSON，不启动 HTTP 服务')
    parser.add_argument('--identity', required=False,
                        help='证据包预期的完整 64 位摘要标识（与 --audit-bundle 配合使用，必填）')
    parser.add_argument('--quick', choices=['all', 'snapshot', 'compare', 'limits', 'volume', 'placement', 'budget',
                                          'wave-run', 'plan', 'risk', 'archive', 'web', 'evidence'],
                        help='以生产接口运行示例快照')
    args = parser.parse_args()
    if args.audit_bundle:
        if not args.identity:
            parser.error('--audit-bundle 需要 --identity 提供完整 64 位摘要，下载文件名只含 12 位短标识')
        try:
            report = audit_file(args.audit_bundle, args.identity)
        except AuditFailure as exc:
            print(json.dumps({'audit': 'failed', 'kind': exc.args[0],
                              'bundle': str(args.audit_bundle)}, ensure_ascii=False))
            raise SystemExit(1)
        print(json.dumps({'audit': 'verified', **report}, ensure_ascii=False))
        return
    if args.quick:
        if args.quick == 'evidence':
            from .evidence_check import run_evidence_checks
            print(json.dumps(run_evidence_checks(), ensure_ascii=False))
            return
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
