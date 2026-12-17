import base64
import json
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from backend.application import create_app
from backend.canvas import CLAIM, ROLE, encode_int


class CanvasTests(unittest.TestCase):
    def test_signed_launch_claims_replay_and_course_isolation(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = 'https://lecture.example.edu'
        issuer = 'https://canvas.instructure.com'
        app = create_app(dict(DATA_DIR=temp.name, TESTING=True, PUBLIC_URL=base, CANVAS_ISSUER=issuer,
                              CANVAS_CLIENT_ID='client', CANVAS_DEPLOYMENT_ID='deployment'))
        self.addCleanup(app.extensions['lecture_jobs'].shutdown)
        browser = app.test_client()
        self.assertEqual(browser.post('/api/demo', json={'role': 'teacher'}).status_code, 404)
        config = browser.get('/lti/config.json').json
        self.assertEqual(config['target_link_uri'], base + '/lti/launch')
        self.assertEqual(config['public_jwk'], browser.get('/lti/config.json').json['public_jwk'])
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public = key.public_key().public_numbers()
        jwks = {'keys': [dict(kid='canvas', kty='RSA', n=encode_int(public.n), e=encode_int(public.e))]}

        def pack(value):
            return base64.urlsafe_b64encode(value).rstrip(b'=').decode('ascii')

        def launch(course, role, *, invalid=False):
            link = base + '/lti/launch'
            response = browser.get('/lti/login', base_url=base, query_string=dict(iss=issuer, target_link_uri=link, login_hint='hint'))
            self.assertEqual(response.status_code, 303)
            oidc = parse_qs(urlsplit(response.location).query)
            state, nonce = (oidc[key][0] for key in ('state', 'nonce'))
            now = int(time.time())
            identity = dict(iss=issuer, aud='client', sub='canvas-user', exp=now + 300, iat=now, nonce=nonce)
            identity.update({CLAIM + 'roles': [ROLE + role], CLAIM + 'context': dict(id=course, title=course),
                CLAIM + 'deployment_id': 'deployment', CLAIM + 'target_link_uri': link,
                CLAIM + 'message_type': 'LtiResourceLinkRequest', CLAIM + 'version': '1.3.0'})
            unsigned = '.'.join(pack(json.dumps(value).encode()) for value in ({'alg': 'RS256', 'kid': 'canvas'}, identity))
            signature = key.sign(unsigned.encode(), padding.PKCS1v15(), hashes.SHA256())
            data = {'state': state, 'id_token': unsigned + '.' + pack(b'X' * 256 if invalid else signature)}
            cookie_name = f'__Host-loop_{state}'
            cookie = browser.get_cookie(cookie_name, domain='lecture.example.edu').value
            response = browser.post('/lti/launch', base_url=base, data=data)
            if invalid:
                self.assertEqual(response.status_code, 401)
                return None
            self.assertEqual(response.status_code, 303, response.json)
            browser.set_cookie(cookie_name, cookie, domain='lecture.example.edu', secure=True)
            self.assertEqual(browser.post('/lti/launch', base_url=base, data=data).status_code, 401)
            return {'Authorization': 'Bearer ' + urlsplit(response.location).fragment.removeprefix('launch=')}

        with patch('backend.canvas.fetch_json', return_value=jwks):
            launch('Course A', 'Instructor', invalid=True)
            teacher_a = launch('Course A', 'Instructor')
            teacher_b = launch('Course B', 'Instructor')
            student_a = launch('Course A', 'Learner')
        write = browser.post('/api/lectures', headers=teacher_a, json={'title': 'Course A only', 'source': 'manual'})
        self.assertEqual(write.status_code, 201)
        path = '/api/lectures/' + write.json['id']
        self.assertEqual(browser.get(path, headers=teacher_a).status_code, 200)
        self.assertEqual(browser.get(path, headers=teacher_b).status_code, 404)
        self.assertEqual(browser.get(path, headers=student_a).status_code, 404)
