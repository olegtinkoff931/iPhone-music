#!/usr/bin/env python3
"""
Сервер для «Музыки 4s». Нужен Python 3.6+, больше ничего ставить не надо.

    python3 serve.py                      # музыка берётся из папки ./music рядом со скриптом
    python3 serve.py "/Users/me/Music"    # или из любой другой папки
    python3 serve.py "D:\\Музыка" 8080    # и свой порт

Что делает:
  * отдаёт приложение (index.html) на iPhone по Wi-Fi;
  * отдаёт список и сами файлы из папки с музыкой (с поддержкой Range:
    без него Safari на iOS не умеет перематывать и часто не начинает играть).
"""
import json, mimetypes, os, socket, sys, unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
MUSIC = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.join(HERE, 'music')
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8000
AUDIO = ('.mp3', '.m4a', '.aac', '.wav', '.aif', '.aiff', '.caf', '.mp4')
STATIC = {'/': 'index.html', '/index.html': 'index.html', '/cache.appcache': 'cache.appcache',
          '/icon-114.png': 'icon-114.png', '/icon-180.png': 'icon-180.png', '/icon-192.png': 'icon-192.png',
          '/icon-512.png': 'icon-512.png', '/splash-640x960.png': 'splash-640x960.png',
          '/manifest.webmanifest': 'manifest.webmanifest'}
TYPES = {'.mp3': 'audio/mpeg', '.m4a': 'audio/mp4', '.mp4': 'audio/mp4', '.aac': 'audio/aac', '.wav': 'audio/wav',
         '.aif': 'audio/aiff', '.aiff': 'audio/aiff', '.caf': 'audio/x-caf', '.html': 'text/html; charset=utf-8',
         '.appcache': 'text/cache-manifest', '.png': 'image/png', '.webmanifest': 'application/manifest+json'}


def ctype(path):
    ext = os.path.splitext(path)[1].lower()
    return TYPES.get(ext) or mimetypes.guess_type(path)[0] or 'application/octet-stream'


def resolve(rel):
    """Путь внутри папки музыки; macOS хранит имена в NFD, а iPhone присылает NFC — пробуем оба."""
    for form in (None, 'NFC', 'NFD'):
        r = rel if form is None else unicodedata.normalize(form, rel)
        full = os.path.realpath(os.path.join(MUSIC, r))
        if (full == MUSIC or full.startswith(MUSIC + os.sep)) and os.path.isfile(full):
            return full
    return None


def listing():
    out = []
    for root, dirs, files in os.walk(MUSIC):
        dirs[:] = sorted(d for d in dirs if not d.startswith('.'))
        for f in sorted(files):
            if f.startswith('.') or not f.lower().endswith(AUDIO):
                continue
            full = os.path.join(root, f)
            try:
                st = os.stat(full)
            except OSError:
                continue
            rel = os.path.relpath(full, MUSIC).replace(os.sep, '/')
            out.append({'p': unicodedata.normalize('NFC', rel), 's': st.st_size, 'm': int(st.st_mtime)})
    return out


class H(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    server_version = 'Music4s'

    def log_message(self, fmt, *a):
        if '/api/' not in (a[0] if a else ''):
            sys.stderr.write('  %s %s\n' % (self.address_string(), fmt % a))

    def _send(self, code, body=b'', ctype_='text/plain; charset=utf-8', extra=None, head=False):
        self.send_response(code)
        self.send_header('Content-Type', ctype_)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-cache')
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def _file(self, full, head):
        size = os.path.getsize(full)
        start, end, code = 0, size - 1, 200
        rng = self.headers.get('Range')
        if rng and rng.startswith('bytes='):
            try:
                a, _, b = rng[6:].split(',')[0].strip().partition('-')
                if a == '':                       # bytes=-N: последние N байт
                    start = max(0, size - int(b))
                else:
                    start = int(a)
                    if b:
                        end = min(int(b), size - 1)
                if start > end or start >= size:
                    return self._send(416, b'', extra={'Content-Range': 'bytes */%d' % size}, head=head)
                code = 206
            except ValueError:
                start, end, code = 0, size - 1, 200
        n = end - start + 1
        self.send_response(code)
        self.send_header('Content-Type', ctype(full))
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Length', str(n))
        self.send_header('Cache-Control', 'no-cache' if full.endswith(('.html', '.appcache')) else 'max-age=3600')
        if code == 206:
            self.send_header('Content-Range', 'bytes %d-%d/%d' % (start, end, size))
        self.end_headers()
        if head:
            return
        with open(full, 'rb') as f:
            f.seek(start)
            left = n
            while left > 0:
                chunk = f.read(min(262144, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    def _route(self, head):
        try:
            path = unquote(urlsplit(self.path).path)
            if path == '/api/list':
                body = json.dumps({'files': listing(), 'dir': os.path.basename(MUSIC)}, ensure_ascii=False).encode('utf-8')
                return self._send(200, body, 'application/json; charset=utf-8', head=head)
            if path.startswith('/music/'):
                full = resolve(path[len('/music/'):])
                return self._file(full, head) if full else self._send(404, b'not found', head=head)
            name = STATIC.get(path)
            if name and os.path.isfile(os.path.join(HERE, name)):
                return self._file(os.path.join(HERE, name), head)
            self._send(404, b'not found', head=head)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass   # Safari часто обрывает загрузку при перемотке — это нормально

    def do_GET(self):
        self._route(False)

    def do_HEAD(self):
        self._route(True)


class S(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)):
            super().handle_error(request, client_address)


def lan_ips():
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(('10.255.255.255', 1))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        ips.update(i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET))
    except OSError:
        pass
    return sorted(i for i in ips if not i.startswith('127.'))


if __name__ == '__main__':
    os.makedirs(MUSIC, exist_ok=True)
    n = len(listing())
    print('\nМузыка:  %s  (%d файлов)' % (MUSIC, n))
    if n == 0:
        print('         папка пока пуста: положите туда mp3/m4a/aac/wav')
    print('\nОткройте на iPhone в Safari (телефон и компьютер — в одной Wi-Fi сети):')
    for ip in lan_ips() or ['<адрес компьютера>']:
        print('    http://%s:%d' % (ip, PORT))
    print('\nОстановить: Ctrl+C\n')
    try:
        S(('0.0.0.0', PORT), H).serve_forever()
    except KeyboardInterrupt:
        print('\nГотово.')
