"""Real TLS HTTP and MQTT carrier regressions against an r8-shaped Noise peer."""
from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import queue
import ssl
import threading
import time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from hivemind_bus_client.noise import NoiseTransport, build_prologue, canonical_json, noise_protocol_name, start_noise_handshake

from thalovant import ThalovantIdentity, ThalovantConnectionError, ThalovantTimeoutError
from thalovant.transport import HiveMindHTTPTransport, HiveMindMQTTTransport, HiveMindWSSTransport

PASSWORD = "synthetic-conformance-password"


def identity(endpoint="https://localhost:443"):
    parsed = urlparse(endpoint)
    return ThalovantIdentity.from_mapping({
        "access_key": "synthetic-access", "password": PASSWORD, "site_id": "conformance",
        "default_master": f"https://{parsed.hostname}", "default_port": parsed.port,
        "mqtt": {"endpoint": "mqtts://broker.test:8883", "username": "synthetic-mqtt", "password": "synthetic-broker-password",
                 "tls": True, "topic_prefix": "hivemind/test/client"},
    })


class Peer:
    def __init__(self, root, send):
        self.root, self.send = root, send
        self.pin = None
        self.patterns = []
        self.received = []
        self.session = None
        self.hello = {"node_id": "conformance-node", "pubkey": "", "site_id": "hub"}
        self.offer = {"max_protocol_version": 3, "binarize": False, "encodings": ["JSON-HEX"], "ciphers": ["AES-GCM"],
                      "noise": {"patterns": ["KKpsk0", "XXpsk2"], "suites": ["25519_ChaChaPoly_SHA256", "25519_AESGCM_SHA256"]}}

    def start(self):
        self.session = None
        self.hs = None
        for kind, payload in (("hello", self.hello), ("shake", self.offer)):
            self.send(json.dumps({"msg_type": kind, "payload": payload}))

    def receive(self, raw):
        if self.session is not None:
            assert isinstance(raw, bytes), "application traffic must be encrypted binary"
            plain = self.session.decrypt_frame(raw)
            if plain is None:
                return
            message = json.loads(plain)
            self.received.append(message)
            if message["msg_type"] == "bus":
                payload = message["payload"]
                self.session.send_message(json.dumps({"msg_type": "bus", "payload": {
                    "type": "speak", "data": {"utterance": "reply", "large": payload["data"].get("large", "")},
                    "context": payload["context"]}}), self.send)
            return
        message = json.loads(raw)
        if message["msg_type"] == "hello":
            self.start()
            return
        assert message["msg_type"] == "shake"
        params = message["payload"]["noise"]
        if "pattern" in params:
            self.patterns.append(params["pattern"])
            name = noise_protocol_name(params["pattern"], params["suite"])
            self.hs = start_noise_handshake(False, params["pattern"], params["suite"], PASSWORD, self.hello["node_id"],
                    build_prologue(self.hello, self.offer, name), key_path=str(self.root / "server.key"), remote_pubkey=self.pin)
            self.hs.read_message(bytes.fromhex(params["msg"]))
            response = self.hs.write_message(canonical_json({"binarize": False}))
            self.send(json.dumps({"msg_type": "shake", "payload": {"noise": {"msg": response.hex()}}}))
        else:
            self.hs.read_message(bytes.fromhex(params["msg"]))
        if self.hs.handshake_finished:
            self.session = NoiseTransport(self.hs)
            self.pin = self.session.remote_static_key


@pytest.fixture
def http_peer(tmp_path, monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=1))
            .not_valid_after(now + timedelta(days=1)).add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), True).sign(key, hashes.SHA256()))
    cert_path, key_path = tmp_path / "cert.pem", tmp_path / "tls.key"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", str(cert_path))
    clear, binary = queue.Queue(), queue.Queue()
    def send(raw):
        (binary if isinstance(raw, bytes) else clear).put(base64.b64encode(raw).decode() if isinstance(raw, bytes) else raw)
    peer = Peer(tmp_path, send)
    peer.error = False
    peer.admitted = False
    peer.fail_poll = False
    peer.cookies = 0
    peer.connects = 0
    peer.disconnects = 0
    peer.disconnect_response = {"status": "Disconnected"}
    peer.disconnect_status = 200
    def drain(q):
        output = []
        while not q.empty():
            output.append(q.get_nowait())
        return output
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_): pass
        def do_GET(self): self.handle_request()
        def do_POST(self): self.handle_request()
        def handle_request(self):
            path = urlparse(self.path).path
            cookie = None
            status = 200
            try:
                if path == "/connect":
                    peer.connects += 1
                    if not peer.admitted and not peer.error:
                        drain(clear); drain(binary); peer.start()
                        peer.admitted = True
                    cookie = "hivemind_http_replica=one; Secure; HttpOnly; Path=/"
                    body = {"error": "denied"} if peer.error else {"status": "Connected"}
                    if getattr(peer, "connect_gate", None) is not None:
                        peer.connect_entered.set()
                        assert peer.connect_gate.wait(5)
                else:
                    assert self.headers.get("Cookie") == "hivemind_http_replica=one"
                    peer.cookies += 1
                    if path == "/get_messages":
                        body = {"error": "transient poll failure"} if peer.fail_poll else {"messages": drain(clear)}
                        peer.fail_poll = False
                    elif path == "/get_binary_messages": body = {"b64_messages": drain(binary)}
                    elif path == "/disconnect":
                        peer.disconnects += 1
                        if getattr(peer, "disconnect_gate", None) is not None:
                            peer.disconnect_entered.set()
                            assert peer.disconnect_gate.wait(5)
                        body, status = peer.disconnect_response, peer.disconnect_status
                        if status == 200 and body == {"status": "Disconnected"}:
                            peer.admitted = False
                    else:
                        assert path == "/send_message"
                        form = parse_qs(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode())
                        raw = form["message"][0]
                        if form.get("binary") == ["1"]: raw = base64.b64decode(raw, validate=True)
                        peer.receive(raw)
                        body = {"status": "message sent"}
            except Exception as exc:
                body = {"error": type(exc).__name__}
            encoded = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(status)
            if cookie: self.send_header("Set-Cookie", cookie)
            self.send_header("Content-Length", str(len(encoded))); self.end_headers(); self.wfile.write(encoded)
    server = ThreadingHTTPServer(("localhost", 0), Handler)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cert_path, key_path)
    server.socket = ctx.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    yield peer, f"https://localhost:{server.server_port}"
    server.shutdown(); server.server_close(); thread.join(timeout=2)


def test_https_noise_cookie_encrypted_chunked_reply_and_same_object_reconnect(http_peer, tmp_path):
    peer, endpoint = http_peer
    transport = HiveMindHTTPTransport(identity(endpoint), useragent="conformance", noise_state_dir=str(tmp_path / "client"), handshake_poll_interval=0.01)
    try:
        for attempt in range(2):
            transport.connect()
            assert transport.healthcheck().ok
            replies = []
            transport.on_mycroft("speak", replies.append)
            with ThreadPoolExecutor(max_workers=3) as pool:
                list(pool.map(lambda n, attempt=attempt: transport.emit_event("ovos.intent.list", {"large": "x" * 140000}, {"request_id": f"{attempt}-{n}"}), range(3)))
            deadline = time.monotonic() + 4
            while len(replies) < 3 and time.monotonic() < deadline: time.sleep(0.01)
            assert sorted(reply.context["request_id"] for reply in replies) == [f"{attempt}-{n}" for n in range(3)]
            assert all(len(reply.data["large"]) == 140000 for reply in replies)
            transport.disconnect()
            assert not transport.healthcheck().handshake_complete
        assert peer.patterns == ["XXpsk2", "KKpsk0"]
        assert peer.cookies > 10
    finally: transport.disconnect()


def test_https_handshake_deadline_preserves_timeout_and_releases_admission(http_peer, tmp_path, monkeypatch):
    peer, endpoint = http_peer
    # Admit the connection but withhold HELLO/offer, exercising the actual HTTPS
    # polling deadline and its disconnect cleanup without replacing the client.
    original_start = peer.start
    monkeypatch.setattr(peer, "start", lambda: None)
    transport = HiveMindHTTPTransport(identity(endpoint), useragent="conformance",
        noise_state_dir=str(tmp_path / "client"), connect_timeout=0.2,
        handshake_timeout=0.2, handshake_poll_interval=0.01)
    try:
        with pytest.raises(ThalovantTimeoutError, match="handshake timed out"):
            transport.connect()
        assert not peer.admitted
        assert transport._carrier is None and not transport._connecting
        assert transport.connection_info().phase == "error"
        assert not transport.healthcheck().ok
        monkeypatch.setattr(peer, "start", original_start)
        transport.connect_timeout = transport.handshake_timeout = 2
        transport.connect()
        assert transport.healthcheck().ok
    finally:
        transport.disconnect()


@pytest.mark.parametrize("failure", ["legacy", "password", "json-error", "untrusted-tls"])
def test_https_refuses_unusable_session(http_peer, tmp_path, monkeypatch, failure):
    peer, endpoint = http_peer
    ident = identity(endpoint)
    if failure == "legacy": peer.offer = {"preshared_key": True}
    elif failure == "password": ident = replace(ident, password="wrong-password")
    elif failure == "json-error": peer.error = True
    else: monkeypatch.delenv("REQUESTS_CA_BUNDLE")
    transport = HiveMindHTTPTransport(ident, useragent="conformance", noise_state_dir=str(tmp_path / "client"), handshake_timeout=2)
    with pytest.raises(ThalovantConnectionError): transport.connect()
    assert not transport.healthcheck().connected
    assert not transport.healthcheck().handshake_complete


def test_python_tls_is_verified_by_default():
    assert HiveMindHTTPTransport(identity(), useragent="test").self_signed is False
    assert HiveMindWSSTransport(identity(), useragent="test").self_signed is False
    assert HiveMindWSSTransport(identity(), useragent="test", self_signed=True).self_signed is True


def test_ca_file_trusts_a_private_ca_with_nothing_in_the_environment(http_peer, tmp_path, monkeypatch):
    peer, endpoint = http_peer
    monkeypatch.delenv("REQUESTS_CA_BUNDLE")
    transport = HiveMindHTTPTransport(identity(endpoint), useragent="conformance", noise_state_dir=str(tmp_path / "client"),
        handshake_poll_interval=0.01, ca_file=str(tmp_path / "cert.pem"))
    try:
        transport.connect()
        assert transport.healthcheck().ok
        assert transport._ssl().verify_mode is ssl.CERT_REQUIRED and transport._ssl().check_hostname
    finally: transport.disconnect()


def test_ca_file_is_the_only_authority_for_that_connection(http_peer, tmp_path):
    # The environment still names the peer's own certificate; ca_file names
    # another authority, and the connection is checked against that alone.
    import certifi
    peer, endpoint = http_peer
    transport = HiveMindHTTPTransport(identity(endpoint), useragent="conformance", noise_state_dir=str(tmp_path / "client"),
        handshake_timeout=2, ca_file=certifi.where())
    with pytest.raises(ThalovantConnectionError): transport.connect()
    assert not transport.healthcheck().connected
    assert not peer.admitted


@pytest.mark.parametrize("own_trust", ["ca_file", "self_signed"])
def test_a_broken_default_store_does_not_stop_a_link_that_does_not_use_it(http_peer, tmp_path, monkeypatch, own_trust):
    peer, endpoint = http_peer
    broken = tmp_path / "broken.pem"
    broken.write_text("", encoding="utf-8")
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", str(broken))
    options = {"ca_file": str(tmp_path / "cert.pem")} if own_trust == "ca_file" else {"self_signed": True}
    transport = HiveMindHTTPTransport(identity(endpoint), useragent="conformance", noise_state_dir=str(tmp_path / "client"),
        handshake_poll_interval=0.01, **options)
    try:
        transport.connect()
        assert transport.healthcheck().ok
    finally: transport.disconnect()


def test_self_signed_connects_unchecked_and_warns_on_each_connection(http_peer, tmp_path, monkeypatch, caplog):
    peer, endpoint = http_peer
    monkeypatch.delenv("REQUESTS_CA_BUNDLE")
    transport = HiveMindHTTPTransport(identity(endpoint), useragent="conformance", noise_state_dir=str(tmp_path / "client"),
        handshake_poll_interval=0.01, self_signed=True)
    def warnings():
        return [r.getMessage() for r in caplog.records if r.name == "thalovant.transport" and r.levelno == logging.WARNING
                and "certificate checks are off" in r.getMessage()]
    try:
        with caplog.at_level(logging.WARNING, logger="thalovant.transport"):
            for connection in (1, 2):
                transport.connect()
                assert transport.healthcheck().ok
                assert len(warnings()) == connection
                transport.disconnect()
        assert all("localhost" in text and "self_signed=True" in text and "synthetic-access" not in text for text in warnings())
    finally: transport.disconnect()


class PublishResult:
    def wait_for_publish(self, timeout=None): pass
    def is_published(self): return True


class Broker:
    def __init__(self, root):
        self.root = root
        self.client = None
        self.incoming = queue.Queue()
        self.peer = Peer(root, self.incoming.put)
    def Client(self, *_args, **options):
        assert options["reconnect_on_failure"] is False
        assert "synthetic-access" not in options["client_id"]
        broker = self
        class Client:
            live = False
            stop = threading.Event()
            def username_pw_set(self, *_): pass
            def tls_set(self): self.tls = True
            def will_set(self, *_args, **_kwargs): pass
            def connect(self, *_args, **_kwargs): self.live = True
            def is_connected(self): return self.live
            def loop_start(self):
                def run():
                    self.on_connect(self, None, None, 0)
                    while not self.stop.wait(0.005):
                        try: raw = broker.incoming.get_nowait()
                        except queue.Empty: continue
                        self.on_message(self, None, SimpleNamespace(topic="hivemind/test/client/out", payload=raw.encode() if isinstance(raw, str) else raw))
                self.thread = threading.Thread(target=run, daemon=True); self.thread.start()
            def loop_stop(self):
                self.stop.set()
                if self.thread is not threading.current_thread(): self.thread.join(timeout=2)
            def subscribe(self, *_args, **_kwargs): self.on_subscribe(self, None, 1, [1])
            def publish(self, topic, payload, **_kwargs):
                if topic.endswith("/in"): broker.peer.receive(payload)
                return PublishResult()
            def disconnect(self):
                self.live = False
                broker.peer.session = None
                self.on_disconnect(self, None, None, 0)
        self.client = Client()
        return self.client


def test_mqtt_noise_raw_frames_threaded_replies_reconnect_and_pin_preservation(tmp_path, monkeypatch):
    broker = Broker(tmp_path)
    module = SimpleNamespace(Client=broker.Client, CallbackAPIVersion=SimpleNamespace(VERSION2=2))
    transport = HiveMindMQTTTransport(identity(), useragent="conformance", noise_state_dir=str(tmp_path / "client"))
    monkeypatch.setattr(transport, "_load_mqtt_module", lambda: module)
    replies = []
    transport.on_mycroft("speak", replies.append)
    try:
        for attempt in range(2):
            transport.connect()
            assert broker.client.tls
            assert transport.healthcheck().ok
            with ThreadPoolExecutor(max_workers=3) as pool:
                list(pool.map(lambda n, attempt=attempt: transport.emit_event("ovos.intent.list", {"large": "x" * 140000}, {"request_id": f"{attempt}-{n}"}), range(3)))
            deadline = time.monotonic() + 3
            while len(replies) < (attempt + 1) * 3 and time.monotonic() < deadline: time.sleep(0.01)
            assert len(replies) == (attempt + 1) * 3
            if attempt == 0: transport.disconnect()
        assert broker.peer.patterns == ["XXpsk2", "KKpsk0"]
        store = transport._noise.store
        pin = store.get_pinned_noise_key(transport._noise.pin_id)
        broker.incoming.put(b"tampered")
        deadline = time.monotonic() + 2
        while transport.healthcheck().handshake_complete and time.monotonic() < deadline: time.sleep(0.01)
        assert not transport.healthcheck().handshake_complete
        assert store.get_pinned_noise_key(transport._noise.pin_id) == pin
    finally: transport.disconnect()


def test_https_poll_failure_reconnect_clears_previous_admission(http_peer, tmp_path):
    peer, endpoint = http_peer
    transport = HiveMindHTTPTransport(identity(endpoint), useragent="conformance", noise_state_dir=str(tmp_path / "client"), handshake_poll_interval=0.01)
    try:
        transport.connect()
        peer.fail_poll = True
        deadline = time.monotonic() + 2
        while transport.healthcheck().connected and time.monotonic() < deadline: time.sleep(0.01)
        assert not transport.healthcheck().connected
        assert peer.admitted, "a polling failure does not unregister the server session"
        transport.connect()
        assert transport.healthcheck().ok
        assert peer.patterns == ["XXpsk2", "KKpsk0"]
    finally: transport.disconnect()


@pytest.mark.parametrize("timeout_name", ["ConnectionTimeoutError", "SocketTimeoutError"])
def test_https_request_timeout_preserves_type_and_releases_admission(http_peer, tmp_path, monkeypatch, timeout_name):
    import aiohttp
    import traceback

    peer, endpoint = http_peer
    request = aiohttp.ClientSession.request
    inject = True
    sensitive_query = "authorization=synthetic-access-key-do-not-log"

    class Raising:
        def __init__(self, error):
            self.error = error

        async def __aenter__(self):
            raise self.error

        async def __aexit__(self, *_):
            return False

    def timed_request(session, method, url, **options):
        nonlocal inject
        if inject and str(url).endswith("/get_messages"):
            inject = False
            return Raising(getattr(aiohttp, timeout_name)(f"synthetic HTTP deadline at {url}?{sensitive_query}"))
        return request(session, method, url, **options)

    monkeypatch.setattr(aiohttp.ClientSession, "request", timed_request)
    transport = HiveMindHTTPTransport(identity(endpoint), useragent="conformance",
        noise_state_dir=str(tmp_path / "client"), connect_timeout=2, handshake_timeout=2)
    try:
        with pytest.raises(ThalovantTimeoutError, match="handshake timed out") as caught:
            transport.connect()
        rendered = "".join(traceback.format_exception(type(caught.value), caught.value, caught.value.__traceback__))
        assert sensitive_query not in rendered
        assert caught.value.__cause__ is None
        assert caught.value.__suppress_context__ is True
        assert not peer.admitted
        assert transport._carrier is None and not transport._connecting
        transport.connect()
        assert transport.healthcheck().ok
    finally:
        transport.disconnect()


def test_mqtt_follows_a_failed_kk_with_xx_in_the_same_connect(tmp_path, monkeypatch):
    """KK then XX on MQTT too: a KK answer that does not authenticate here."""
    broker = Broker(tmp_path)
    module = SimpleNamespace(Client=broker.Client, CallbackAPIVersion=SimpleNamespace(VERSION2=2))
    transport = HiveMindMQTTTransport(identity(), useragent="conformance", noise_state_dir=str(tmp_path / "client"))
    monkeypatch.setattr(transport, "_load_mqtt_module", lambda: module)
    try:
        transport.connect()  # XX, pinning both ways
        transport.disconnect()
        # The hub's KK answer will not authenticate: flip a byte of it.
        peer = broker.peer
        original_send = peer.send

        def tampered(raw):
            message = json.loads(raw) if isinstance(raw, str) else None
            noise = (message or {}).get("payload", {}).get("noise", {}) if message else {}
            if peer.patterns and peer.patterns[-1] == "KKpsk0" and "msg" in noise:
                body = bytearray(bytes.fromhex(noise["msg"]))
                body[-1] ^= 0x01
                noise["msg"] = body.hex()
                raw = json.dumps(message)
            original_send(raw)

        peer.send = tampered
        before = len(peer.patterns)
        transport.connect()
        # Both in the one connect: KK failed, and XX -- whose answer the
        # tampering does not touch -- was tried at once and connected.
        assert peer.patterns[before:] == ["KKpsk0", "XXpsk2"]
        assert transport.healthcheck().ok
    finally:
        transport.disconnect()
