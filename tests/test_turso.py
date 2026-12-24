"""Runs the backend integration tests through the Turso adapter against a local fake server.

The fake implements the parts of Turso's /v2/pipeline protocol that turso.py uses,
backed by real SQLite. It is not a substitute for a check against real Turso.
"""
import base64, json, os, pathlib, sqlite3, sys, tempfile, threading, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
import test_backend, turso  # noqa: E402


def serve(database):
    streams = {}

    class Fake(BaseHTTPRequestHandler):
        def log_message(self, *args): pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            baton = body.get('baton')
            db = streams.pop(baton) if baton else sqlite3.connect(
                database, timeout=15, isolation_level=None, check_same_thread=False)
            results, closed = [], False
            for request in body['requests']:
                if request['type'] == 'close':
                    closed = True
                    results.append({'type': 'ok', 'response': {'type': 'close'}})
                    continue
                stmt = request['stmt']
                try:
                    cursor = db.execute(stmt['sql'], [turso._decode(a) for a in stmt.get('args', [])])
                    rows = [[turso._encode(v) for v in row] for row in cursor.fetchall()]
                    for row in rows:
                        for cell in row:
                            # Turso returns unpadded base64.
                            if cell['type'] == 'blob': cell['base64'] = cell['base64'].rstrip('=')
                    result = {'cols': [{'name': c[0]} for c in cursor.description or []], 'rows': rows,
                              'last_insert_rowid': str(cursor.lastrowid) if cursor.lastrowid else None}
                    results.append({'type': 'ok', 'response': {'type': 'execute', 'result': result}})
                except sqlite3.Error as exc:
                    code = 'SQLITE_CONSTRAINT' if isinstance(exc, sqlite3.IntegrityError) else 'SQLITE_ERROR'
                    results.append({'type': 'error', 'error': {'code': code, 'message': str(exc)}})
            if closed: db.close()
            else:
                baton = uuid.uuid4().hex
                streams[baton] = db
            reply = json.dumps({'baton': None if closed else baton, 'base_url': None, 'results': results}).encode()
            self.send_response(200)
            self.send_header('Content-Length', str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

    httpd = ThreadingHTTPServer(('127.0.0.1', 0), Fake)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        httpd = serve(str(pathlib.Path(tmp) / 'fake-turso.sqlite3'))
        os.environ['TURSO_DATABASE_URL'] = 'http://127.0.0.1:%d' % httpd.server_port
        os.environ['TURSO_AUTH_TOKEN'] = 'test'
        try:
            test_backend.run()
        finally:
            httpd.shutdown()
