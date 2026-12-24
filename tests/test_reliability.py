"""An error must reach the backend, without secrets, and without harm to the program."""

import json
import logging
import os
import subprocess
import sys
import textwrap
import threading
import time

import pytest
from websockets.sync.server import serve

from aivory_monitor.config import AgentConfig
from aivory_monitor.exceptions.capture import MAX_VALUES, ExceptionCaptureBuilder
from aivory_monitor.transport.connection import BackendConnection

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Hub:
    """A small backend that keeps the exceptions."""

    def __init__(self, port=0):
        self.errors, self.registrations, self.clients = [], 0, []
        self.server = serve(self._client, '127.0.0.1', port)
        self.url = f'ws://127.0.0.1:{self.server.socket.getsockname()[1]}'
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        for ws in self.clients:
            ws.close()

    def _client(self, ws):
        self.clients.append(ws)
        for raw in ws:
            m = json.loads(raw)
            if m['type'] == 'register':
                self.registrations += 1
                ws.send(json.dumps({'type': 'registered', 'payload': {}}))
            elif m['type'] == 'exception':
                self.errors.append(m['payload'])


@pytest.fixture
def hub():
    h = Hub()
    yield h
    h.stop()


def run(code, url, **env):
    """Run a program with the agent. Returns the exit code, stderr and the time."""
    start = time.time()
    p = subprocess.run([sys.executable, '-c', 'import aivory_monitor, logging\naivory_monitor.init(api_key="k")\n' + textwrap.dedent(code)],
                       cwd=ROOT, env={**os.environ, 'AIVORY_BACKEND_URL': url, **env}, capture_output=True, text=True, timeout=30)
    return p.returncode, p.stderr, time.time() - start


def test_crash_at_the_first_moment_arrives_and_the_process_ends(hub):
    code, err, took = run('import os, sys, subprocess, json\nmod = sys\nraise ValueError("early")', hub.url)
    assert code == 1 and 'ValueError: early' in err and took < 10
    assert [e['message'] for e in hub.errors] == ['early']


def test_dead_backend_does_not_keep_the_process(hub):
    code, _, took = run('raise ValueError("x")', 'ws://127.0.0.1:9', AIVORY_FLUSH_TIMEOUT='1')
    assert code == 1 and took < 10


def test_crash_in_a_thread_arrives(hub):
    run('import threading\nt = threading.Thread(target=lambda: 1/0); t.start(); t.join()', hub.url)
    assert [e['exception_type'] for e in hub.errors] == ['ZeroDivisionError']


def test_logged_errors_arrive_once(hub):
    run('''
        log = logging.getLogger("app"); log.propagate = False
        try:
            1/0
        except Exception as e:
            log.exception("failed")
            aivory_monitor.capture_exception(e)
        log.error("payment of %s failed", 42)
        log.warning("not this one")
        logging.getLogger("quiet").setLevel(logging.CRITICAL)
        logging.getLogger("quiet").error("not this one")
        ''', hub.url)
    assert [(e['exception_type'], e['message']) for e in hub.errors] == [
        ('ZeroDivisionError', 'division by zero'), ('LoggedError', 'payment of 42 failed')]


def test_ctrl_c_is_not_an_error(hub):
    run('raise KeyboardInterrupt()', hub.url)
    assert hub.errors == []


def test_error_during_an_outage_arrives_later():
    first = Hub()
    port = first.server.socket.getsockname()[1]
    p = subprocess.Popen([sys.executable, '-c', textwrap.dedent('''
        import aivory_monitor, sys
        aivory_monitor.init(api_key="k")
        for line in sys.stdin:
            aivory_monitor.capture_exception(ValueError(line.strip()))
        ''')], cwd=ROOT, env={**os.environ, 'AIVORY_BACKEND_URL': first.url, 'AIVORY_FLUSH_TIMEOUT': '15'},
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True)
    try:
        end = time.time() + 10
        while not first.registrations and time.time() < end:
            time.sleep(0.05)
        first.stop()
        time.sleep(1.5)
        p.stdin.write('lost?\n')
        p.stdin.flush()
        time.sleep(0.5)
        assert first.errors == []
        second = Hub(port)
        p.stdin.close()
        p.wait(20)
        assert [e['message'] for e in second.errors] == ['lost?']
        second.stop()
    finally:
        p.kill()


def _capture(**variables):
    try:
        exec('raise ValueError("password=hunter2 at postgres://u:hunter2@db/x")', dict(variables), variables)
    except ValueError as e:
        tb = e.__traceback__.tb_next
        return ExceptionCaptureBuilder(AgentConfig(api_key='k')).capture(e, {'headers': {'Authorization': 'Bearer hunter2hunter2'}}, tb.tb_frame).to_dict()


def test_secrets_stay_in_the_process():
    class Settings:
        def __init__(self):
            self.db_password, self.host = 'hunter2', 'db'

    c = _capture(password='hunter2', settings=Settings(), config={'api_key': 'hunter2', 'deep': [{'token': 'hunter2'}]}, name='shop')
    text = json.dumps(c)
    assert 'hunter2' not in text and '"shop"' in text and '"db"' in text


def test_capture_has_a_limit_and_runs_no_properties():
    ran = []

    class Row:
        def __init__(self):
            self.parent, self.items = self, [list(range(100)) for _ in range(100)]

        @property
        def query(self):
            ran.append(1)

    start = time.time()
    c = _capture(row=Row(), system=sys, other=[Row() for _ in range(100)])
    assert time.time() - start < 1 and ran == [] and 'system' not in c['local_variables']
    assert json.dumps(c).count('"is_truncated"') <= MAX_VALUES


def test_program_keeps_its_logging(hub, caplog):
    logging.getLogger('app').error('still visible')
    assert 'still visible' in caplog.text


def test_flood_of_one_error_hides_no_other_error():
    connection = BackendConnection(AgentConfig(api_key='k', backend_url='ws://127.0.0.1:9/'))

    def place(n):   # a real capture, so the names of the fields are the real ones
        try:
            exec(compile('\n' * (n - 1) + f'raise ValueError("{n}")', 'shop.py', 'exec'), {})
        except ValueError as e:
            return ExceptionCaptureBuilder(connection.config).capture(e)

    connection.send_exception(place(1))
    for _ in range(500):
        connection.send_exception(place(2))
    for n in range(3, 60):
        connection.send_exception(place(n))
    waiting = [json.loads(text)['payload']['message'] for _, text in connection._pending]
    assert len(waiting) == 100 and set(waiting) == {str(n) for n in range(1, 60)}
