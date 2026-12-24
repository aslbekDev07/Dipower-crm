"""Minimal sqlite3-like client for Turso "SQL over HTTP" (stdlib only).

Statements outside a transaction each use a one-shot stream. BEGIN keeps the stream
(baton) open until COMMIT or ROLLBACK; Turso limits a transaction to about 5 seconds,
so executemany sends all rows in a single request.
"""
import base64, json, os, sqlite3, urllib.error, urllib.request


def configured():
    return bool(os.environ.get('TURSO_DATABASE_URL'))


def _encode(v):
    if v is None: return {'type': 'null'}
    if isinstance(v, int): return {'type': 'integer', 'value': str(int(v))}
    if isinstance(v, float): return {'type': 'float', 'value': v}
    if isinstance(v, (bytes, bytearray, memoryview)):
        return {'type': 'blob', 'base64': base64.b64encode(bytes(v)).decode()}
    return {'type': 'text', 'value': str(v)}


def _decode(c):
    kind = c['type']
    if kind == 'null': return None
    if kind == 'integer': return int(c['value'])
    if kind == 'float': return float(c['value'])
    if kind == 'blob':
        raw = c['base64']
        return base64.b64decode(raw + '=' * (-len(raw) % 4))
    return c['value']


class Row(tuple):
    """Like sqlite3.Row: index by position or column name; dict(row) works."""
    def __new__(cls, values, columns):
        row = super().__new__(cls, values)
        row.columns = columns
        return row

    def keys(self):
        return list(self.columns)

    def __getitem__(self, key):
        if isinstance(key, str): key = self.columns.index(key)
        return super().__getitem__(key)


class Cursor:
    def __init__(self, result=None):
        result = result or {}
        columns = [c['name'] for c in result.get('cols', [])]
        self.rows = [Row([_decode(c) for c in r], columns) for r in result.get('rows', [])]
        rowid = result.get('last_insert_rowid')
        self.lastrowid = int(rowid) if rowid is not None else None
        self.position = 0

    def fetchone(self):
        if self.position >= len(self.rows): return None
        self.position += 1
        return self.rows[self.position - 1]

    def fetchall(self):
        rest = self.rows[self.position:]
        self.position = len(self.rows)
        return rest

    def __iter__(self):
        return iter(self.fetchall())


class Connection:
    def __init__(self):
        url = os.environ['TURSO_DATABASE_URL'].strip().rstrip('/')
        if url.startswith('libsql://'): url = 'https://' + url[len('libsql://'):]
        self.url = self.home = url
        self.token = os.environ.get('TURSO_AUTH_TOKEN', '').strip()
        self.baton = None
        self.in_transaction = False

    def _pipeline(self, statements, keep_open=False):
        requests = [{'type': 'execute', 'stmt': {'sql': sql, 'args': [_encode(a) for a in args]}}
                    for sql, args in statements]
        if not keep_open: requests.append({'type': 'close'})
        body = {'requests': requests}
        if self.baton: body['baton'] = self.baton
        headers = {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + self.token}
        request = urllib.request.Request(self.url + '/v2/pipeline', data=json.dumps(body).encode(),
                                         headers=headers, method='POST')
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                payload = json.loads(response.read())
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            self._reset()
            raise sqlite3.OperationalError('Turso request failed: %s' % exc) from None
        self.baton = payload.get('baton')
        if payload.get('base_url'): self.url = payload['base_url'].rstrip('/')
        results = []
        for item in payload.get('results', []):
            if item.get('type') == 'error':
                error = item.get('error', {})
                message = '%s %s' % (error.get('code', ''), error.get('message', ''))
                if 'CONSTRAINT' in message.upper(): raise sqlite3.IntegrityError(message)
                raise sqlite3.OperationalError(message)
            results.append(item['response'].get('result'))
        return results

    def _reset(self):
        self.baton = None
        self.url = self.home
        self.in_transaction = False

    def execute(self, sql, args=()):
        command = sql.split(None, 1)[0].upper()
        if command == 'PRAGMA': return Cursor()
        if command == 'BEGIN':
            self._pipeline([(sql, ())], keep_open=True)
            self.in_transaction = True
            return Cursor()
        if command in ('COMMIT', 'ROLLBACK'):
            getattr(self, command.lower())()
            return Cursor()
        return Cursor(self._pipeline([(sql, args)], keep_open=self.in_transaction)[0])

    def executemany(self, sql, rows):
        statements = [(sql, args) for args in rows]
        if statements: self._pipeline(statements, keep_open=self.in_transaction)

    def executescript(self, script):
        # The schema scripts in this project contain no semicolons inside literals.
        statements = [(part.strip(), ()) for part in script.split(';') if part.strip()]
        self._pipeline(statements, keep_open=self.in_transaction)

    def _end(self, command):
        if not self.in_transaction: return
        try:
            self._pipeline([(command, ())])
        finally:
            self._reset()

    def commit(self):
        self._end('COMMIT')

    def rollback(self):
        self._end('ROLLBACK')

    def close(self):
        try:
            self.rollback()
        except sqlite3.Error:
            pass  # The server drops an idle stream, and its transaction, by itself.


def backup(destination):
    """Copy every table and index from Turso into a new local SQLite file."""
    source = Connection()
    source.execute('BEGIN')
    target = sqlite3.connect(destination)
    try:
        objects = source.execute(
            "SELECT type,name,sql FROM sqlite_master WHERE sql IS NOT NULL "
            "AND name NOT LIKE 'sqlite_%' AND name NOT LIKE 'libsql_%' "
            "ORDER BY type='index'").fetchall()
        for item in objects:
            target.execute(item['sql'])
            if item['type'] != 'table': continue
            offset = 0
            while True:
                # Small pages keep responses bounded when a table holds documents.
                size = 5 if item['name'] == 'documents' else 500
                rows = source.execute('SELECT * FROM "%s" LIMIT %d OFFSET %d'
                                      % (item['name'], size, offset)).fetchall()
                if not rows: break
                marks = ','.join('?' * len(rows[0]))
                target.executemany('INSERT INTO "%s" VALUES(%s)' % (item['name'], marks), rows)
                offset += len(rows)
        target.commit()
    finally:
        target.close()
        source.close()
