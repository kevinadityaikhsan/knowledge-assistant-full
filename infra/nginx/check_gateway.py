"""Exercise the gateway against HTTP fixtures on an isolated Docker network."""

import json
import sys
import time
import unittest
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread

RELEASE = Event()
FIRST_EVENT = b"data: first\n\n"
LAST_EVENT = b"data: done\n\n"


class Upstream(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: object) -> None:
        pass

    def do_GET(self) -> None:
        if self.path == "/api/v1/stream":
            RELEASE.clear()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(FIRST_EVENT + LAST_EVENT)))
            self.end_headers()
            self.wfile.write(FIRST_EVENT)
            self.wfile.flush()
            if RELEASE.wait(10):
                self.wfile.write(LAST_EVENT)
            return
        self.reply()

    def do_POST(self) -> None:
        if self.path == "/api/v1/release":
            RELEASE.set()
        self.reply()

    def reply(self) -> None:
        size = int(self.headers.get("Content-Length", "0"))
        received = len(self.rfile.read(size))
        body = json.dumps(
            {
                "service": "api" if self.server.server_port == 8000 else "web",
                "path": self.path,
                "bytes": received,
                "headers": dict(self.headers),
            }
        ).encode()
        self.send_response(401 if self.path == "/api/v1/error" else 200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Request-ID", self.headers.get("X-Request-ID", ""))
        self.end_headers()
        self.wfile.write(body)


class GatewayCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        for _ in range(30):
            try:
                statuses = []
                for path in ("/", "/api/v1/ready"):
                    connection = HTTPConnection("nginx", 8080, timeout=2)
                    try:
                        connection.request("GET", path)
                        response = connection.getresponse()
                        statuses.append(response.status)
                        response.read()
                    finally:
                        connection.close()
                if statuses == [200, 200]:
                    return
            except OSError:
                pass
            time.sleep(1)
        raise TimeoutError("Gateway upstreams did not become ready")

    def request(self, method: str, path: str, body: bytes = b"", **headers: str) -> tuple:
        connection = HTTPConnection("nginx", 8080, timeout=5)
        self.addCleanup(connection.close)
        connection.request(method, path, body, headers)
        response = connection.getresponse()
        return response.status, response.getheaders(), json.loads(response.read())

    def test_routes_and_forwarding(self) -> None:
        for path, service in (
            ("/?q=kept", "web"),
            ("/api/copilotkit?q=kept", "web"),
            ("/api/v1/echo?q=kept", "api"),
        ):
            with self.subTest(service=service):
                status, headers, body = self.request(
                    "GET",
                    path,
                    Host="example.test:3000",
                    **{
                        "X-Forwarded-Host": "untrusted.test",
                        "X-Forwarded-Proto": "https",
                        "X-Forwarded-For": "untrusted",
                        "X-Request-ID": "untrusted",
                    },
                )
                self.assertEqual((status, body["service"], body["path"]), (200, service, path))
                forwarded = body["headers"]
                self.assertEqual(forwarded["Host"], "example.test:3000")
                self.assertEqual(forwarded["X-Forwarded-Host"], "example.test:3000")
                self.assertEqual(forwarded["X-Forwarded-Proto"], "http")
                self.assertNotEqual(forwarded["X-Forwarded-For"], "untrusted")
                ids = [value for key, value in headers if key.lower() == "x-request-id"]
                self.assertEqual(ids, [forwarded["X-Request-ID"]])
                self.assertRegex(ids[0], r"^[0-9a-f]{32}$")

    def test_stream_arrives_before_upstream_finishes(self) -> None:
        connection = HTTPConnection("nginx", 8080, timeout=5)
        self.addCleanup(connection.close)
        connection.request("GET", "/api/v1/stream")
        response = connection.getresponse()
        self.assertEqual(response.getheader("Content-Type"), "text/event-stream")
        self.assertEqual(response.read(len(FIRST_EVENT)), FIRST_EVENT)
        self.request("POST", "/api/v1/release")
        self.assertEqual(response.read(), LAST_EVENT)

    def test_upload_and_request_limit(self) -> None:
        status, _, body = self.request("POST", "/api/v1/upload", b"x" * (20 * 1024 * 1024))
        self.assertEqual((status, body["bytes"]), (200, 20 * 1024 * 1024))
        connection = HTTPConnection("nginx", 8080, timeout=5)
        self.addCleanup(connection.close)
        connection.putrequest("POST", "/api/v1/upload")
        connection.putheader("Content-Length", str(21 * 1024 * 1024 + 1))
        connection.endheaders()
        response = connection.getresponse()
        self.assertEqual(response.status, 413)
        self.assertEqual(json.loads(response.read())["error"]["code"], "FILE_TOO_LARGE")

    def test_an_oversized_chat_request_gets_the_json_error(self) -> None:
        connection = HTTPConnection("nginx", 8080, timeout=5)
        self.addCleanup(connection.close)
        connection.putrequest("POST", "/api/copilotkit")
        connection.putheader("Content-Length", str(21 * 1024 * 1024 + 1))
        connection.endheaders()
        response = connection.getresponse()
        self.assertEqual(response.status, 413)
        self.assertEqual(response.getheader("Content-Type"), "application/json")
        self.assertEqual(json.loads(response.read())["error"]["code"], "BAD_REQUEST")

    def test_upstream_error_is_preserved(self) -> None:
        status, _, body = self.request("GET", "/api/v1/error")
        self.assertEqual((status, body["service"]), (401, "api"))

    def test_sensitive_url(self) -> None:
        status, _, _ = self.request(
            "GET", "/api/v1/files/sensitive-file-token?private=secret-query"
        )
        self.assertEqual(status, 200)


if __name__ == "__main__":
    if sys.argv[-1] == "serve":
        Thread(
            target=ThreadingHTTPServer(("0.0.0.0", 3000), Upstream).serve_forever,
            daemon=True,
        ).start()
        ThreadingHTTPServer(("0.0.0.0", 8000), Upstream).serve_forever()
    else:
        unittest.main()
