import json
import os
import shutil
import ssl
import subprocess
import tempfile
import unittest
import urllib.error
import urllib.request

import api
import database


class TestApi(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = database.Database(self.tmp.name + "/test.db")
        self.db.save_emotion(1, None, "радость")
        self.db.save_emotion(2, None, "печаль")
        self.token1 = self.db.get_or_create_api_token(1)
        self.server = api.start_api(self.db, "127.0.0.1", 0)
        self.port = self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def _get(self, path):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}")
        try:
            with urllib.request.urlopen(req) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read().decode("utf-8"))

    def test_root_self_description(self):
        status, body = self._get("/")
        self.assertEqual(status, 200)
        self.assertIn("data_structure", body)

    def test_health(self):
        status, body = self._get("/health")
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "ok")

    def test_unauthorized(self):
        status, _ = self._get("/responses")
        self.assertEqual(status, 401)

    def test_token_scoped_to_own_records(self):
        status, body = self._get(f"/responses?token={self.token1}")
        self.assertEqual(status, 200)
        self.assertEqual(body["count"], 1)
        self.assertEqual(body["responses"][0]["emotion"], "радость")

    def test_limit_non_numeric_returns_400(self):
        status, _ = self._get(f"/responses?token={self.token1}&limit=abc")
        self.assertEqual(status, 400)

    def test_limit_clamped_to_range(self):
        self.db.save_emotion(1, None, "спокойствие")
        _, body = self._get(f"/responses?token={self.token1}&limit=-1")
        self.assertEqual(body["count"], 1)
        _, body = self._get(f"/responses?token={self.token1}&limit=0")
        self.assertEqual(body["count"], 1)
        _, body = self._get(f"/responses?token={self.token1}&limit=1000")
        self.assertEqual(body["count"], 2)

    def test_since_with_Z_filter(self):
        self.db.save_emotion(1, None, "спокойствие")
        _, body = self._get(f"/responses?token={self.token1}&since=2030-01-01T00:00:00Z")
        self.assertEqual(body["count"], 0)
        _, body = self._get(f"/responses?token={self.token1}&since=2000-01-01T00:00:00Z")
        self.assertEqual(body["count"], 2)

    def test_invalid_since_returns_400(self):
        status, _ = self._get(f"/responses?token={self.token1}&since=not-a-date")
        self.assertEqual(status, 400)


class TestApiTls(unittest.TestCase):
    def setUp(self):
        if shutil.which("openssl") is None:
            self.skipTest("openssl not available")
        self.tmp = tempfile.TemporaryDirectory()
        self.db = database.Database(os.path.join(self.tmp.name, "test.db"))
        self.db.save_emotion(1, None, "радость")
        self.token1 = self.db.get_or_create_api_token(1)

        cert = os.path.join(self.tmp.name, "cert.pem")
        key = os.path.join(self.tmp.name, "key.pem")
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
             "-keyout", key, "-out", cert, "-days", "1",
             "-subj", "/CN=127.0.0.1",
             "-addext", "subjectAltName=IP:127.0.0.1"],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.server = api.start_api(self.db, "127.0.0.1", 0, cert, key)
        self.port = self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def _get_https(self, path):
        ctx = ssl._create_unverified_context()
        req = urllib.request.Request(f"https://127.0.0.1:{self.port}{path}")
        with urllib.request.urlopen(req, context=ctx) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_https_health(self):
        self.assertEqual(self._get_https("/health"), {"status": "ok"})

    def test_https_returns_own_records(self):
        body = self._get_https(f"/responses?token={self.token1}")
        self.assertEqual(body["count"], 1)
        self.assertEqual(body["responses"][0]["emotion"], "радость")


if __name__ == "__main__":
    unittest.main()
