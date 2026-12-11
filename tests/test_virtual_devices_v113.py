"""v0.11.3 virtual controls: isolated SQLite API tests (no real MQTT)."""
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest


class VirtualDeviceTests(unittest.TestCase):
    def test_virtual_controls_and_ownership(self):
        script = r'''
from fastapi.testclient import TestClient
from app import app
client_a = TestClient(app)
client_b = TestClient(app)
headers = {'X-Agri-Client': 'web'}
for client, email in ((client_a, 'va@example.test'), (client_b, 'vb@example.test')):
    response = client.post('/api/auth/register', json={
        'email': email, 'password': 'safe-test-password', 'name': 'Demo Farmer'
    }, headers=headers)
    assert response.status_code in (200, 201), response.text

sim_a = next(g for g in client_a.get('/api/greenhouses').json()['greenhouses'] if g['is_simulator'])
sim_b = next(g for g in client_b.get('/api/greenhouses').json()['greenhouses'] if g['is_simulator'])
assert sim_a['id'] != sim_b['id']
base_a = f"/api/greenhouses/{sim_a['id']}/virtual-devices"
first = client_a.get(base_a)
assert first.status_code == 200, first.text
assert len(first.json()['devices']) == 4, first.text
assert {d['kind'] for d in first.json()['devices']} == {'fan','pump','light','roof'}
assert first.json()['transport'] == 'LOCAL_DATABASE_ONLY'

command = client_a.post(base_a + '/fan/actions', json={'action':'ON'}, headers=headers)
assert command.status_code == 200, command.text
assert command.json()['status'] == 'simulated'
assert command.json()['device']['state'] == 'ON'
assert client_a.get(base_a).json()['history'][0]['action'] == 'ON'
assert client_b.get(f"/api/greenhouses/{sim_b['id']}/virtual-devices").json()['devices'][0]['state'] == 'OFF'
assert client_b.get(base_a).status_code == 404
assert client_b.post(base_a + '/fan/actions', json={'action':'OFF'}, headers=headers).status_code == 404
assert client_a.post(base_a + '/fan/actions', json={'action':'OPEN'}, headers=headers).status_code == 422
assert client_a.post(base_a + '/roof/actions', json={'action':'OPEN'}, headers=headers).status_code == 200
normal = client_a.post('/api/greenhouses', json={'name':'Real Greenhouse'}, headers=headers)
assert normal.status_code in (200,201), normal.text
real_id = normal.json()['greenhouse']['id']
assert client_a.get(f'/api/greenhouses/{real_id}/virtual-devices').status_code == 403
print('Virtual device control, owner isolation, and real-greenhouse blocking: PASS')
'''
        with tempfile.TemporaryDirectory() as directory:
            env = dict(os.environ)
            env['DATABASE_URL'] = f'sqlite:///{directory}/test.sqlite'
            env['SECRET_KEY'] = 'isolated-test-secret'
            process = subprocess.run(
                [sys.executable, '-c', textwrap.dedent(script)],
                capture_output=True, text=True, env=env, timeout=35
            )
            self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
            self.assertIn('PASS', process.stdout)


if __name__ == '__main__':
    unittest.main()
