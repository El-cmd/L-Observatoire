"""Security and persistence checks on a disposable, isolated Docker Compose project.

Only this project's test volume is removed. No access to the application's .env.
"""
from http.cookiejar import CookieJar
import base64
import json
import os
from pathlib import Path
import secrets
import socket
import struct
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
import io
import zlib

ROOT = Path(__file__).resolve().parents[2]
PROJECT = 'observatoire-test-' + secrets.token_hex(4)
TEMP = tempfile.TemporaryDirectory(prefix='observatoire-integration-')
with socket.socket() as sock:
    sock.bind(('127.0.0.1', 0))
    PORT = sock.getsockname()[1]
ORIGIN = 'http://localhost:' + str(PORT)
config = Path(TEMP.name) / '.env'
config.write_text(f'TEST_PORT={PORT}\nPOSTGRES_PASSWORD={secrets.token_hex(24)}\nPOSTGRES_ADMIN_PASSWORD={secrets.token_hex(24)}\n')
config.chmod(0o600)
BASE = ['docker', 'compose', '-p', PROJECT, '--env-file', str(config), '-f', str(ROOT/'compose.yaml'), '-f', str(ROOT/'tests/integration/compose.yaml')]
PASSWORD = 'Integration-test-password-2026!'


def compose(*args, **kwargs):
    return subprocess.run([*BASE, *args], cwd=ROOT, check=True, **kwargs)


def sql(query, database='observatoire', admin=False):
    command = ['exec', '-T', 'db', 'psql', '-v', 'ON_ERROR_STOP=1', '-U', 'observatoire_owner' if admin else 'observatoire_app', '-d', database, '-Atc', query]
    return compose(*command, capture_output=True, text=True).stdout.strip()


def wait_ready():
    deadline = time.monotonic() + 100
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(ORIGIN+'/api/health', timeout=3) as response:
                if response.status == 200: return
        except (OSError, urllib.error.URLError):
            time.sleep(0.5)
    raise RuntimeError('Test services did not become ready')


class Client:
    def __init__(self):
        self.cookies = CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cookies))
        self.csrf = ''

    def call(self, path, method='GET', body=None, csrf=True, origin=ORIGIN, stream=False):
        headers = {'Origin': origin}
        if body is not None: headers['Content-Type'] = 'application/json'
        if csrf and self.csrf: headers['X-CSRF-Token'] = self.csrf
        request = urllib.request.Request(ORIGIN+path, data=json.dumps(body).encode() if body is not None else None, method=method, headers=headers)
        try: response = self.opener.open(request, timeout=20)
        except urllib.error.HTTPError as error: response = error
        if stream: return response
        with response:
            raw = response.read()
            try: data = json.loads(raw) if raw else None
            except ValueError: data = raw.decode()
            return response.status, data, response.headers

    def login(self, username='alice', password=PASSWORD):
        code, result, headers = self.call('/api/auth/login', 'POST', {'username': username, 'password': password})
        if code != 200: raise AssertionError(f'Login failed: HTTP {code}: {result}')
        self.csrf = result['csrf_token']
        return result, headers

    def create(self, question='Bonjour'):
        code, chat, _ = self.call('/api/conversations', 'POST')
        assert code == 201, (code, chat)
        code, chat, _ = self.call('/api/conversations/'+chat['id'], 'PUT', {'version': chat['version'], 'messages': [{'role': 'user', 'content': question}]})
        assert code == 200, (code, chat)
        return chat


def png(width=40, height=30, extra=b''):
    rows = b''.join(b'\x00' + bytes((x * 5 + y) % 256 for x in range(width) for _ in range(3)) for y in range(height))
    chunk = lambda kind, data: struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b'') + extra)


def pdf(pages):
    """A minimal PDF: one page per list of text lines; an empty list makes a page without text."""
    objects = ['<< /Type /Catalog /Pages 2 0 R >>', '', '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
    kids = []
    for lines in pages:
        stream = 'BT /F1 12 Tf 72 740 Td 18 TL ' + ' '.join(f'({line}) Tj T*' for line in lines) + ' ET'
        objects.append(f'<< /Length {len(stream)} >>\nstream\n{stream}\nendstream')
        objects.append(f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents {len(objects)} 0 R >>')
        kids.append(len(objects))
    objects[1] = f'<< /Type /Pages /Kids [{" ".join(f"{kid} 0 R" for kid in kids)}] /Count {len(kids)} >>'
    out, offsets = b'%PDF-1.4\n', []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out)); out += f'{number} 0 obj\n{body}\nendobj\n'.encode('latin-1')
    table = len(out)
    out += f'xref\n0 {len(objects) + 1}\n0000000000 65535 f \n'.encode() + b''.join(f'{offset:010d} 00000 n \n'.encode() for offset in offsets)
    return out + f'trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{table}\n%%EOF\n'.encode()


def docx(paragraphs):
    """A minimal Word document with one paragraph per string."""
    w = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
    body = ''.join(f'<w:p><w:r><w:t>{text}</w:t></w:r></w:p>' for text in paragraphs)
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w') as archive:
        archive.writestr('[Content_Types].xml', '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        archive.writestr('_rels/.rels', '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        archive.writestr('word/document.xml', f'<?xml version="1.0"?><w:document xmlns:w="{w}"><w:body>{body}</w:body></w:document>')
    return output.getvalue()


def upload(client, data, name='capture.png'):
    request = urllib.request.Request(ORIGIN + '/api/attachments?name=' + urllib.parse.quote(name), data=data, method='POST',
                                     headers={'Origin': ORIGIN, 'Content-Type': 'application/octet-stream', 'X-CSRF-Token': client.csrf})
    try: response = client.opener.open(request, timeout=60)
    except urllib.error.HTTPError as error: response = error
    with response: return response.status, json.loads(response.read() or b'null')


class Integration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for name in ('alice', 'bob'):
            compose('exec', '-T', 'backend', '/app/observatoire', 'create-user', input=json.dumps({'username': name, 'password': PASSWORD}).encode(), stdout=subprocess.DEVNULL)
        cls.alice = Client(); cls.alice.login()
        cls.bob = Client(); cls.bob.login('bob')

    def test_01_anonymous_requests_are_rejected(self):
        client = Client()
        self.assertEqual(client.call('/api/conversations')[0], 401)
        self.assertEqual(client.call('/api/conversations', 'POST')[0], 401)
        self.assertEqual(client.call('/api/auth/register', 'POST', {})[0], 404)

    def test_02_cookies_hashes_and_database_privileges(self):
        client = Client(); _, headers = client.login()
        cookie = headers['Set-Cookie']
        self.assertIn('HttpOnly', cookie); self.assertIn('SameSite=Lax', cookie)
        self.assertNotIn('Secure', cookie)  # HTTP localhost; HTTPS enables Secure automatically.
        self.assertEqual(sql("SELECT rolsuper FROM pg_roles WHERE rolname=current_user"), 'f')
        self.assertTrue(sql("SELECT password_hash FROM users WHERE username='alice'").startswith('$argon2id$'))
        token = next(iter(client.cookies)).value
        self.assertEqual(sql("SELECT count(*) FROM sessions WHERE token_hash='"+token+"'"), '0')

    def test_03_origin_and_csrf_are_required(self):
        self.assertEqual(self.alice.call('/api/conversations', 'POST', csrf=False)[0], 403)
        self.assertEqual(self.alice.call('/api/conversations', 'POST', origin='https://evil.example')[0], 403)
        self.assertEqual(Client().call('/api/auth/login', 'POST', {'username': 'alice', 'password': PASSWORD}, origin='https://evil.example')[0], 403)

    def test_04_conversations_are_owned_and_versioned(self):
        chat = self.alice.create(); path = '/api/conversations/'+chat['id']
        for method, body in [('GET', None), ('DELETE', None), ('PUT', {'version': chat['version'], 'messages': []})]:
            self.assertEqual(self.bob.call(path, method, body)[0], 404)
        self.assertEqual(self.bob.call(path+'/generate', 'POST', {'version':chat['version']})[0], 404)
        self.assertEqual(self.alice.call(path, 'PUT', {'version': 0, 'messages': []})[0], 409)
        self.assertEqual(self.alice.call(path)[1]['messages'][0]['content'], 'Bonjour')

    def test_05_streaming_is_persisted_and_parameters_are_forwarded(self):
        chat = self.alice.create('question été'); path = '/api/conversations/'+chat['id']
        with self.alice.call(path+'/generate', 'POST', {'version':chat['version'], 'temperature':1.2, 'reasoning_effort':'xhigh'}, stream=True) as response:
            self.assertEqual(response.status, 200); raw = response.read().decode()
            self.assertIn('data: [DONE]', raw)
        saved = self.alice.call(path)[1]
        self.assertGreater(saved['version'], chat['version'])
        self.assertEqual(saved['title'], 'Sujet question été')
        reply = json.loads(saved['messages'][-1]['content'])
        self.assertEqual(reply['temperature'], 1.2); self.assertEqual(reply['effort'], 'xhigh'); self.assertEqual(reply['question'], 'question été')
        other_browser = Client(); other_browser.login()
        self.assertEqual(other_browser.call(path)[1]['messages'], saved['messages'])

    def test_05l_answers_and_images_get_a_thumbs_up_or_down(self):
        chat = self.alice.create('une question à noter'); path = '/api/conversations/' + chat['id']
        with self.alice.call(path + '/generate', 'POST', {'version': chat['version']}, stream=True) as response:
            response.read()
        saved = self.alice.call(path)[1]
        self.assertEqual(self.alice.call(path + '/feedback')[1], {'votes': []})
        self.assertEqual(self.alice.call(path + '/feedback', 'PUT', {'index': 1, 'rating': 1})[0], 204)
        self.assertEqual(self.alice.call(path + '/feedback')[1]['votes'], [{'index': 1, 'rating': 1, 'reasons': [], 'comment': None}])
        # A thumbs down with reasons and a comment replaces the thumbs up.
        self.assertEqual(self.alice.call(path + '/feedback', 'PUT', {'index': 1, 'rating': -1, 'reasons': ['faux', 'trop_long'], 'comment': ' La date est fausse. '})[0], 204)
        self.assertEqual(self.alice.call(path + '/feedback')[1]['votes'], [{'index': 1, 'rating': -1, 'reasons': ['faux', 'trop_long'], 'comment': 'La date est fausse.'}])
        # Not on a question, not an unknown reason, not someone else's conversation.
        for body in ({'index': 0, 'rating': 1}, {'index': 9, 'rating': 1}, {'index': 1, 'rating': -1, 'reasons': ['inconnue']}, {'index': 1, 'rating': 3}):
            self.assertEqual(self.alice.call(path + '/feedback', 'PUT', body)[0], 400, body)
        self.assertEqual(self.bob.call(path + '/feedback', 'PUT', {'index': 1, 'rating': 1})[0], 404)
        self.assertEqual(self.bob.call(path + '/feedback')[0], 404)
        # An answer replaced (as by "Relancer") no longer shows the vote given to the old one.
        messages = saved['messages'][:1] + [{**saved['messages'][1], 'content': 'Une autre réponse.'}]
        self.assertEqual(self.alice.call(path, 'PUT', {'version': saved['version'], 'messages': messages})[0], 200)
        self.assertEqual(self.alice.call(path + '/feedback')[1], {'votes': []})
        self.assertEqual(self.alice.call(path + '/feedback', 'PUT', {'index': 1, 'rating': 1})[0], 204)
        self.assertEqual(self.alice.call(path + '/feedback', 'PUT', {'index': 1, 'rating': 0})[0], 204)
        self.assertEqual(self.alice.call(path + '/feedback')[1], {'votes': []})
        # A created image: the vote comes back with the library; a file sent by the user cannot be voted on.
        code, made, _ = self.alice.call('/api/creation', 'POST', {'prompt': 'une image à noter', 'style': 'aucun', 'size': '1568x672'})
        self.assertEqual(code, 201, made)
        self.assertIsNone(made['feedback'])
        self.assertEqual(self.alice.call('/api/attachments/' + made['id'] + '/feedback', 'PUT', {'rating': -1, 'reasons': ['style'], 'comment': 'Trop sombre'})[0], 204)
        found = next(item for item in self.alice.call('/api/attachments')[1]['items'] if item['id'] == made['id'])
        self.assertEqual(found['feedback'], {'rating': -1, 'reasons': ['style'], 'comment': 'Trop sombre'})
        _, sent = upload(self.alice, png(43, 30), 'envoyée.png')
        self.assertEqual(self.alice.call('/api/attachments/' + sent['id'] + '/feedback', 'PUT', {'rating': 1})[0], 400)
        self.assertEqual(self.bob.call('/api/attachments/' + made['id'] + '/feedback', 'PUT', {'rating': 1})[0], 400)
        self.assertEqual(self.alice.call('/api/attachments/' + made['id'] + '/feedback', 'PUT', {'rating': -1, 'reasons': ['faux']})[0], 400)

    def test_05b_context_starts_from_qwen_prompt_count(self):
        chat = self.alice.create('combien de tokens ?'); path = '/api/conversations/'+chat['id']
        with self.alice.call(path+'/generate', 'POST', {'version':chat['version']}, stream=True) as response:
            self.assertIn('data: [DONE]', response.read().decode())
        usage = self.alice.call(path+'/context')[1]
        self.assertEqual(usage['measured_tokens'], 1007)
        self.assertGreater(usage['used_tokens'], 1007)
        self.assertIn('Qwen', usage['source'])
        self.assertLess(usage['safety_tokens'], 15_720)
        saved = self.alice.call(path)[1]
        edited = [{'role': 'user', 'content': 'autre question'}] + saved['messages'][1:]
        self.assertEqual(self.alice.call(path, 'PUT', {'version': saved['version'], 'messages': edited})[0], 200)
        self.assertEqual(self.alice.call(path+'/context')[1]['measured_tokens'], 0)

    def test_05c_answers_get_the_room_left_and_can_be_resumed(self):
        chat = self.alice.create('longue réponse'); path = '/api/conversations/'+chat['id']
        self.assertEqual(self.alice.call(path+'/generate', 'POST', {'version':chat['version'], 'continue':True})[0], 400)
        with self.alice.call(path+'/generate', 'POST', {'version':chat['version']}, stream=True) as response:
            self.assertIn('data: [DONE]', response.read().decode())
        saved = self.alice.call(path)[1]; first = saved['messages'][-1]['content']
        self.assertEqual(json.loads(first)['max_tokens'], 32768)
        self.assertTrue(saved['messages'][-1]['truncated'])
        self.assertEqual(self.alice.call(path+'/context')[1]['max_output_tokens'], 32768)
        with self.alice.call(path+'/generate', 'POST', {'version':saved['version'], 'continue':True}, stream=True) as response:
            self.assertIn('data: [DONE]', response.read().decode())
        resumed = self.alice.call(path)[1]
        self.assertEqual(len(resumed['messages']), len(saved['messages']))
        self.assertEqual(resumed['messages'][-1]['content'], first + ' (suite)')
        self.assertNotIn('truncated', resumed['messages'][-1])

    def test_05d_six_conversations_can_stream_at_once(self):
        chats = [self.alice.create('slow') for _ in range(7)]
        streams = [self.alice.call('/api/conversations/'+chat['id']+'/generate', 'POST', {'version':chat['version']}, stream=True) for chat in chats[:6]]
        try:
            self.assertEqual([stream.status for stream in streams], [200]*6)
            code, body, _ = self.alice.call('/api/conversations/'+chats[6]['id']+'/generate', 'POST', {'version':chats[6]['version']})
            self.assertEqual(code, 429); self.assertIn('six', body['error'])
        finally:
            for stream in streams:
                with stream: stream.read()

    def test_05e_renamed_titles_are_kept(self):
        chat = self.alice.create('à renommer'); path = '/api/conversations/'+chat['id']
        self.assertEqual(self.alice.call(path+'/title', 'PUT', {'title': '  \n '})[0], 400)
        self.assertEqual(self.bob.call(path+'/title', 'PUT', {'title': 'Intrus'})[0], 404)
        code, renamed, _ = self.alice.call(path+'/title', 'PUT', {'title': ' Mon titre '})
        self.assertEqual((code, renamed['title']), (200, 'Mon titre'))
        with self.alice.call(path+'/generate', 'POST', {'version':chat['version']}, stream=True) as response:
            self.assertIn('data: [DONE]', response.read().decode())
        saved = self.alice.call(path)[1]; self.assertEqual(saved['title'], 'Mon titre')
        edited = saved['messages'] + [{'role': 'user', 'content': 'suite'}]
        self.assertEqual(self.alice.call(path, 'PUT', {'version': saved['version'], 'messages': edited})[1]['title'], 'Mon titre')
        listed = {item['id']: item['title'] for item in self.alice.call('/api/conversations')[1]}
        self.assertEqual(listed[chat['id']], 'Mon titre')

    def test_05f_images_live_in_the_library_and_reach_qwen(self):
        code, image = upload(self.alice, png(extra=b'<script>alert(1)</script>'))
        self.assertEqual(code, 201, image); self.assertEqual((image['width'], image['height'], image['name']), (40, 30, 'capture.png'))
        self.assertEqual(upload(self.alice, png(extra=b'<script>alert(1)</script>'))[1]['id'], image['id'])
        self.assertEqual(upload(self.alice, b'%PDF-1.7 pas une image')[0], 400)
        raw = self.alice.opener.open(ORIGIN + '/api/attachments/' + image['id'], timeout=20)
        body = raw.read(); etag = raw.headers['ETag']
        self.assertTrue(body.startswith(b'\x89PNG')); self.assertNotIn(b'<script>', body)
        self.assertEqual(raw.headers['Content-Type'], 'image/png'); self.assertIn('sandbox', raw.headers['Content-Security-Policy'])
        # The Download buttons ask ?download=1: the file comes as an attachment, not a 400.
        for flag in ('1', 'true'):
            saved = self.alice.opener.open(ORIGIN + '/api/attachments/' + image['id'] + '?download=' + flag, timeout=20)
            self.assertTrue(saved.headers['Content-Disposition'].startswith('attachment;'), flag); self.assertTrue(saved.read().startswith(b'\x89PNG'))
        self.assertTrue(self.alice.opener.open(ORIGIN + '/api/attachments/' + image['id'], timeout=20).headers['Content-Disposition'].startswith('inline;'))
        cached = urllib.request.Request(ORIGIN + '/api/attachments/' + image['id'], headers={'If-None-Match': etag})
        with self.assertRaises(urllib.error.HTTPError) as unchanged: self.alice.opener.open(cached, timeout=20)
        self.assertEqual(unchanged.exception.code, 304)
        self.assertTrue(self.alice.opener.open(ORIGIN + '/api/attachments/' + image['id'] + '/thumbnail', timeout=20).read().startswith(b'\xff\xd8'))
        self.assertEqual(self.bob.call('/api/attachments/' + image['id'])[0], 404)
        self.assertEqual(self.bob.call('/api/attachments')[1]['items'], [])
        listed = self.alice.call('/api/attachments')[1]
        self.assertIn(image['id'], [item['id'] for item in listed['items']]); self.assertGreater(listed['used_bytes'], 0)
        # A message showing the image: Qwen receives the clean image, the conversation is listed.
        chat = self.alice.call('/api/conversations', 'POST')[1]; path = '/api/conversations/' + chat['id']
        ref = {key: image[key] for key in ('id', 'name', 'width', 'height')}
        _, bob_image = upload(self.bob, png(8, 8))
        foreign = {'id': bob_image['id'], 'name': 'x.png', 'width': 8, 'height': 8}
        self.assertEqual(self.alice.call(path, 'PUT', {'version': chat['version'], 'messages': [{'role': 'user', 'content': '', 'attachments': [foreign]}]})[0], 400)
        code, chat, _ = self.alice.call(path, 'PUT', {'version': chat['version'], 'messages': [{'role': 'user', 'content': 'Que vois-tu ?', 'attachments': [ref]}]})
        self.assertEqual(code, 200, chat)
        usage = self.alice.call(path + '/context')[1]; self.assertGreaterEqual(usage['used_tokens'], 66)
        with self.alice.call(path + '/generate', 'POST', {'version': chat['version']}, stream=True) as response:
            self.assertIn('data: [DONE]', response.read().decode())
        saved = self.alice.call(path)[1]; reply = json.loads(saved['messages'][-1]['content'])
        self.assertEqual(len(reply['images']), 1); self.assertTrue(reply['images'][0].startswith('data:image/png;base64,iVBORw0KGgo'))
        self.assertEqual(saved['messages'][0]['attachments'], [ref])
        self.assertEqual(self.alice.call('/api/attachments/' + image['id'] + '/conversations')[1][0]['id'], chat['id'])
        # Asking again about the same image does not send it twice.
        again = self.alice.call(path, 'PUT', {'version': saved['version'], 'messages': saved['messages'] + [{'role': 'user', 'content': 'Et la couleur ?', 'attachments': [ref]}]})[1]
        with self.alice.call(path + '/generate', 'POST', {'version': again['version']}, stream=True) as response: response.read()
        repeated = json.loads(self.alice.call(path)[1]['messages'][-1]['content'])
        self.assertEqual(repeated['images'], []); self.assertIn('montrée plus haut', repeated['question'])
        saved = self.alice.call(path)[1]
        # Deleting the image leaves a mention for Qwen; deleting a conversation keeps its images.
        self.assertEqual(self.alice.call('/api/attachments/' + image['id'], 'DELETE')[0], 204)
        regenerate = {'version': saved['version'], 'messages': saved['messages'][:1]}
        chat = self.alice.call(path, 'PUT', regenerate)[1]
        with self.alice.call(path + '/generate', 'POST', {'version': chat['version']}, stream=True) as response: response.read()
        reply = json.loads(self.alice.call(path)[1]['messages'][-1]['content'])
        self.assertEqual(reply['images'], []); self.assertIn('[image supprimée : capture.png]', reply['question'])
        _, kept = upload(self.alice, png(12, 12), 'gardée.png')
        other = self.alice.call('/api/conversations', 'POST')[1]
        self.alice.call('/api/conversations/' + other['id'], 'PUT', {'version': other['version'], 'messages': [{'role': 'user', 'content': '', 'attachments': [{key: kept[key] for key in ('id', 'name', 'width', 'height')}]}]})
        self.assertEqual(self.alice.call('/api/conversations/' + other['id'], 'DELETE')[0], 204)
        self.assertIn(kept['id'], [item['id'] for item in self.alice.call('/api/attachments')[1]['items']])

    def test_05h_documents_are_read_once_and_reach_qwen(self):
        # Text and Word files are ready at once; other formats are refused with a clear reason.
        code, notes = upload(self.alice, 'Liste de courses : pain, café, beurre.'.encode(), 'notes.txt')
        self.assertEqual(code, 201, notes)
        self.assertEqual((notes['kind'], notes['status'], notes['mime'], notes['pages']), ('document', 'ready', 'text/plain', 0))
        self.assertIn('café', self.alice.call('/api/attachments/' + notes['id'] + '/text')[1]['content'])
        code, word = upload(self.alice, docx(['Compte rendu de la réunion', 'Décision : on continue.']), 'cr.docx')
        self.assertEqual((code, word['status']), (201, 'ready'), word)
        self.assertIn('Décision : on continue.', self.alice.call('/api/attachments/' + word['id'] + '/text')[1]['content'])
        code, refused = upload(self.alice, b'PK\x03\x04 classeur', 'budget.xlsx')
        self.assertEqual(code, 400); self.assertIn('Excel', refused['error'])
        self.assertEqual(upload(self.alice, b'\x00\x01binaire', 'programme.exe')[0], 400)
        # A PDF is read page by page: text laid out from its own words, a page without text read on its image.
        data = pdf([['Rapport annuel', 'Premiere ligne du texte.', 'Seconde ligne du texte.'], []])
        code, document = upload(self.alice, data, 'rapport.pdf')
        self.assertEqual(code, 201, document); self.assertEqual((document['pages'], document['mime']), (2, 'application/pdf'))
        self.assertEqual(upload(self.alice, data, 'copie.pdf')[1]['id'], document['id'])
        for _ in range(120):
            document = self.alice.call('/api/attachments/' + document['id'] + '/status')[1]
            if document['status'] != 'reading': break
            time.sleep(0.5)
        self.assertEqual((document['status'], document['progress'], document['scanned'], document['doubts']), ('ready', 2, 1, 1), document)
        text = self.alice.call('/api/attachments/' + document['id'] + '/text')[1]['content']
        self.assertIn('--- Page 1 ---\n\n# Rapport annuel\n\nPremiere ligne du texte. Seconde ligne du texte.', text)
        self.assertIn('--- Page 2 ---\n\nCourrier lu sur l’image : rendez-vous le treize[?] mai.', text)
        self.assertEqual(self.bob.call('/api/attachments/' + document['id'] + '/text')[0], 404)
        self.assertEqual(self.bob.call('/api/attachments/' + document['id'] + '/status')[0], 404)
        download = self.alice.opener.open(ORIGIN + '/api/attachments/' + document['id'], timeout=20)
        self.assertTrue(download.read().startswith(b'%PDF')); self.assertTrue(download.headers['Content-Disposition'].startswith('attachment'))
        # Attached to a question: Qwen receives the text read, once per conversation.
        ref = {'id': document['id'], 'name': 'rapport.pdf', 'width': 0, 'height': 0, 'kind': 'document', 'pages': 2, 'tokens': document['tokens']}
        chat = self.alice.call('/api/conversations', 'POST')[1]; path = '/api/conversations/' + chat['id']
        forged = {**ref, 'tokens': 1}
        self.assertEqual(self.alice.call(path, 'PUT', {'version': chat['version'], 'messages': [{'role': 'user', 'content': 'Résume', 'attachments': [forged]}]})[0], 400)
        code, chat, _ = self.alice.call(path, 'PUT', {'version': chat['version'], 'messages': [{'role': 'user', 'content': 'Résume', 'attachments': [ref]}]})
        self.assertEqual(code, 200, chat)
        self.assertGreaterEqual(self.alice.call(path + '/context')[1]['used_tokens'], document['tokens'])
        with self.alice.call(path + '/generate', 'POST', {'version': chat['version']}, stream=True) as response: response.read()
        saved = self.alice.call(path)[1]; reply = json.loads(saved['messages'][-1]['content'])
        self.assertIn('[Document « rapport.pdf », 2 pages]', reply['question']); self.assertIn('# Rapport annuel', reply['question'])
        self.assertEqual(saved['messages'][0]['attachments'], [ref])
        again = self.alice.call(path, 'PUT', {'version': saved['version'], 'messages': saved['messages'] + [{'role': 'user', 'content': 'Et la page 2 ?', 'attachments': [ref]}]})[1]
        with self.alice.call(path + '/generate', 'POST', {'version': again['version']}, stream=True) as response: response.read()
        repeated = json.loads(self.alice.call(path)[1]['messages'][-1]['content'])
        self.assertIn('joint plus haut', repeated['question']); self.assertNotIn('Rapport annuel', repeated['question'])
        # Deleted, it becomes a mention.
        self.assertEqual(self.alice.call('/api/attachments/' + document['id'], 'DELETE')[0], 204)
        saved = self.alice.call(path)[1]
        chat = self.alice.call(path, 'PUT', {'version': saved['version'], 'messages': saved['messages'][:1]})[1]
        with self.alice.call(path + '/generate', 'POST', {'version': chat['version']}, stream=True) as response: response.read()
        self.assertIn('[document supprimé : rapport.pdf]', json.loads(self.alice.call(path)[1]['messages'][-1]['content'])['question'])

    def test_05g_images_are_transcribed_only_when_summarized(self):
        _, image = upload(self.alice, png(24, 24), 'tableau.png')
        ref = {key: image[key] for key in ('id', 'name', 'width', 'height')}
        chat = self.alice.call('/api/conversations', 'POST')[1]; path = '/api/conversations/' + chat['id']
        messages = [{'role': 'user', 'content': 'Lis ce tableau', 'attachments': [ref]}, {'role': 'assistant', 'content': 'Lu.'},
                    {'role': 'user', 'content': 'Et ensuite ?'}, {'role': 'assistant', 'content': 'Suite.'},
                    {'role': 'user', 'content': 'Dernière question'}, {'role': 'assistant', 'content': 'Fin.'}]
        chat = self.alice.call(path, 'PUT', {'version': chat['version'], 'messages': messages})[1]
        self.assertEqual(sql(f"SELECT coalesce(transcript, 'aucune') FROM attachments WHERE id='{image['id']}'"), 'aucune')
        code, compacted, _ = self.alice.call(path + '/compact', 'POST', {'version': chat['version']})
        self.assertEqual(code, 200, compacted); self.assertEqual(compacted['context_summary'], 'Résumé simulé.')
        self.assertEqual(sql(f"SELECT transcript FROM attachments WHERE id='{image['id']}'"), 'Résumé simulé.')
        self.assertEqual(compacted['messages'][0]['attachments'], [ref])

    def test_05i_images_are_created_into_the_library(self):
        code, config, _ = self.alice.call('/api/creation')
        self.assertEqual(code, 200, config)
        self.assertTrue(config['configured']); self.assertEqual(len(config['styles']), 15)
        self.assertEqual({f['name']: f['size'] for f in config['formats']}, {'2:3': '832x1248', '1:1': '1024x1024', '16:9': '1376x768'})
        self.assertEqual(([s['id'] for s in config['strengths']], config['default_strength']), (['fidele', 'equilibre', 'libre'], 'equilibre'))
        self.assertEqual(self.bob.call('/api/creation')[0], 200)
        anonymous = Client()
        self.assertEqual(anonymous.call('/api/creation')[0], 401)
        for style in config['styles']:
            with urllib.request.urlopen(ORIGIN + '/creation/styles/' + style['id'] + '.webp', timeout=20) as example:
                self.assertEqual(example.headers['Content-Type'], 'image/webp', style['id'])
        # The description rewritten by Qwen, cleaned of its reasoning and quotes.
        code, improved, _ = self.alice.call('/api/creation/improve', 'POST', {'prompt': 'une pomme', 'style': 'aquarelle'})
        self.assertEqual((code, improved), (200, {'prompt': 'A detailed red apple on a wooden table.'}))
        code, item, _ = self.alice.call('/api/creation', 'POST', {'prompt': 'une pomme rouge', 'style': 'aquarelle', 'size': '896x1152', 'improved': improved['prompt']})
        self.assertEqual(code, 201, item)
        self.assertEqual((item['kind'], item['width'], item['height']), ('image', 896, 1152))
        self.assertNotIn('source', item['generation'])
        self.assertTrue(item['name'].startswith('une pomme rouge.'))
        generation = item['generation']
        self.assertEqual((generation['prompt'], generation['style'], generation['size']), ('une pomme rouge', 'aquarelle', '896x1152'))
        self.assertEqual(generation['sent'], 'A detailed red apple on a wooden table.\n\nStyle: watercolor painting, soft washes, visible paper texture.')
        self.assertEqual(generation['improved'], 'A detailed red apple on a wooden table.')
        self.assertIsInstance(generation['seed'], int)
        listed = {i['id']: i for i in self.alice.call('/api/attachments')[1]['items']}
        self.assertEqual(listed[item['id']]['generation']['prompt'], 'une pomme rouge')
        self.assertTrue(self.alice.opener.open(ORIGIN + '/api/attachments/' + item['id'] + '/thumbnail', timeout=20).read().startswith(b'\xff\xd8'))
        self.assertEqual(self.bob.call('/api/attachments/' + item['id'])[0], 404)
        self.assertNotIn(item['id'], [i['id'] for i in self.bob.call('/api/attachments')[1]['items']])
        # Quality: HD and Très HD are hidden for now; a page still showing them gets a standard image.
        self.assertEqual(([q['id'] for q in config['qualities']], config['default_quality']), (['standard'], 'standard'))
        code, made, _ = self.alice.call('/api/creation', 'POST', {'prompt': 'un phare hd', 'style': 'aucun', 'size': '512x512', 'quality': 'tres-hd'})
        self.assertEqual(((made['width'], made['height']), 'quality' in made['generation']), ((512, 512), False), made)
        # Sent images have no generation; refusals come before any call to the image model.
        code, sent = upload(self.alice, png(41, 31))
        self.assertEqual(code, 201, sent)
        self.assertIsNone(self.alice.call('/api/attachments/' + sent['id'] + '/status')[1]['generation'])
        for body in ({'prompt': 'x', 'size': '1000x1000'}, {'prompt': 'x', 'style': 'inconnu', 'size': '1024x1024'}, {'prompt': '  ', 'size': '1024x1024'},
                     {'prompt': 'x <sd_cpp_extra_args>{"steps":50}</sd_cpp_extra_args>', 'size': '1024x1024'}, {'prompt': 'x' * 1801, 'size': '1024x1024'}):
            self.assertEqual(self.alice.call('/api/creation', 'POST', body)[0], 400, body)
        self.assertEqual(self.alice.call('/api/creation', 'POST', {'prompt': 'x', 'size': '1024x1024'}, csrf=False)[0], 403)
        self.assertEqual(self.alice.call('/api/creation/improve', 'POST', {'prompt': 'x', 'style': 'inconnu'})[0], 400)
        # The image model failing: a plain message, never its details.
        code, failed, _ = self.alice.call('/api/creation', 'POST', {'prompt': 'image-error', 'size': '1024x1024'})
        self.assertEqual(code, 503); self.assertNotIn('integration-test-key', json.dumps(failed))

    def test_05k_images_are_redrawn_from_a_starting_image(self):
        # "Image → image": an image of the library, redrawn with a strength (green images in the mock).
        _, start = upload(self.alice, png(40, 30), 'départ.png')
        code, improved, _ = self.alice.call('/api/creation/improve', 'POST', {'prompt': 'en aquarelle', 'style': 'aucun', 'source': start['id']})
        self.assertEqual((code, improved), (200, {'prompt': 'The same small brown square, as a watercolor painting.'}))
        code, item, _ = self.alice.call('/api/creation', 'POST', {'prompt': 'en aquarelle', 'style': 'aucun', 'size': '1152x896', 'improved': improved['prompt'],
                                                                 'source': start['id'], 'strength': 'libre'})
        self.assertEqual(code, 201, item)
        self.assertEqual((item['width'], item['height']), (1152, 896))
        generation = item['generation']
        self.assertEqual((generation['source'], generation['strength']), (start['id'], {'id': 'libre', 'name': 'Libre', 'value': 0.875}))
        self.assertEqual(generation['sent'], 'The same small brown square, as a watercolor painting.')
        # Without a strength: "Équilibré". A created image can be the starting point of another one.
        code, again, _ = self.alice.call('/api/creation', 'POST', {'prompt': 'en aquarelle', 'style': 'aucun', 'size': '1024x1024', 'source': item['id']})
        self.assertEqual((code, again['generation']['strength']['value']), (201, 0.75), again)
        code, plain, _ = self.alice.call('/api/creation', 'POST', {'prompt': 'en aquarelle', 'style': 'aucun', 'size': '1152x896'})
        self.assertEqual(code, 201, plain)
        read = lambda i: self.alice.opener.open(ORIGIN + '/api/attachments/' + i, timeout=20).read()
        self.assertNotEqual(read(item['id']), read(plain['id']))
        # "Retoucher": an instruction written by Qwen, no strength, no style words even with a style chosen (blue in the mock).
        code, instruction, _ = self.alice.call('/api/creation/improve', 'POST', {'prompt': 'mets le carré en bleu', 'style': 'aquarelle', 'source': start['id'], 'retouch': True})
        self.assertEqual((code, instruction), (200, {'prompt': 'Make the square blue. Keep everything else exactly the same: the size and the framing.'}))
        code, retouched, _ = self.alice.call('/api/creation', 'POST', {'prompt': 'mets le carré en bleu', 'style': 'aquarelle', 'size': '1152x896', 'improved': instruction['prompt'],
                                                                      'source': start['id'], 'strength': 'libre', 'retouch': True, 'quality': 'tres-hd'})
        self.assertEqual(code, 201, retouched)
        generation = retouched['generation']
        self.assertEqual((generation['source'], generation['retouch'], generation['style'], generation['sent']), (start['id'], True, 'aucun', instruction['prompt']))
        self.assertNotIn('strength', generation); self.assertNotIn('quality', generation)
        self.assertEqual((retouched['width'], retouched['height']), (1152, 896))
        self.assertNotIn(read(retouched['id']), (read(item['id']), read(plain['id'])))
        # "Retoucher" a painted zone: the mask goes with the image (purple in the mock); only with "Retoucher".
        zone = 'data:image/png;base64,' + base64.b64encode(png(40, 30)).decode()
        code, painted, _ = self.alice.call('/api/creation', 'POST', {'prompt': 'en bleu', 'size': '1152x896', 'source': start['id'], 'retouch': True, 'mask': zone})
        self.assertEqual(code, 201, painted)
        self.assertEqual((painted['generation']['retouch'], painted['generation']['zone']), (True, True))
        self.assertNotIn(read(painted['id']), (read(retouched['id']), read(item['id'])))
        for body in ({'retouch': True, 'mask': 'pas une image'}, {'retouch': True, 'mask': base64.b64encode(b'GIF89a').decode()}, {'mask': zone}):
            self.assertEqual(self.alice.call('/api/creation', 'POST', {'prompt': 'x', 'size': '1024x1024', 'source': start['id'], **body})[0], 400, body)
        # "Retoucher" with other images (images 2 and 3), in order; Qwen sees each one after its number (orange in the mock).
        _, second = upload(self.alice, png(41, 30), 'deux.png')
        _, third = upload(self.alice, png(42, 30), 'trois.png')
        code, several, _ = self.alice.call('/api/creation/improve', 'POST', {'prompt': 'les trois ensemble', 'source': start['id'], 'retouch': True,
                                                                             'references': [second['id'], third['id']]})
        self.assertEqual((code, several), (200, {'prompt': 'Put the square from image 1 next to the 2 square(s) of the other images. Keep the square of image 1.'}))
        code, combined, _ = self.alice.call('/api/creation', 'POST', {'prompt': 'les trois ensemble', 'size': '1152x896', 'improved': several['prompt'],
                                                                      'source': start['id'], 'retouch': True, 'references': [second['id'], third['id']]})
        self.assertEqual(code, 201, combined)
        self.assertEqual((combined['generation']['source'], combined['generation']['references']), (start['id'], [second['id'], third['id']]))
        self.assertNotIn(read(combined['id']), (read(retouched['id']), read(painted['id'])))
        code, with_zone, _ = self.alice.call('/api/creation', 'POST', {'prompt': 'le chat de l’image 2', 'size': '1152x896', 'source': start['id'], 'retouch': True,
                                                                       'mask': zone, 'references': [second['id']]})
        self.assertEqual((code, with_zone['generation'].get('zone'), with_zone['generation'].get('references')), (201, True, [second['id']]), with_zone)
        # Refused: with "Transformer", without a starting image, three others, twice the same, the starting image again, someone else's.
        for body in ({'source': start['id'], 'references': [second['id']]},
                     {'retouch': True, 'references': [second['id']]},
                     {'source': start['id'], 'retouch': True, 'references': [second['id'], third['id'], item['id']]},
                     {'source': start['id'], 'retouch': True, 'references': [second['id'], second['id']]},
                     {'source': start['id'], 'retouch': True, 'references': [start['id']]},
                     {'source': start['id'], 'retouch': True, 'references': ['00000000-0000-4000-8000-000000000000']}):
            self.assertEqual(self.alice.call('/api/creation', 'POST', {'prompt': 'x', 'size': '1024x1024', **body})[0], 400, body)
        self.assertEqual(self.alice.call('/api/creation', 'GET')[1]['max_references'], 2)
        # "Enlever le fond": a new transparent PNG next to the original, which stays.
        code, cut, _ = self.alice.call('/api/creation/cutout', 'POST', {'source': start['id']})
        self.assertEqual(code, 201, cut)
        self.assertEqual((cut['mime'], cut['width'], cut['height'], cut['name']), ('image/png', 48, 36, 'départ sans fond.png'))
        self.assertEqual((cut['generation']['cutout'], cut['generation']['source']), (True, start['id']))
        stored = read(cut['id'])
        self.assertEqual(stored[25], 6, 'PNG with transparency (colour type RGBA)')
        _, bob_picture = upload(self.bob, png(9, 9))
        for body in ({'source': bob_picture['id']}, {'source': '00000000-0000-4000-8000-000000000000'}, {'source': 'pas-un-id'}, {}):
            self.assertIn(self.alice.call('/api/creation/cutout', 'POST', body)[0], (400, 422), body)
        # Without a starting image, "retouch" means nothing: an ordinary image.
        code, alone, _ = self.alice.call('/api/creation', 'POST', {'prompt': 'une pomme', 'style': 'aucun', 'size': '768x768', 'retouch': True})
        self.assertEqual((code, 'retouch' in alone['generation'], 'source' in alone['generation']), (201, False, False))
        # Someone else's image, a document, an unknown strength: refused before any call to the image model.
        _, bob_image = upload(self.bob, png(8, 8))
        for body in ({'source': bob_image['id']}, {'source': start['id'], 'strength': '0.9'}, {'source': 'pas-un-id'}):
            self.assertIn(self.alice.call('/api/creation', 'POST', {'prompt': 'x', 'size': '1024x1024', **body})[0], (400, 422), body)
        self.assertEqual(self.alice.call('/api/creation/improve', 'POST', {'prompt': 'x', 'source': bob_image['id']})[0], 400)
        code, failed, _ = self.alice.call('/api/creation', 'POST', {'prompt': 'image-error', 'size': '1024x1024', 'source': start['id']})
        self.assertEqual(code, 503); self.assertNotIn('integration-test-key', json.dumps(failed))

    def test_05j_users_write_their_own_styles(self):
        code, config, _ = self.alice.call('/api/creation')
        self.assertEqual((code, config['my_styles'], config['max_styles']), (200, [], 30))
        # Words proposed by Qwen from a description in French, cleaned.
        code, words, _ = self.alice.call('/api/creation/styles/suggest', 'POST', {'description': 'des néons des années 80'})
        self.assertEqual((code, words), (200, {'words': 'neon glow, synthwave palette, chrome reflections'}))
        code, style, _ = self.alice.call('/api/creation/styles', 'POST', {'name': '  Néon\n80 ', 'words': words['words'] + '.'})
        self.assertEqual(code, 201, style)
        self.assertEqual((style['name'], style['words'], style['example']), ('Néon 80', 'neon glow, synthwave palette, chrome reflections', False))
        path = '/api/creation/styles/' + style['id']
        self.assertEqual(self.alice.call(path + '/example')[0], 404)
        code, made, _ = self.alice.call(path + '/example', 'POST')
        self.assertEqual((code, made['example']), (200, True), made)
        example = self.alice.opener.open(ORIGIN + path + '/example', timeout=20)
        self.assertEqual(example.headers['Content-Type'], 'image/jpeg'); self.assertTrue(example.read().startswith(b'\xff\xd8'))
        # The style is used like a built-in one, for creating and improving.
        code, item, _ = self.alice.call('/api/creation', 'POST', {'prompt': 'une ville', 'style': style['id'], 'size': '1024x1024'})
        self.assertEqual(code, 201, item)
        self.assertEqual(item['generation']['sent'], 'une ville\n\nStyle: neon glow, synthwave palette, chrome reflections.')
        self.assertEqual((item['generation']['style'], item['generation']['style_name']), (style['id'], 'Néon 80'))
        self.assertIsNone(item['generation']['improved'])
        self.assertEqual(self.alice.call('/api/creation/improve', 'POST', {'prompt': 'une ville', 'style': style['id']})[0], 200)
        self.assertEqual([s['id'] for s in self.alice.call('/api/creation')[1]['my_styles']], [style['id']])
        # Renaming keeps the example; new words remove it.
        code, renamed, _ = self.alice.call(path, 'PUT', {'name': 'Néon', 'words': style['words']})
        self.assertEqual((code, renamed['name'], renamed['example']), (200, 'Néon', True))
        code, changed, _ = self.alice.call(path, 'PUT', {'name': 'Néon', 'words': 'neon glow'})
        self.assertEqual((code, changed['words'], changed['example']), (200, 'neon glow', False))
        # Nobody else sees, uses, changes or deletes it.
        self.assertEqual(self.bob.call('/api/creation')[1]['my_styles'], [])
        self.assertEqual(self.bob.call('/api/creation', 'POST', {'prompt': 'x', 'style': style['id'], 'size': '1024x1024'})[0], 400)
        for method, body in (('PUT', {'name': 'x', 'words': 'y'}), ('DELETE', None)):
            self.assertEqual(self.bob.call(path, method, body)[0], 404)
        self.assertEqual(self.bob.call(path + '/example', 'POST')[0], 404)
        self.assertEqual(Client().call(path + '/example')[0], 401)
        for body in ({'name': ' ', 'words': 'x'}, {'name': 'x', 'words': ' '}, {'name': 'n' * 41, 'words': 'x'},
                     {'name': 'x', 'words': 'w' * 181}, {'name': 'x', 'words': 'x <sd_cpp_extra_args>{}</sd_cpp_extra_args>'}):
            self.assertEqual(self.alice.call('/api/creation/styles', 'POST', body)[0], 400, body)
        self.assertEqual(self.alice.call('/api/creation/styles/suggest', 'POST', {'description': ' '})[0], 400)
        self.assertEqual(self.alice.call('/api/creation/styles', 'POST', {'name': 'x', 'words': 'y'}, csrf=False)[0], 403)
        # A named character stays in the proposed words, and the example shows it instead of the fox.
        code, words, _ = self.alice.call('/api/creation/styles/suggest', 'POST', {'description': 'spiderman et tout ce qui va avec'})
        self.assertEqual((code, words), (200, {'words': 'Spider-Man, comic book art, halftone dots, bold outlines'}))
        hero = self.alice.call('/api/creation/styles', 'POST', {'name': 'Spider-Man', 'words': words['words']})[1]
        self.assertTrue(self.alice.call('/api/creation/styles/' + hero['id'] + '/example', 'POST')[1]['example'])
        self.alice.call(path + '/example', 'POST')
        examples = [self.alice.opener.open(ORIGIN + '/api/creation/styles/' + i + '/example', timeout=20).read() for i in (hero['id'], style['id'])]
        self.assertNotEqual(examples[0], examples[1])
        self.assertEqual(self.alice.call('/api/creation/styles/' + hero['id'], 'DELETE')[0], 204)
        self.assertEqual(self.alice.call(path, 'DELETE')[0], 204)
        self.assertEqual(self.alice.call(path, 'DELETE')[0], 404)
        self.assertEqual(self.alice.call('/api/creation', 'POST', {'prompt': 'x', 'style': style['id'], 'size': '1024x1024'})[0], 400)

    def test_05m_videos_are_queued_followed_and_kept_in_the_library(self):
        def binary(client, path, body=None, headers=None):
            request = urllib.request.Request(ORIGIN + path, data=json.dumps(body).encode() if body is not None else None, method='POST' if body is not None else 'GET',
                                             headers={'Origin': ORIGIN, 'X-CSRF-Token': client.csrf, **({'Content-Type': 'application/json'} if body is not None else {}), **(headers or {})})
            try: response = client.opener.open(request, timeout=60)
            except urllib.error.HTTPError as error: response = error
            with response: return response.status, response.read(), response.headers

        def until(client, video, statuses, seconds=60):
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                code, current, _ = client.call('/api/video/' + video['id'])
                if code == 200 and current['status'] in statuses: return current
                time.sleep(0.4)
            self.fail(f'video {video["id"]} never reached {statuses}: {current}')

        code, config, _ = self.alice.call('/api/video')
        self.assertEqual(code, 200)
        self.assertTrue(config['configured'])
        self.assertEqual([d['frames'] for d in config['durations']], [33, 49, 81])
        self.assertEqual([(r['id'], r['measured']) for r in config['resolutions']], [('480p', True), ('720p', False)])
        self.assertEqual((config['max_total'], config['open'], config['videos']), (2, 0, []))
        self.assertEqual(Client().call('/api/video')[0], 401)
        code, start = upload(self.alice, png(48, 36, b'video-start'))
        self.assertEqual(code, 201)
        code, bob_start = upload(self.bob, png(40, 30, b'video-bob'))
        self.assertEqual(code, 201)

        # "Améliorer": Qwen looks at the starting image (its thumbnail); quotes around the answer are removed.
        code, improved, _ = self.alice.call('/api/video/improve', 'POST', {'prompt': 'il tourne', 'source': start['id']})
        self.assertEqual((code, improved), (200, {'prompt': 'The small brown square slowly rotates while the light shifts. il tourne'}))
        self.assertEqual(self.alice.call('/api/video/improve', 'POST', {'prompt': '', 'source': bob_start['id']})[0], 400, 'not her image')

        base = {'source': start['id'], 'prompt': 'video-slow un carré', 'resolution': '480p', 'orientation': 'paysage', 'duration': 2, 'steps': 20,
                'smooth': True, 'camera': 'avance', 'negative': 'blurry,   text'}
        for bad in ({'resolution': '1080p'}, {'orientation': 'carré'}, {'duration': 4}, {'steps': 25}, {'camera': 'zoom'}, {'prompt': 'x <lora:a:1>'},
                    {'source': str(uuid.uuid4())}, {'source': bob_start['id']}, {'seed': 2**31}, {'prompt': ' ', 'camera': None}):
            self.assertEqual(self.alice.call('/api/video', 'POST', {**base, **bad})[0], 400, bad)
        self.assertEqual(self.alice.call('/api/video', 'POST', base, csrf=False)[0], 403)

        # Alice's video is sent at once; Bob's waits in the queue of L'Observatoire (the fake service refuses two at once).
        code, first, _ = self.alice.call('/api/video', 'POST', base)
        self.assertEqual(code, 201, first)
        self.assertEqual(first['sent'], 'video-slow un carré The camera slowly pushes in toward the subject.')
        self.assertEqual((first['negative'], first['settings']['size'], first['settings']['frames'], first['settings']['fps'], first['settings']['estimate_seconds']),
                         ('blurry, text', '832x480', 33, 32, 94))
        self.assertIsInstance(first['settings']['seed'], int)
        self.assertEqual(self.alice.call('/api/video', 'POST', base)[0], 429, 'one video at a time per account')
        code, second, _ = self.bob.call('/api/video', 'POST', {**base, 'source': bob_start['id'], 'prompt': 'un carré de bob', 'camera': None, 'seed': 7, 'smooth': False})
        self.assertEqual(code, 201, second)
        self.assertEqual(second['sent'], 'un carré de bob')
        compose('exec', '-T', 'backend', '/app/observatoire', 'create-user', input=json.dumps({'username': 'carol', 'password': PASSWORD}).encode(), stdout=subprocess.DEVNULL)
        carol = Client(); carol.login('carol')
        code, carol_start = upload(carol, png(40, 30, b'video-carol'))
        code, refused, _ = carol.call('/api/video', 'POST', {**base, 'source': carol_start['id']})
        self.assertEqual(code, 429, 'two videos in all')
        self.assertIn('file', refused['error'])
        self.assertEqual(carol.call('/api/video')[1]['open'], 2)
        first = until(self.alice, first, ('running',))
        waiting = self.bob.call('/api/video/' + second['id'])[1]
        self.assertEqual((waiting['status'], waiting['position']), ('waiting', 1))
        self.assertEqual(self.bob.call('/api/video/' + second['id'], 'DELETE')[0], 204, 'a waiting video leaves the queue')
        self.assertEqual(self.alice.call('/api/video/' + first['id'], 'DELETE')[0], 409, 'a video being made cannot be stopped')
        self.assertEqual(self.alice.call('/api/video/' + second['id'])[0], 404)
        code, second, _ = self.bob.call('/api/video', 'POST', {**base, 'source': bob_start['id'], 'prompt': 'un carré de bob', 'camera': None, 'seed': 7, 'smooth': False})
        self.assertEqual(code, 201, second)

        # The API restarts while one video is being made and another waits: both are taken up from the database.
        compose('restart', 'backend', stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        wait_ready()
        first = until(self.alice, first, ('ready', 'failed', 'lost'))
        self.assertEqual(first['status'], 'ready', first)
        self.assertTrue(first['started_at'] and first['finished_at'] and first['attachment'])
        second = until(self.bob, second, ('ready', 'failed', 'lost'))
        self.assertEqual(second['status'], 'ready', second)

        # The MP4 lives in the library: played in parts (Range), with the starting image as thumbnail.
        items = {item['id']: item for item in self.alice.call('/api/attachments')[1]['items']}
        video = items[first['attachment']]
        self.assertEqual((video['kind'], video['mime'], video['width'], video['height']), ('video', 'video/mp4', 832, 480))
        self.assertEqual(video['name'], 'video-slow un carré.mp4')
        self.assertTrue(video['generation']['video'])
        self.assertEqual((video['generation']['seed'], video['generation']['source'], video['generation']['camera']), (first['settings']['seed'], start['id'], 'avance'))
        code, data, headers = binary(self.alice, '/api/attachments/' + video['id'])
        self.assertEqual((code, headers['Content-Type'], data[4:8], headers['Accept-Ranges']), (200, 'video/mp4', b'ftyp', 'bytes'))
        self.assertEqual(len(data), video['size'])
        code, part, headers = binary(self.alice, '/api/attachments/' + video['id'], headers={'Range': 'bytes=4-11'})
        self.assertEqual((code, part, headers['Content-Range']), (206, data[4:12], f'bytes 4-11/{len(data)}'))
        code, thumb, headers = binary(self.alice, '/api/attachments/' + video['id'] + '/thumbnail')
        self.assertEqual((code, headers['Content-Type'], thumb[:3]), (200, 'image/jpeg', b'\xff\xd8\xff'))
        self.assertEqual(binary(self.bob, '/api/attachments/' + video['id'])[0], 404)
        self.assertEqual(binary(self.alice, '/api/video/' + first['id'] + '/thumbnail')[0], 200)
        self.assertEqual(binary(self.bob, '/api/video/' + first['id'] + '/thumbnail')[0], 404)
        self.assertEqual(sql(f"SELECT octet_length(source_data) FROM videos WHERE id='{first['id']}'"), '0', 'the starting image is let go once done')

        # GIF and WebP made from the kept MP4.
        code, gif, headers = binary(self.alice, '/api/video/export', {'attachment': video['id'], 'format': 'gif'})
        self.assertEqual((code, headers['Content-Type'], gif[:6]), (200, 'image/gif', b'GIF89a'))
        self.assertIn('video-slow', headers['Content-Disposition'])
        code, webp, headers = binary(self.alice, '/api/video/export', {'attachment': video['id'], 'format': 'webp'})
        self.assertEqual((code, headers['Content-Type'], webp[8:12]), (200, 'image/webp', b'WEBP'))
        self.assertEqual(binary(self.alice, '/api/video/export', {'attachment': video['id'], 'format': 'png'})[0], 400)
        self.assertEqual(binary(self.bob, '/api/video/export', {'attachment': video['id'], 'format': 'gif'})[0], 404)
        self.assertEqual(binary(self.alice, '/api/video/export', {'attachment': start['id'], 'format': 'gif'})[0], 404, 'an image is not a video')

        # A video is never attached to a message (Qwen does not read videos).
        chat = self.alice.create('Une vidéo ?')
        code, _, _ = self.alice.call('/api/conversations/' + chat['id'], 'PUT', {'version': chat['version'], 'messages': [
            {'role': 'user', 'content': 'Regarde', 'attachments': [{'id': video['id'], 'name': video['name'], 'kind': 'video', 'width': 832, 'height': 480}]}]})
        self.assertEqual(code, 400)

        # Failed on the server, forgotten by the server (state 500, content 404), not an MP4: said plainly.
        for prompt, status, words in (('video-fail', 'failed', 'CUDA out of memory'), ('video-lost', 'lost', 'ne connaît plus'), ('video-notmp4', 'failed', 'MP4')):
            code, made, _ = self.alice.call('/api/video', 'POST', {**base, 'prompt': prompt, 'smooth': False})
            self.assertEqual(code, 201, made)
            made = until(self.alice, made, ('ready', 'failed', 'lost'))
            self.assertEqual(made['status'], status, made)
            self.assertIn(words, made['error'])

        # A finished video leaves the list; the library keeps it.
        self.assertEqual(self.alice.call('/api/video/' + first['id'], 'DELETE')[0], 204)
        self.assertEqual(binary(self.alice, '/api/attachments/' + video['id'])[0], 200)
        self.assertNotIn(first['id'], [v['id'] for v in self.alice.call('/api/video')[1]['videos']])

        # Room for the MP4 is kept in the library (30 Mo).
        sql(f"UPDATE attachments SET size=size+{480 * 1024 * 1024} WHERE id='{start['id']}'")
        try:
            code, full, _ = self.alice.call('/api/video', 'POST', base)
            self.assertEqual(code, 400)
            self.assertIn('30 Mo', full['error'])
        finally:
            sql(f"UPDATE attachments SET size=size-{480 * 1024 * 1024} WHERE id='{start['id']}'")

    def test_06_upstream_errors_release_the_generation_lease(self):
        chat = self.alice.create('upstream-error'); path = '/api/conversations/'+chat['id']
        code, result, _ = self.alice.call(path+'/generate', 'POST', {'version':chat['version']})
        self.assertEqual(code, 502); self.assertNotIn('integration-test-key', json.dumps(result))
        self.assertEqual(self.alice.call(path, 'PUT', {'version':chat['version'], 'messages':[{'role':'user','content':'Retry'}]})[0], 200)

    def test_07_cancel_preserves_partial_response_and_releases_lock(self):
        chat = self.alice.create('slow'); path = '/api/conversations/'+chat['id']
        response = self.alice.call(path+'/generate', 'POST', {'version':chat['version']}, stream=True)
        self.assertEqual(response.status,200); self.assertTrue(response.readline()); response.close()
        saved = None
        for _ in range(40):
            saved = self.alice.call(path)[1]
            if saved['version'] > chat['version']: break
            time.sleep(0.1)
        self.assertGreater(saved['version'],chat['version'])
        self.assertTrue(saved['messages'][-1]['interrupted'])
        self.assertEqual(self.alice.call(path,'PUT',{'version':saved['version'],'messages':[{'role':'user','content':'After stop'}]})[0],200)

    def test_08_session_rotation_logout_and_expiration(self):
        client = Client(); client.login(); old_cookie = next(iter(client.cookies)).value
        client.login(); new_cookie = next(iter(client.cookies)).value; self.assertNotEqual(old_cookie,new_cookie)
        replay = Client(); request = urllib.request.Request(ORIGIN+'/api/auth/me',headers={'Cookie':'observatoire_session='+old_cookie})
        with self.assertRaises(urllib.error.HTTPError) as error: replay.opener.open(request)
        self.assertEqual(error.exception.code,401)
        self.assertEqual(client.call('/api/auth/logout','POST')[0],204)
        self.assertEqual(client.call('/api/auth/me')[0],401)
        expired = Client(); expired.login('bob')
        token = next(iter(expired.cookies)).value
        import hashlib
        sql("UPDATE sessions SET expires_at=now()-interval '1 second' WHERE token_hash='"+hashlib.sha256(token.encode()).hexdigest()+"'",admin=True)
        self.assertEqual(expired.call('/api/auth/me')[0],401)

    def test_09_password_change_revokes_all_sessions(self):
        first=Client();first.login('bob');second=Client();second.login('bob')
        self.assertEqual(first.call('/api/auth/password','PUT',{'current_password':'wrong','new_password':'New-integration-password-2026!'})[0],401)
        self.assertEqual(first.call('/api/auth/me')[0],200)
        self.assertEqual(first.call('/api/auth/password','PUT',{'current_password':PASSWORD,'new_password':'short'})[0],400)
        self.assertEqual(first.call('/api/auth/password','PUT',{'current_password':PASSWORD,'new_password':'New-integration-password-2026!'})[0],204)
        self.assertEqual(second.call('/api/auth/me')[0],401)
        self.assertEqual(Client().call('/api/auth/login','POST',{'username':'bob','password':PASSWORD})[0],401)
        Client().login('bob','New-integration-password-2026!')

    def test_10_rate_limit_blocks_repeated_failures(self):
        client=Client();codes=[]
        for _ in range(9):codes.append(client.call('/api/auth/login','POST',{'username':'does-not-exist','password':'wrong-password'})[0])
        self.assertIn(429,codes)

    def test_11_history_and_sessions_survive_api_restart(self):
        chat=self.alice.create('Persist across restart')
        compose('restart','backend',stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        wait_ready()
        self.assertEqual(self.alice.call('/api/auth/me')[0],200)
        self.assertEqual(self.alice.call('/api/conversations/'+chat['id'])[1]['messages'][0]['content'],'Persist across restart')

    def test_12_backup_can_be_restored(self):
        dump=compose('exec','-T','db','pg_dump','-U','observatoire_app','-d','observatoire','-Fc',capture_output=True).stdout
        self.assertGreater(len(dump),1000)
        sql('CREATE DATABASE restore_check',admin=True)
        compose('exec','-T','db','pg_restore','--no-owner','--no-privileges','-U','observatoire_owner','-d','restore_check',input=dump,stdout=subprocess.DEVNULL)
        self.assertEqual(sql('SELECT count(*) FROM conversations',database='restore_check',admin=True),sql('SELECT count(*) FROM conversations'))

    def test_11b_restart_during_stream_preserves_partial_answer(self):
        chat=self.alice.create('slow');path='/api/conversations/'+chat['id']
        response=self.alice.call(path+'/generate','POST',{'version':chat['version']},stream=True)
        self.assertTrue(response.readline())
        compose('restart','backend',stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        response.close();wait_ready()
        saved=self.alice.call(path)[1]
        self.assertGreater(saved['version'],chat['version'])
        self.assertTrue(saved['messages'][-1]['interrupted'])
        self.assertEqual(self.alice.call(path,'PUT',{'version':saved['version'],'messages':[{'role':'user','content':'After restart'}]})[0],200)

    def test_13_web_search_is_open_by_default_can_be_closed_and_runs_through_the_orchestrator(self):
        self.assertTrue(self.alice.call('/api/auth/me')[1]['user']['recherche_web'], 'open to every account')
        sql("UPDATE users SET recherche_web=false WHERE username='alice'", admin=True)
        self.assertFalse(self.alice.call('/api/auth/me')[1]['user']['recherche_web'])
        chat = self.alice.create('cherche la dernière version de Rust'); path = '/api/conversations/'+chat['id']
        code, result, _ = self.alice.call(path+'/generate', 'POST', {'version': chat['version'], 'recherche': 'auto'})
        self.assertEqual(code, 403, result)
        self.assertEqual(self.alice.call(path+'/generate', 'POST', {'version': chat['version'], 'recherche': 'extreme'})[0], 400)
        sql("UPDATE users SET recherche_web=true WHERE username='alice'", admin=True)
        try:
            self.assertTrue(self.alice.call('/api/auth/me')[1]['user']['recherche_web'])
            with self.alice.call(path+'/generate', 'POST', {'version': chat['version'], 'recherche': 'auto'}, stream=True) as response:
                self.assertEqual(response.status, 200); raw = response.read().decode()
            self.assertIn('"Rapport "', raw); self.assertIn('en cours [1][7].', raw)  # text written by the tool, streamed
            self.assertIn('"contenu"', raw); self.assertIn('data: [DONE]', raw)
            saved = self.alice.call(path)[1]; last = saved['messages'][-1]
            self.assertEqual(last['content'], 'Rapport vérifié sur « cherche la dernière version de Rust » (web) [1].\n\n**Sources**\n\n- [1] [Exemple](<https://exemple.fr>)')
            self.assertFalse(last.get('interrupted'))
            self.assertEqual([e['type'] for e in last['outils']], ['appel', 'planification', 'recherche', 'section', 'sources', 'fin'])
            self.assertIn('Partie écrite', raw, 'report part streamed while the others are written')
            self.assertNotIn('texte', last['outils'][3], 'not kept twice: the final text holds it')
            self.assertTrue(all(e['outil'] == 'recherche_web' for e in last['outils']))
            self.assertEqual(last['outils'][2]['pages'][0]['url'], 'https://exemple.fr')
            # Depth chosen in the menu: the tool is imposed at that depth.
            chat = self.alice.create('Rust ou Go ?'); path = '/api/conversations/'+chat['id']
            with self.alice.call(path+'/generate', 'POST', {'version': chat['version'], 'recherche': 'tres_approfondie'}, stream=True) as response: response.read()
            self.assertIn('(tres_approfondie)', self.alice.call(path)[1]['messages'][-1]['content'])
            chat = self.alice.create('Rust ou Go ?'); path = '/api/conversations/'+chat['id']
            with self.alice.call(path+'/generate', 'POST', {'version': chat['version'], 'recherche': 'web'}, stream=True) as response: response.read()
            self.assertIn('(web)', self.alice.call(path)[1]['messages'][-1]['content'])
            # Without the button: an ordinary answer, no tool offered to Qwen.
            chat = self.alice.create('bonjour'); path = '/api/conversations/'+chat['id']
            with self.alice.call(path+'/generate', 'POST', {'version': chat['version']}, stream=True) as response: response.read()
            last = self.alice.call(path)[1]['messages'][-1]
            self.assertEqual(json.loads(last['content'])['outils'], []); self.assertNotIn('outils', last)
            # The steps belong to the answer: a client cannot put them on a question.
            code, _, _ = self.alice.call(path, 'PUT', {'version': self.alice.call(path)[1]['version'],
                                                       'messages': [{'role': 'user', 'content': 'x', 'outils': [{'type': 'fin'}]}]})
            self.assertEqual(code, 400)
        finally:
            sql("UPDATE users SET recherche_web=true WHERE username='alice'", admin=True)

    def test_13b_stop_reaches_the_answer_even_if_the_connection_stays_open(self):
        chat = self.alice.create('slow'); path = '/api/conversations/'+chat['id']
        # The browser's connection stays open, as when a proxy does not pass on its closing.
        response = self.alice.call(path+'/generate', 'POST', {'version': chat['version']}, stream=True)
        self.assertTrue(response.readline())
        # bob's password was changed by test_09: a new session with the new one.
        other = Client(); other.login('bob', 'New-integration-password-2026!')
        self.assertEqual(other.call(path+'/stop', 'POST')[0], 404, 'another account cannot stop it')
        code, _, _ = self.alice.call(path+'/stop', 'POST')
        self.assertEqual(code, 204)
        saved = self.alice.call(path)[1]
        self.assertGreater(saved['version'], chat['version'], 'saved before /stop answers')
        self.assertTrue(saved['messages'][-1]['interrupted'])
        self.assertEqual(self.alice.call(path, 'PUT', {'version': saved['version'], 'messages': [{'role': 'user', 'content': 'Après Stop'}]})[0], 200)
        self.assertEqual(self.alice.call(path+'/stop', 'POST')[0], 204, 'nothing running: nothing to do')
        response.close()

    def test_13c_ephemeral_chat_is_answered_but_never_saved(self):
        before = sql('SELECT count(*), coalesce(sum(version), 0) FROM conversations', admin=True)
        def ephemere(messages, **settings):
            body = {'id': str(uuid.uuid4()), 'messages': messages, **settings}
            return self.alice.call('/api/ephemere', 'POST', body, stream=True), body['id']
        exchange = [{'role': 'user', 'content': 'premier secret éphémère'}, {'role': 'assistant', 'content': 'Noté.', 'outils': [{'type': 'fin'}]},
                    {'role': 'user', 'content': 'second secret éphémère'}]
        response, _ = ephemere(exchange, temperature=1.1)
        with response:
            self.assertEqual(response.status, 200); raw = response.read().decode()
        self.assertIn('data: [DONE]', raw)
        reply = json.loads(''.join(json.loads(line[6:])['choices'][0]['delta'].get('content', '')
                                   for line in raw.splitlines() if line.startswith('data: {') and '"choices": [{"delta"' in line))
        self.assertEqual((reply['question'], reply['temperature']), ('second secret éphémère', 1.1))
        self.assertEqual(sql('SELECT count(*), coalesce(sum(version), 0) FROM conversations', admin=True), before, 'nothing written')
        self.assertEqual(sql("SELECT count(*) FROM conversations WHERE messages::text LIKE '%secret éphémère%'", admin=True), '0')
        # Web search, at the depth chosen in the menu.
        response, _ = ephemere([{'role': 'user', 'content': 'Rust ou Go ?'}], recherche='tres_approfondie')
        with response: raw = response.read().decode()
        self.assertIn('(tres_approfondie)', raw); self.assertIn('data: [DONE]', raw)
        # Files would be kept in the library: refused, like an invalid exchange.
        image = {'id': str(uuid.uuid4()), 'name': 'a.png', 'width': 10, 'height': 10}
        code, result, _ = self.alice.call('/api/ephemere', 'POST', {'id': str(uuid.uuid4()), 'messages': [{'role': 'user', 'content': 'et ça ?', 'attachments': [image]}]})
        self.assertEqual(code, 400, result); self.assertIn('fichiers', result['error'])
        self.assertEqual(self.alice.call('/api/ephemere', 'POST', {'id': str(uuid.uuid4()), 'messages': exchange[:2]})[0], 400)
        self.assertEqual(self.alice.call('/api/ephemere', 'POST', {'id': str(uuid.uuid4()), 'messages': exchange}, csrf=False)[0], 403)
        # Stop: only its owner reaches it; one ephemeral answer at a time per account.
        response, answer = ephemere([{'role': 'user', 'content': 'slow'}])
        self.assertTrue(response.readline())
        self.assertEqual(self.alice.call('/api/ephemere', 'POST', {'id': answer, 'messages': exchange})[0], 409)
        other = Client(); other.login('bob', 'New-integration-password-2026!')
        self.assertEqual(other.call(f'/api/ephemere/{answer}/stop', 'POST')[0], 204)
        self.assertEqual(self.alice.call(f'/api/ephemere/{answer}/stop', 'POST')[0], 204)
        rest = response.read().decode(); response.close()
        self.assertNotIn('[DONE]', rest, 'stopped before the end')
        for _ in range(20):
            response, _ = ephemere(exchange)
            if response.status == 200: break
            response.close(); time.sleep(0.1)
        with response: self.assertIn('data: [DONE]', response.read().decode(), 'free again after Stop')

    def test_14_without_orchestrator_qwen_answers_directly(self):
        compose('stop', 'orchestrateur', stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            chat = self.alice.create('question directe'); path = '/api/conversations/'+chat['id']
            with self.alice.call(path+'/generate', 'POST', {'version': chat['version']}, stream=True) as response:
                self.assertEqual(response.status, 200); response.read()
            self.assertEqual(json.loads(self.alice.call(path)[1]['messages'][-1]['content'])['question'], 'question directe')
            chat = self.alice.create('cherche quelque chose'); path = '/api/conversations/'+chat['id']
            with self.alice.call(path+'/generate', 'POST', {'version': chat['version'], 'recherche': 'auto'}, stream=True) as response:
                self.assertEqual(response.status, 200); raw = response.read().decode()
            self.assertIn('indisponible', raw)
            last = self.alice.call(path)[1]['messages'][-1]
            self.assertEqual(last['outils'][0]['type'], 'indisponible')
            self.assertEqual(json.loads(last['content'])['outils'], [], 'answered by Qwen directly, without tools')
        finally:
            compose('start', 'orchestrateur', stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def test_15_administration_is_reserved_and_never_shows_content(self):
        # alice was the first account: she is the administrator.
        self.assertEqual(Client().call('/api/admin/activity')[0], 401)
        # An account of its own (earlier tests change bob's password and log the shared clients out).
        compose('exec', '-T', 'backend', '/app/observatoire', 'create-user', input=json.dumps({'username': 'dave', 'password': PASSWORD}).encode(), stdout=subprocess.DEVNULL)
        dave = Client(); dave.login('dave')
        alice = Client(); alice.login()
        self.assertEqual(dave.call('/api/admin/activity')[0], 403)
        self.assertEqual(alice.call('/api/admin/activity?debut=2026-12-06T10:00:00Z&fin=2026-12-06T09:00:00Z')[0], 400)
        self.assertEqual(alice.call('/api/admin/activity?debut=hier')[0], 400)
        dave.create('question-tres-secrete')
        code, result, _ = alice.call('/api/admin/activity')
        self.assertEqual(code, 200, result)
        self.assertNotIn('question-tres-secrete', json.dumps(result))
        row = next(account for account in result['accounts'] if account['username'] == 'dave')
        self.assertFalse(row['is_admin'])
        self.assertEqual(row['logins'], 1)
        self.assertGreaterEqual(row['new_conversations'], 1)
        self.assertIsNotNone(row['last_seen_at'])
        self.assertTrue(next(account for account in result['accounts'] if account['username'] == 'alice')['is_admin'])
        mine = [event for event in result['events'] if event['username'] == 'dave']
        self.assertIn('connexion', {event['kind'] for event in mine})
        self.assertIn((1, True), {(event['messages'], event['nouvelle']) for event in mine if event['kind'] == 'conversation'})
        # A range in the past: dave is listed, with nothing done in it.
        code, past, _ = alice.call('/api/admin/activity?debut=2000-01-01T00:00:00Z&fin=2000-01-02T00:00:00Z')
        self.assertEqual(code, 200, past)
        row = next(account for account in past['accounts'] if account['username'] == 'dave')
        self.assertEqual((row['logins'], row['conversations']), (0, 0))
        self.assertEqual(past['events'], [])


if __name__=='__main__':
    success=False
    try:
        compose('up','-d','--no-build',stdout=subprocess.DEVNULL)
        wait_ready()
        suite=unittest.defaultTestLoader.loadTestsFromTestCase(Integration)
        success=unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()
        if success and os.getenv('OBSERVATOIRE_BROWSER') == '1':
            environment = dict(os.environ, TEST_BASE_URL=ORIGIN)
            subprocess.run([os.getenv('BROWSER_RUNNER', 'node'), str(ROOT/'tests/browser.mjs')], env=environment, check=True, cwd=ROOT)
    finally:
        compose('down','-v','--remove-orphans',stdout=subprocess.DEVNULL)
        TEMP.cleanup()
    raise SystemExit(0 if success else 1)
