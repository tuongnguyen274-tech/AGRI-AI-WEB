"""Isolated owner authorization and delete cascade verification."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with tempfile.NamedTemporaryFile(suffix='.sqlite3', delete=True) as temporary:
    os.environ['DATABASE_URL'] = f'sqlite:///{temporary.name}'
    os.environ['SECRET_KEY'] = 'isolated-growth-delete-test-key'
    from fastapi.testclient import TestClient
    from app import app
    from datetime import datetime
    from gateway import LOCAL

    headers = {'X-Agri-Client': 'web'}
    today = datetime.now(LOCAL).date().isoformat()

    with TestClient(app) as client:
        def register(name, email):
            response = client.post('/api/auth/register', json={
                'name': name, 'email': email, 'password': 'correct-password-123'
            }, headers=headers)
            assert response.status_code == 201, response.text
            return client.get('/api/greenhouses').json()['greenhouses'][0]['id']

        first_greenhouse = register('Farmer One', 'delete1@example.test')
        route = f'/api/greenhouses/{first_greenhouse}/growth/batches'
        response = client.post(route, headers=headers, json={
            'crop': 'Lettuce', 'planted_on': today
        })
        assert response.status_code == 201, response.text
        batch_id = response.json()['id']
        batch_route = f'{route}/{batch_id}'
        assert client.post(f'{batch_route}/notes', headers=headers, json={
            'occurred_on': today, 'text': 'Watered plants', 'category': 'watering'
        }).status_code == 201
        assert client.post(f'{batch_route}/checkins', headers=headers, json={
            'checked_on': today, 'sample_count': 3, 'height_cm': 12
        }).status_code == 201

        client.post('/api/auth/logout', headers=headers)
        second_greenhouse = register('Farmer Two', 'delete2@example.test')
        assert client.delete(batch_route, headers=headers).status_code == 404
        assert client.get(batch_route + '/records').status_code == 404

        client.post('/api/auth/logout', headers=headers)
        assert client.post('/api/auth/login', headers=headers, json={
            'email': 'delete1@example.test', 'password': 'correct-password-123'
        }).status_code == 200
        response = client.delete(batch_route, headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()['deleted'] is True
        assert client.get(batch_route + '/records').status_code == 404
        assert client.delete(batch_route, headers=headers).status_code == 404
        assert client.get(route).json()['batches'] == []

print('PASS: ownership checks, crop deletion, dependent record deletion')
