from fastapi.testclient import TestClient
from backend.main import app

client = TestClient(app)

def test_health():
    response = client.get('/health')
    assert response.status_code == 200
    assert response.json()['status'] == 'ok'


def test_mobile_install_guide_route():
    response = client.get('/install')
    assert response.status_code == 200
    assert 'Use STOW on your phone' in response.text
