import json
import shutil
import sqlite3
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch
from urllib.parse import urlsplit

from backend.application import create_app
from backend.assessment import allocate
from backend.storage import digest


SAMPLE = Path(__file__).resolve().parents[1] / 'examples' / 'LectureLoop-DE-Photovoltaik.mp4'


class WorkflowTests(unittest.TestCase):
    def app(self, **config):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        app = create_app(dict(TESTING=True, DATA_DIR=temp.name, PUBLIC_URL='', OPENAI_API_KEY='',
                              WHISPER_CLI='', WHISPER_PYTHON='') | config)
        self.addCleanup(app.extensions['lecture_jobs'].shutdown)
        return app

    def sign_in(self, client, role, name=None):
        response = client.post('/api/demo', json={'role': role, 'student': name})
        self.assertEqual(response.status_code, 200, response.json)
        return {'Authorization': 'Bearer ' + response.json['token']}

    def wait_for_draft(self, client, path, auth):
        for _ in range(150):
            response = client.get(path, headers=auth)
            self.assertEqual(response.status_code, 200, response.json)
            draft = response.json
            if draft['status'] != 'processing':
                self.assertEqual(draft['status'], 'draft', draft.get('error'))
                return draft
            time.sleep(.04)
        self.fail('Lecture processing timed out')

    def test_frontend_and_role_gate(self):
        client = self.app().test_client()
        with client.get('/') as response:
            self.assertIn(b'LectureLoop', response.data)
        for path in ('/app.js', '/style.css', '/assessment.mjs'):
            with client.get(path) as response:
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers['X-Content-Type-Options'], 'nosniff')
        self.assertEqual(client.get('/backend/application.py').status_code, 404)
        self.assertEqual(client.get('/api/lectures').status_code, 401)
        self.assertTrue(client.get('/api/lectures', headers=self.sign_in(client, 'teacher')).json)

    def test_only_teacher_can_delete_unpublished_lectures(self):
        client = self.app().test_client()
        teacher = self.sign_in(client, 'teacher')
        student = self.sign_in(client, 'student', 'Alex Student')
        created = client.post('/api/lectures', headers=teacher, json={'title': 'Temporary draft', 'source': 'manual'})
        self.assertEqual(created.status_code, 201, created.json)
        path = '/api/lectures/' + created.json['id']
        self.assertEqual(client.delete(path, headers=student).status_code, 404)
        self.assertEqual(client.delete(path, headers=teacher).json['deleted'], True)
        self.assertEqual(client.get(path, headers=teacher).status_code, 404)
        self.assertEqual(client.delete('/api/lectures/sample-climate', headers=teacher).status_code, 409)
        self.assertEqual(client.get('/api/lectures/sample-climate', headers=teacher).status_code, 200)

    def test_quota_rounding_and_stable_ties(self):
        bank = [dict(topic=topic) for topic in 'AAAABBC']
        self.assertEqual([count for _, count in allocate(bank, 3)], [2, 1, 0])
        for size in range(1, len(bank) + 1):
            self.assertEqual(sum(count for _, count in allocate(bank, size)), size)
            self.assertTrue(all(count <= len(group) for group, count in allocate(bank, size)))
        for order in [('Radiation', 'Albedo'), ('Albedo', 'Radiation')]:
            self.assertEqual([items[0]['topic'] for items, count in allocate([dict(topic=topic) for topic in order], 1) if count], ['Albedo'])

    def test_migrates_older_database_and_preserves_attempt(self):
        with tempfile.TemporaryDirectory() as temp:
            db = sqlite3.connect(Path(temp) / 'lectureloop.sqlite')
            with db:
                db.executescript('''CREATE TABLE lectures(
                    id TEXT PRIMARY KEY,course TEXT NOT NULL,title TEXT NOT NULL,summary TEXT NOT NULL DEFAULT '',
                    questions TEXT NOT NULL DEFAULT '[]',count INTEGER NOT NULL DEFAULT 4,status TEXT NOT NULL,error TEXT,created TEXT NOT NULL);
                    INSERT INTO lectures VALUES ('legacy','demo','Prior quiz','Prior summary','[]',1,'published',NULL,'2026-01-01');
                    CREATE TABLE attempts (lecture TEXT NOT NULL REFERENCES lectures(id),student TEXT NOT NULL,
                    name TEXT NOT NULL,booklet TEXT NOT NULL,score INTEGER,submitted TEXT,PRIMARY KEY (lecture,student));''')
                db.execute("INSERT INTO attempts VALUES ('legacy',?,'Alex Student','[]',1,'2026-01-02')", (digest('Alex Student'),))
            db.close()
            client = self.app(DATA_DIR=temp).test_client()
            teacher = self.sign_in(client, 'teacher')
            alex = self.sign_in(client, 'student', 'Alex Student')
            row = client.get('/api/lectures/legacy', headers=teacher).json
            self.assertEqual((row['title'], row['sections'], row['provenance']), ('Prior quiz', [], None))
            self.assertEqual(client.post('/api/lectures/legacy/attempt', json={}, headers=alex).json['score'], 1)

    def test_transcript_drafts_locally(self):
        client = self.app().test_client()
        auth = self.sign_in(client, 'teacher')
        text = ('Ein Elektromotor wandelt elektrische Energie in Bewegung um. Der Generator erzeugt elektrische Energie. '
                'Die Batterie speichert einen Teil der erzeugten Energie. Ein Wechselrichter liefert Wechselstrom für das Stromnetz.')
        response = client.post('/api/lectures', headers=auth, json=dict(source='transcript', title='Energie', language='German', text=text))
        self.assertEqual(response.status_code, 202, response.json)
        draft = self.wait_for_draft(client, '/api/lectures/' + response.json['id'], auth)
        self.assertEqual(draft['provenance'], {'source': 'transcript', 'engine': 'extractive'})
        self.assertIsNone(draft['sections'][0]['start'])
        self.assertTrue(draft['questions'])

    @unittest.skipUnless(shutil.which('ffmpeg') and SAMPLE.is_file(), 'FFmpeg and bundled MP4 are required')
    def test_captioned_video_upload_publish_attempts_and_scores(self):
        client = self.app().test_client()
        teacher = self.sign_in(client, 'teacher')
        alex = self.sign_in(client, 'student', 'Alex Student')
        sam = self.sign_in(client, 'student', 'Sam Student')
        with patch('backend.media.fetch_json', side_effect=AssertionError('Unexpected provider call')):
            response = client.post('/api/lectures?source=video&language=German&title=Photovoltaik', headers=teacher,
                                   data=SAMPLE.read_bytes(), content_type='video/mp4')
            self.assertEqual(response.status_code, 202, response.json)
            path = '/api/lectures/' + response.json['id']
            draft = self.wait_for_draft(client, path, teacher)
        self.assertEqual(draft['provenance'], {'source': 'captions', 'engine': 'extractive'})
        self.assertTrue(any(section['start'] > 0 for section in draft['sections']))
        self.assertGreater(len(draft['questions']), draft['count'])
        self.assertEqual(client.post(path + '/attempt', headers=alex, json={}).status_code, 404)
        self.assertEqual(client.put(path, headers=teacher, json=draft | {'status': 'published'}).status_code, 200)
        for auth, expected in ((alex, draft['count']), (sam, 0)):
            start = client.post(path + '/attempt', headers=auth, json={}).json
            self.assertEqual(start, client.post(path + '/attempt', headers=auth, json={}).json)
            self.assertEqual(len(start['questions']), draft['count'])
            answers = []
            for question in start['questions']:
                self.assertNotIn('correct', question)
                original = next(item for item in draft['questions'] if item['prompt'] == question['prompt'])
                index = question['options'].index(original['options'][original['correct']])
                answers.append(index if expected else (index + 1) % len(question['options']))
            self.assertEqual(client.post(path + '/attempt', headers=auth, json={'answers': answers}).json['score'], expected)
            self.assertEqual(client.post(path + '/attempt', headers=auth, json={'answers': []}).json['score'], expected)
        self.assertEqual(client.get(path + '/results', headers=alex).status_code, 404)
        report = client.get(path + '/results', headers=teacher).json
        self.assertEqual({row['name']: row['score'] for row in report['attempts']}, {'Alex Student': draft['count'], 'Sam Student': 0})
        print(f"Python MP4 workflow: {len(draft['sections'])} sections, {len(draft['questions'])} draft questions, {draft['count']} per student.")

    @unittest.skipUnless(shutil.which('ffmpeg'), 'FFmpeg required')
    def test_audio_only_mp4_uses_configured_provider(self):
        client = self.app(OPENAI_API_KEY='test-key').test_client()
        auth = self.sign_in(client, 'teacher')
        with tempfile.TemporaryDirectory() as temp:
            clip = Path(temp) / 'audio.mp4'
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'sine=frequency=440', '-t', '1', '-c:a', 'aac', str(clip)], check=True)
            draft = {'summary': 'Eine Solarzelle erzeugt elektrische Energie.', 'sections': [{'title': 'Einführung', 'summary': 'Ein Beispiel.', 'excerpt': 0}],
                     'questions': [{'kind': 'true_false', 'prompt': 'Eine Solarzelle erzeugt elektrische Energie.', 'options': ['Wahr', 'Falsch'],
                                    'correct': 0, 'topic': 'Solarzelle', 'difficulty': 'foundational', 'explanation': 'Der Text beschreibt die Umwandlung.'}]}
            responses = [{'text': 'Eine Solarzelle erzeugt durch die Umwandlung von Sonnenlicht elektrische Energie.'},
                         {'status': 'completed', 'output': [{'content': [{'type': 'output_text', 'text': json.dumps(draft)}]}]}]
            transcribing, resume = Event(), Event()

            def provider_response(url, **options):
                if urlsplit(url).path == '/v1/audio/transcriptions':
                    transcribing.set()
                    if not resume.wait(5):
                        raise TimeoutError('The test did not inspect the transcription stage.')
                    return responses[0]
                return responses[1]

            with patch('backend.media.fetch_json', side_effect=provider_response) as provider:
                try:
                    response = client.post('/api/lectures?source=video&language=German&title=Audio', headers=auth,
                                           data=clip.read_bytes(), content_type='video/mp4')
                    self.assertEqual(response.status_code, 202, response.json)
                    path = '/api/lectures/' + response.json['id']
                    self.assertTrue(transcribing.wait(5), 'Transcription did not start.')
                    current = client.get(path, headers=auth).json
                    self.assertEqual((current['status'], current['processing_stage']), ('processing', 'transcribing'))
                    student = self.sign_in(client, 'student', 'Alex Student')
                    lectures = client.get('/api/lectures', headers=student).json
                    self.assertTrue(all('processing_stage' not in lecture for lecture in lectures))
                    self.assertNotIn(response.json['id'], [lecture['id'] for lecture in lectures])
                finally:
                    resume.set()
                result = self.wait_for_draft(client, path, auth)
        self.assertIsNone(result['processing_stage'])
        self.assertEqual(result['provenance'], {'source': 'speech-to-text', 'engine': 'model'})
        self.assertEqual(result['questions'][0]['options'], ['Wahr', 'Falsch'])
        self.assertEqual([urlsplit(call.args[0]).path for call in provider.call_args_list], ['/v1/audio/transcriptions', '/v1/responses'])
