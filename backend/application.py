import json
import logging
import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from flask import Flask, abort, g, jsonify, request, send_from_directory
from werkzeug.exceptions import HTTPException

from .assessment import create_booklet, valid_text, validate_draft
from .canvas import register_canvas
from .media import DraftService, ProcessingError
from .storage import database, date, digest, encode, initialize, issue_session, now_ms


ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / 'frontend'
STUDENTS = ['Alex Student', 'Sam Student', 'Robin Student']
VIDEO_LIMIT = 250 * 1024 * 1024
logger = logging.getLogger(__name__)


def read_json():
    request.max_content_length = 600_000
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400, 'Invalid request data.')
    return data


def create_app(overrides=None):
    app = Flask(__name__, static_folder=None)
    app.config.update(DATA_DIR=ROOT / 'data', PUBLIC_URL='', BIND_HOST='127.0.0.1', FFMPEG='ffmpeg',
                      OPENAI_BASE_URL='https://api.openai.com/v1', OPENAI_TEXT_MODEL='gpt-4.1-mini',
                      OPENAI_TRANSCRIPTION_MODEL='gpt-transcribe', WHISPER_MODEL='small',
                      CANVAS_ISSUER='https://canvas.instructure.com',
                      CANVAS_AUTH_URL='https://sso.canvaslms.com/api/lti/authorize_redirect',
                      CANVAS_JWKS_URL='https://sso.canvaslms.com/api/lti/security/jwks',
                      MAX_CONTENT_LENGTH=VIDEO_LIMIT)
    keys = ('DATA_DIR PUBLIC_URL BIND_HOST FFMPEG OPENAI_BASE_URL OPENAI_TEXT_MODEL OPENAI_API_KEY '
            'OPENAI_TRANSCRIPTION_MODEL WHISPER_CLI WHISPER_PYTHON WHISPER_MODEL CANVAS_ISSUER CANVAS_CLIENT_ID '
            'CANVAS_DEPLOYMENT_ID CANVAS_AUTH_URL CANVAS_JWKS_URL').split()
    app.config.update({name: os.environ[name] for name in keys if os.environ.get(name)})
    if overrides:
        app.config.update(overrides)
    public = app.config['PUBLIC_URL']
    if public:
        parsed = urlsplit(public)
        if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.path not in ('', '/') or parsed.query or parsed.fragment:
            raise ValueError('PUBLIC_URL must be a public HTTPS origin.')
        public = f'{parsed.scheme}://{parsed.netloc}'
    app.config['PUBLIC_URL'] = public
    app.config['DEMO'] = demo = not public
    data = Path(app.config['DATA_DIR']).resolve()
    media, db_path = data / 'media', data / 'lectureloop.sqlite'
    initialize(db_path, media, demo)
    service = DraftService(app.config)
    executor = ThreadPoolExecutor(max_workers=3, thread_name_prefix='lecture')
    app.extensions['lecture_jobs'] = executor
    register_canvas(app, db_path)

    @app.before_request
    def identify():
        if not request.path.startswith('/api/'):
            return
        origin = request.headers.get('Origin')
        if request.method not in ('GET', 'HEAD', 'OPTIONS') and origin and origin != (public or request.host_url.rstrip('/')):
            abort(403, 'Invalid request origin.')
        token = re.fullmatch(r'Bearer ([a-f0-9]{64})', request.headers.get('Authorization', ''))
        with database(db_path) as db:
            row = db.execute('SELECT identity FROM sessions WHERE id=? AND expires>?', (digest(token[1]), now_ms())).fetchone() if token else None
        g.user = json.loads(row['identity']) if row else None
        if request.path not in ('/api/session', '/api/demo') and not g.user:
            abort(401, 'Your session expired. Open LectureLoop again.')

    @app.after_request
    def response_headers(response):
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['Content-Security-Policy'] = "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; object-src 'none'; form-action 'self'"
        return response

    @app.errorhandler(HTTPException)
    def http_error(error):
        return jsonify(error=error.description), error.code

    @app.get('/')
    def home():
        return send_from_directory(FRONTEND, 'index.html')

    @app.get('/<filename>')
    def asset(filename):
        if filename not in ('app.js', 'style.css', 'assessment.mjs'):
            abort(404)
        kind = 'text/css' if filename.endswith('.css') else 'text/javascript'
        return send_from_directory(FRONTEND, filename, mimetype=kind)

    @app.get('/api/session')
    def session():
        identity = {key: g.user[key] for key in ('role', 'name', 'courseName')} if g.user else None
        return jsonify(demo=demo, draftEngine=service.engine, speechEnabled=service.speech, user=identity,
                       sampleStudents=STUDENTS if demo else [])

    @app.post('/api/demo')
    def demo_login():
        if not demo:
            abort(404)
        body = read_json()
        role, student = body.get('role'), body.get('student')
        if role != 'teacher' and (role != 'student' or student not in STUDENTS):
            abort(400, 'Choose a demo identity.')
        teacher = role == 'teacher'
        identity = dict(role=role, course='demo', courseName='Environmental Systems',
                        user='professor' if teacher else digest(student), name='Prof. Weber' if teacher else student)
        with database(db_path, write=True) as db:
            token = issue_session(db, identity)
        return jsonify(token=token)

    @app.get('/api/lectures')
    def list_lectures():
        teacher = g.user['role'] == 'teacher'
        with database(db_path) as db:
            rows = db.execute('''SELECT id,title,summary,sections,count,status,created,error,processing_stage,
                (SELECT COUNT(*) FROM attempts a WHERE a.lecture=l.id AND submitted IS NOT NULL) AS submissions,
                (SELECT AVG(score) FROM attempts a WHERE a.lecture=l.id) AS average,
                (SELECT submitted FROM attempts a WHERE a.lecture=l.id AND a.student=?) AS submitted
                FROM lectures l WHERE course=? AND (? OR status='published') ORDER BY created DESC,rowid ASC''',
                (g.user['user'], g.user['course'], int(teacher))).fetchall()
        if teacher:
            return jsonify([dict(row) for row in rows])
        visible = ('id', 'title', 'summary', 'count', 'status', 'created', 'submitted')
        return jsonify([{**{key: row[key] for key in visible}, 'sections': json.loads(row['sections'])} for row in rows])

    def lecture(db, lecture_id, role):
        if g.user['role'] != role:
            abort(404, 'This action is unavailable for your role.')
        row = db.execute('SELECT * FROM lectures WHERE id=? AND course=?', (lecture_id, g.user['course'])).fetchone()
        if not row or (role == 'student' and row['status'] != 'published'):
            abort(404, 'Lecture not found.')
        return row

    def process(lecture_id, title, language, text, folder):
        def update_stage(stage):
            with database(db_path, write=True) as db:
                db.execute("UPDATE lectures SET processing_stage=? WHERE id=? AND status='processing'",
                           (stage, lecture_id))

        try:
            excerpts, source = service.lecture_source(folder, language, text, update_stage)
            update_stage('drafting')
            draft = service.generate(excerpts, language)
            questions = len(draft['questions'])
            recommended = (questions + 1) // 2 if service.engine == 'extractive' and questions > 2 else questions
            draft = validate_draft(dict(draft, title=title, count=max(1, min(10, recommended))), questions > 0)
            with database(db_path, write=True) as db:
                db.execute("UPDATE lectures SET summary=?,sections=?,questions=?,count=?,provenance=?,status='draft',processing_stage=NULL WHERE id=?",
                           (draft['summary'], encode(draft['sections']), encode(draft['questions']), draft['count'],
                            encode(dict(source=source, engine=service.engine)), lecture_id))
        except (ProcessingError, HTTPException, subprocess.TimeoutExpired) as exc:
            message = ('Processing timed out. Try a shorter recording.' if isinstance(exc, subprocess.TimeoutExpired)
                       else exc.description if isinstance(exc, HTTPException) else str(exc))
            mark_failed(lecture_id, message)
        except Exception:
            logger.exception('Lecture %s processing failed', lecture_id)
            mark_failed(lecture_id, 'Processing failed. Check the video, transcript or configured provider and retry.')
        finally:
            if folder:
                shutil.rmtree(folder, ignore_errors=True)

    def mark_failed(lecture_id, message):
        with database(db_path, write=True) as db:
            db.execute("UPDATE lectures SET status='failed',error=?,processing_stage=NULL WHERE id=?", (message[:350], lecture_id))

    @app.post('/api/lectures')
    @app.post('/api/lectures/<lecture_id>/generate')
    @app.post('/api/lectures/<lecture_id>/upload')
    def create_lecture(lecture_id=None):
        if g.user['role'] != 'teacher':
            abort(404, 'This action is unavailable for your role.')
        video = request.path.endswith('/upload') or (lecture_id is None and request.args.get('source') == 'video')
        body = request.args if video else read_json()
        title, language, text = (body.get(key) for key in ('title', 'language', 'text'))
        if not valid_text(title, 150):
            abort(400, 'Enter a lecture title up to 150 characters.')
        title = title.strip()
        new = lecture_id is None
        lecture_id = lecture_id or str(uuid4())
        manual = new and not video and body.get('source') == 'manual'
        if not manual and language not in ('German', 'English'):
            abort(400, 'Choose German or English.')
        if not manual and not video and (not isinstance(text, str) or not 40 <= len(text.strip()) <= 120_000 or len(text) > 120_000):
            abort(400, 'Enter a transcript between 40 and 120,000 characters.')
        if video and request.mimetype != 'video/mp4':
            abort(415, 'Choose an MP4 video.')
        if video and (request.content_length or 0) > VIDEO_LIMIT:
            abort(413, 'Videos can be up to 250 MB.')
        stage = 'receiving' if video else None if manual else 'queued'
        with database(db_path, write=True) as db:
            if not new and lecture(db, lecture_id, 'teacher')['status'] not in ('draft', 'failed'):
                abort(409, 'This lecture cannot be regenerated.')
            if not manual and db.execute("SELECT COUNT(*) FROM lectures WHERE status='processing'").fetchone()[0] >= 3:
                abort(429, 'Three lectures are already processing. Wait for one to finish and retry.')
            if new:
                db.execute('INSERT INTO lectures (id,course,title,status,created,processing_stage) VALUES (?,?,?,?,?,?)',
                           (lecture_id, g.user['course'], title, 'draft' if manual else 'processing', date(), stage))
            else:
                db.execute("UPDATE lectures SET title=?,status='processing',error=NULL,processing_stage=? WHERE id=?",
                           (title, stage, lecture_id))
        if manual:
            return jsonify(id=lecture_id), 201
        folder = media / f'lecture-{uuid4()}' if video else None
        if folder:
            try:
                folder.mkdir()
                with (folder / 'lecture.mp4').open('xb') as output:
                    shutil.copyfileobj(request.stream, output, length=1024 * 1024)
                    if output.tell() == 0:
                        abort(400, 'Choose a video that contains data.')
            except Exception as exc:
                shutil.rmtree(folder, ignore_errors=True)
                mark_failed(lecture_id, exc.description if isinstance(exc, HTTPException) else 'Upload interrupted. Retry from the lecture editor.')
                raise
        executor.submit(process, lecture_id, title, language, text, folder)
        return jsonify(id=lecture_id), 202

    @app.get('/api/lectures/<lecture_id>')
    def get_lecture(lecture_id):
        with database(db_path) as db:
            result = dict(lecture(db, lecture_id, 'teacher'))
        for field in ('questions', 'sections', 'provenance'):
            result[field] = json.loads(result[field]) if result[field] else None
        return jsonify(result)

    @app.put('/api/lectures/<lecture_id>')
    def update_lecture(lecture_id):
        body = read_json()
        status = body.get('status')
        with database(db_path, write=True) as db:
            row = lecture(db, lecture_id, 'teacher')
            if row['status'] not in ('draft', 'failed') or status not in ('draft', 'published'):
                abort(409, 'This lecture cannot be edited.')
            draft = validate_draft(body, status == 'published')
            db.execute('UPDATE lectures SET title=?,summary=?,sections=?,questions=?,count=?,status=?,error=NULL WHERE id=?',
                       (draft['title'], draft['summary'], encode(draft['sections']), encode(draft['questions']), draft['count'], status, lecture_id))
        return jsonify(id=lecture_id)

    @app.delete('/api/lectures/<lecture_id>')
    def delete_lecture(lecture_id):
        if g.user['role'] != 'teacher':
            abort(404, 'This action is unavailable for your role.')
        with database(db_path, write=True) as db:
            row = lecture(db, lecture_id, 'teacher')
            if row['status'] not in ('draft', 'failed'):
                abort(409, 'Only unpublished drafts can be deleted.')
            db.execute('DELETE FROM attempts WHERE lecture=?', (lecture_id,))
            db.execute('DELETE FROM lectures WHERE id=? AND course=?', (lecture_id, g.user['course']))
        return jsonify(id=lecture_id, deleted=True)

    @app.get('/api/lectures/<lecture_id>/results')
    def results(lecture_id):
        with database(db_path) as db:
            row = lecture(db, lecture_id, 'teacher')
            items = db.execute('SELECT name,score,submitted FROM attempts WHERE lecture=? AND submitted IS NOT NULL ORDER BY submitted DESC,name',
                               (lecture_id,)).fetchall()
        return jsonify(title=row['title'], count=row['count'], attempts=[dict(item) for item in items])

    @app.post('/api/lectures/<lecture_id>/attempt')
    def submit_or_start(lecture_id):
        body = read_json()
        student = g.user['user']
        with database(db_path, write=True) as db:
            row = lecture(db, lecture_id, 'student')
            attempt = db.execute('SELECT * FROM attempts WHERE lecture=? AND student=?', (lecture_id, student)).fetchone()
            if attempt and attempt['submitted']:
                return jsonify(score=attempt['score'], submitted=attempt['submitted'], count=row['count'])
            if not attempt and 'answers' in body:
                abort(409, 'Start the quiz before submitting.')
            if attempt:
                booklet = json.loads(attempt['booklet'])
            else:
                booklet = create_booklet(json.loads(row['questions']), row['count'])
                db.execute('INSERT INTO attempts (lecture,student,name,booklet) VALUES (?,?,?,?)',
                           (lecture_id, student, g.user['name'], encode(booklet)))
            if 'answers' not in body:
                return jsonify(title=row['title'], questions=[dict(prompt=item['prompt'], options=item['options']) for item in booklet])
            answers = body['answers']
            if (not isinstance(answers, list) or len(answers) != len(booklet)
                    or any(type(value) is not int or not 0 <= value < len(item['options']) for value, item in zip(answers, booklet))):
                abort(400, 'Choose an available answer for every question before submitting.')
            score = sum(answer == item['correct'] for answer, item in zip(answers, booklet))
            submitted = date()
            db.execute('UPDATE attempts SET score=?,submitted=?,name=? WHERE lecture=? AND student=?',
                       (score, submitted, g.user['name'], lecture_id, student))
        return jsonify(score=score, submitted=submitted, count=row['count'])

    return app
