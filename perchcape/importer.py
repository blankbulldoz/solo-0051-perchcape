"""HTTP and command-line entry points for offline native-manifest imports."""
import json
import sys
from pathlib import Path

from . import manifest
from .canonical import encode
from .errors import InputError
from .fields import array, obj, text


def import_payload(raw):
    """Handle POST /imports: documents are embedded JSON objects or lists."""
    data = obj(raw, '导入请求')
    documents = array(data.get('documents'), '原生清单')
    if not documents:
        raise InputError('导入请求至少需要一个原生清单文档')
    flattened = []
    for entry in documents:
        if isinstance(entry, list):
            flattened.extend(entry)
        else:
            flattened.append(entry)
    report = manifest.import_documents(flattened, data.get('notes'))
    if data.get('accept_findings') is not None:
        report = manifest.accept_findings(report, texts_strict(data['accept_findings']))
    return report


def import_decision(raw):
    """Handle POST /imports/decisions: record a maintainer's accept/reopen decision."""
    data = obj(raw, '受理决定')
    report = obj(data.get('report'), '导入报告')
    decision = text(data.get('decision'), '受理决定值')
    if decision not in ('accept', 'reopen'):
        raise InputError('decision 必须是 accept 或 reopen')
    finding_ids = texts_strict(data.get('finding_ids', []))
    if decision == 'accept':
        return manifest.accept_findings(report, finding_ids)
    reopened = dict(report)
    reopened['accepted_findings'] = sorted(
        set(report.get('accepted_findings', [])) - set(finding_ids))
    reopened['status'] = 'review' if report['finding_counts']['error'] else 'ok'
    return reopened


def texts_strict(value):
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise InputError('发现标识必须是字符串数组')
    return value


def run_cli(arguments):
    notes = None
    if arguments.notes:
        notes = json.loads(Path(arguments.notes).read_bytes())
    report = manifest.import_manifests(arguments.import_manifest, notes)
    if arguments.accept:
        report = manifest.accept_findings(report, arguments.accept)
    output = encode(report)
    if arguments.output:
        Path(arguments.output).write_bytes(output)
    else:
        print(output.decode('utf-8'))
    counts = report['finding_counts']
    print(f'导入状态: {report["status"]}；错误 {counts["error"]}、警告 {counts["warning"]}、'
          f'提示 {counts["info"]}', file=sys.stderr)
    return 3 if report['status'] == 'review' else 0
