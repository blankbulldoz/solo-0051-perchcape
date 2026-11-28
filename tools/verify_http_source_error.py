import json
import sys
import tempfile
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, '/workspace')

from perchcape.api import API, PREFIX
from perchcape.archive import Archive
from perchcape.http import server
from perchcape.ingest.adapters import install
from perchcape.store import Store

install()

with tempfile.TemporaryDirectory() as directory:
    app = server('127.0.0.1', 0, API(Archive(Store(directory))))
    Thread(target=app.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{app.server_port}{PREFIX}'
    rejected = json.load(open('/workspace/examples/sources/team_b_rejected.json', encoding='utf-8'))
    try:
        urlopen(Request(base + 'snapshots', data=json.dumps(rejected).encode(),
                        headers={'Content-Type': 'application/json'}), timeout=5)
    except HTTPError as exc:
        body = json.load(exc)
        assert exc.code == 400
        assert body['source'] == 'team-b-collector'
        assert body['field'] == 'cluster.format_version'
        print('source-attributed HTTP 400:', body)
    unknown = dict(rejected, source='team-c')
    try:
        urlopen(Request(base + 'snapshots', data=json.dumps(unknown).encode(),
                        headers={'Content-Type': 'application/json'}), timeout=5)
    except HTTPError as exc:
        body = json.load(exc)
        assert exc.code == 400 and body['source'] == 'team-c'
        print('unknown-source HTTP 400:     ', body)
    app.shutdown()
