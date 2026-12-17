import hashlib
import json
import re
import shutil
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from secrets import token_hex


def now_ms():
    return int(time.time() * 1000)


def date():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


@contextmanager
def database(path, *, write=False):
    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA foreign_keys = ON')
    try:
        with connection:
            if write:
                connection.execute('BEGIN IMMEDIATE')
            yield connection
    finally:
        connection.close()


def issue_session(db, identity):
    token = token_hex(32)
    now = now_ms()
    db.execute('DELETE FROM sessions WHERE expires < ?', (now,))
    db.execute('INSERT INTO sessions VALUES (?,?,?)', (digest(token), encode(identity), now + 28_800_000))
    return token


def initialize(path, media, demo):
    media.mkdir(parents=True, exist_ok=True)
    for entry in media.iterdir():
        if entry.is_dir() and not entry.is_symlink() and re.fullmatch(r'lecture-[a-f0-9-]{36}', entry.name):
            shutil.rmtree(entry)
    with database(path) as db:
        db.executescript('''
            PRAGMA journal_mode = WAL;
            CREATE TABLE IF NOT EXISTS lectures (
                id TEXT PRIMARY KEY, course TEXT NOT NULL, title TEXT NOT NULL, summary TEXT NOT NULL DEFAULT '',
                questions TEXT NOT NULL DEFAULT '[]', count INTEGER NOT NULL DEFAULT 4, status TEXT NOT NULL,
                error TEXT, created TEXT NOT NULL, sections TEXT NOT NULL DEFAULT '[]', provenance TEXT,
                processing_stage TEXT
            );
            CREATE TABLE IF NOT EXISTS attempts (
                lecture TEXT NOT NULL REFERENCES lectures(id), student TEXT NOT NULL, name TEXT NOT NULL,
                booklet TEXT NOT NULL, score INTEGER, submitted TEXT, PRIMARY KEY (lecture,student)
            );
            CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, identity TEXT NOT NULL, expires INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS lti_state (state TEXT PRIMARY KEY, nonce TEXT NOT NULL, browser TEXT NOT NULL, expires INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS course_lectures ON lectures (course,created);
        ''')
    with database(path, write=True) as db:
        columns = {row['name'] for row in db.execute('PRAGMA table_info(lectures)')}
        if 'sections' not in columns:
            db.execute("ALTER TABLE lectures ADD COLUMN sections TEXT NOT NULL DEFAULT '[]'")
        if 'provenance' not in columns:
            db.execute('ALTER TABLE lectures ADD COLUMN provenance TEXT')
        if 'processing_stage' not in columns:
            db.execute("ALTER TABLE lectures ADD COLUMN processing_stage TEXT")
        db.execute("UPDATE lectures SET status='failed',error=?,processing_stage=NULL WHERE status='processing'",
                   ('Processing was interrupted. Retry from the lecture editor.',))
        if demo:
            seed_demo(db)


def seed_demo(db):
    fixtures = json.loads(Path(__file__).with_name('demo_data.json').read_text(encoding='utf-8'))
    for lecture_id, item in [('sample-climate', fixtures['demoQuiz']), ('sample-radiation', fixtures['reviewDemo'])]:
        added = db.execute('''INSERT OR IGNORE INTO lectures
            (id,course,title,summary,sections,questions,count,status,created) VALUES (?,'demo',?,?,?,?,4,'published',?)''',
            (lecture_id, item['title'], item['summary'], encode(item.get('sections', [])), encode(item['questions']), date()))
        if added.rowcount and lecture_id == 'sample-climate':
            for name, score in [('Alex Student', 4), ('Sam Student', 3), ('Robin Student', 4)]:
                db.execute("INSERT INTO attempts VALUES (?,?,?,'[]',?,?)", (lecture_id, digest(name), name, score, date()))
    db.execute('''INSERT OR IGNORE INTO lectures (id,course,title,status,created)
        VALUES ('sample-energy','demo','Energy balance and surface albedo','draft',?)''', (date(),))
