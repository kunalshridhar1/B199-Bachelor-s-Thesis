import base64
import binascii
import hmac
import json
import math
import re
import threading
import time
from secrets import token_hex
from urllib.error import URLError
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from flask import abort, jsonify, redirect, request

from .media import fetch_json
from .storage import database, digest, encode, issue_session, now_ms


CLAIM = 'https://purl.imsglobal.org/spec/lti/claim/'
ROLE = 'http://purl.imsglobal.org/vocab/lis/v2/membership#'


def decode64(value):
    return base64.b64decode(value + '=' * (-len(value) % 4), altchars=b'-_', validate=True)


def encode_int(value):
    data = value.to_bytes((value.bit_length() + 7) // 8, 'big')
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def number(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


class SigningKeys:
    def __init__(self, url):
        self.url = url
        self.keys = []
        self.fetched_at = None
        self.lock = threading.Lock()

    def verify(self, token):
        try:
            header, payload, signature = token.split('.')
            meta, identity = json.loads(decode64(header)), json.loads(decode64(payload))
            if not isinstance(meta, dict) or meta.get('alg') != 'RS256' or not isinstance(meta.get('kid'), str) or not isinstance(identity, dict):
                raise ValueError('Invalid launch claims')
        except (AttributeError, ValueError, TypeError, binascii.Error):
            abort(401, 'Invalid Canvas launch token.')
        kid = meta['kid']
        with self.lock:
            key = next((item for item in self.keys if item.get('kid') == kid), None)
            age = time.monotonic() - self.fetched_at if self.fetched_at is not None else math.inf
            if age > 300 or (key is None and age > 30):
                try:
                    result = fetch_json(self.url, timeout=10)
                    keys = result['keys']
                    if not isinstance(keys, list):
                        raise ValueError('Invalid signing keys')
                except (URLError, TimeoutError, KeyError, TypeError, ValueError):
                    abort(502, 'Canvas signing keys are unavailable.')
                self.keys = [item for item in keys if isinstance(item, dict) and item.get('kty') == 'RSA']
                self.fetched_at = time.monotonic()
                key = next((item for item in self.keys if item.get('kid') == kid), None)
        if key is None:
            abort(401, 'Unknown Canvas signing key.')
        try:
            modulus, exponent = (int.from_bytes(decode64(key[field]), 'big') for field in ('n', 'e'))
            if modulus.bit_length() < 2048:
                raise ValueError('Unexpected signing key')
            verifier = rsa.RSAPublicNumbers(exponent, modulus).public_key()
            verifier.verify(decode64(signature), f'{header}.{payload}'.encode('ascii'), padding.PKCS1v15(), hashes.SHA256())
        except (KeyError, TypeError, ValueError, InvalidSignature, binascii.Error):
            abort(401, 'Canvas launch signature could not be verified.')
        return identity


def register_canvas(app, path):
    config = app.config
    base = config['PUBLIC_URL']
    client, deployment = config.get('CANVAS_CLIENT_ID'), config.get('CANVAS_DEPLOYMENT_ID')
    issuer, authorization, jwks = (config[key] for key in ('CANVAS_ISSUER', 'CANVAS_AUTH_URL', 'CANVAS_JWKS_URL'))
    if base and any(urlsplit(value).scheme != 'https' or not urlsplit(value).hostname or urlsplit(value).username
                    for value in (issuer, authorization, jwks)):
        raise ValueError('Canvas issuer, authorization and signing key endpoints must use HTTPS.')
    launch_url = f'{base}/lti/launch'
    signing = SigningKeys(jwks)

    def configured():
        if not all((base, client, deployment)):
            abort(503, 'The Canvas registration is incomplete.')

    @app.get('/lti/config.json')
    def canvas_config():
        if not base:
            abort(503, 'Set the public HTTPS URL to enable Canvas registration.')
        with database(path, write=True) as db:
            stored = db.execute("SELECT value FROM settings WHERE name='canvas_public_key'").fetchone()
            if stored:
                key = json.loads(stored['value'])
            else:
                pair = rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key().public_numbers()
                key = dict(kty='RSA', alg='RS256', use='sig', kid=token_hex(32), n=encode_int(pair.n), e=encode_int(pair.e))
                db.execute('INSERT INTO settings VALUES (?,?)', ('canvas_public_key', encode(key)))
        return jsonify(title='LectureLoop', description='Lecture summaries, randomized quizzes and results',
                       oidc_initiation_url=f'{base}/lti/login', target_link_uri=launch_url, redirect_uris=[launch_url], public_jwk=key, scopes=[],
                       extensions=[dict(platform='canvas.instructure.com', domain=urlsplit(base).hostname, privacy_level='name_only',
                           settings=dict(text='LectureLoop', placements=[dict(placement='course_navigation', message_type='LtiResourceLinkRequest',
                               text='LectureLoop', target_link_uri=launch_url, windowTarget='_blank', enabled=True)]))])

    @app.route('/lti/login', methods=['GET', 'POST'])
    def canvas_login():
        configured()
        request.max_content_length = 32_768
        params = request.form if request.method == 'POST' else request.args
        hint = params.get('login_hint')
        if (not hint or params.get('iss') != issuer or params.get('target_link_uri') != launch_url
                or params.get('client_id') not in (None, '', client) or params.get('lti_deployment_id') not in (None, '', deployment)):
            abort(400, 'Unknown Canvas issuer, client, deployment or launch URL.')
        state, nonce, browser = (token_hex(32) for _ in range(3))
        now = now_ms()
        with database(path, write=True) as db:
            db.execute('DELETE FROM lti_state WHERE expires < ?', (now,))
            db.execute('INSERT INTO lti_state VALUES (?,?,?,?)', (state, nonce, digest(browser), now + 300_000))
        location = urlsplit(authorization)
        query = dict(parse_qsl(location.query))
        query.update(scope='openid', response_type='id_token', response_mode='form_post', prompt='none', client_id=client,
                     redirect_uri=launch_url, login_hint=hint, state=state, nonce=nonce)
        if params.get('lti_message_hint'):
            query['lti_message_hint'] = params['lti_message_hint']
        result = redirect(urlunsplit(location._replace(query=urlencode(query))), 303)
        result.set_cookie(f'__Host-loop_{state}', browser, max_age=300, secure=True, httponly=True, samesite='None', path='/')
        return result

    @app.post('/lti/launch')
    def canvas_launch():
        configured()
        request.max_content_length = 32_768
        state = request.form.get('state', '')
        if not re.fullmatch(r'[a-f0-9]{64}', state):
            abort(401, 'Invalid Canvas launch state.')
        cookie_name = f'__Host-loop_{state}'
        browser = request.cookies.get(cookie_name)
        with database(path) as db:
            saved = db.execute('SELECT * FROM lti_state WHERE state=?', (state,)).fetchone()
        if not browser or not saved or saved['expires'] < now_ms() or not hmac.compare_digest(saved['browser'], digest(browser)):
            abort(401, 'Canvas launch expired. Open LectureLoop again from Canvas.')
        identity = signing.verify(request.form.get('id_token'))
        now = time.time()
        aud, exp, iat = (identity.get(key) for key in ('aud', 'exp', 'iat'))
        audience = aud if isinstance(aud, list) else [aud]
        if (client not in audience or ((len(audience) > 1 or 'azp' in identity) and identity.get('azp') != client)
                or identity.get('iss') != issuer or identity.get('nonce') != saved['nonce']
                or not number(exp) or exp <= now or not number(iat) or not now - 600 <= iat <= now + 60
                or ('nbf' in identity and (not number(identity['nbf']) or identity['nbf'] > now + 60))
                or identity.get(CLAIM + 'deployment_id') != deployment or identity.get(CLAIM + 'target_link_uri') != launch_url
                or identity.get(CLAIM + 'message_type') != 'LtiResourceLinkRequest' or identity.get(CLAIM + 'version') != '1.3.0'):
            abort(401, 'Canvas launch claims could not be verified.')
        context, roles, subject = identity.get(CLAIM + 'context'), identity.get(CLAIM + 'roles'), identity.get('sub')
        if (not isinstance(context, dict) or not isinstance(context.get('id'), str) or not context['id']
                or not isinstance(subject, str) or not subject or not isinstance(roles, list)):
            abort(403, 'Launch from a Canvas course as an instructor or enrolled learner.')
        role = 'teacher' if ROLE + 'Instructor' in roles else 'student' if ROLE + 'Learner' in roles else None
        if role is None:
            abort(403, 'Launch from a Canvas course as an instructor or enrolled learner.')
        user = digest(encode([issuer, client, deployment, subject]))
        course = digest(encode([issuer, client, deployment, context['id']]))
        name, title = identity.get('name'), context.get('title')
        with database(path, write=True) as db:
            if not db.execute('DELETE FROM lti_state WHERE state=? AND expires>=?', (state, now_ms())).rowcount:
                abort(401, 'This Canvas launch has already been used.')
            session = issue_session(db, dict(user=user, course=course, role=role,
                name=name[:160] if isinstance(name, str) and name else f'Learner {user[:8]}',
                courseName=title[:160] if isinstance(title, str) and title else 'Canvas course'))
        response = redirect(f'/#launch={session}', 303)
        response.delete_cookie(cookie_name, path='/', secure=True, httponly=True, samesite='None')
        return response
