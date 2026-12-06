from unittest.mock import Mock
import time
from starlette.requests import Request
from saga import session


def test_callback_replaces_previous_session(monkeypatch):
    for key, value in {'BROWSER_ORIGIN':'https://example.com','OIDC_PROVIDER':'keycloak','OIDC_AUDIENCE':'test','OIDC_TOKEN_URL':'https://example.com/token'}.items():
        monkeypatch.setenv(key,value)
    cache = Mock()
    cache.getdel.return_value = 'verifier'
    monkeypatch.setattr(session,'store',lambda:cache)
    reply = Mock()
    reply.json.return_value = {'access_token':'test-token'}
    monkeypatch.setattr(session.httpx,'post',lambda *a,**kw:reply)
    monkeypatch.setattr(session,'identity',lambda _: {'exp':time.time()+600})
    request = Request({'type':'http','headers':[(b'cookie',b'saga_login=browser; saga_session=old-session')]})
    response = session.callback(request,'code','state')
    cache.getdel.assert_called_once_with('login:browser:state')
    cache.delete.assert_called_once_with('session:old-session')
    key, ttl, token = cache.setex.call_args.args
    assert key.startswith('session:') and key != 'session:old-session'
    assert 0 < ttl <= 600 and token == 'test-token'
    assert response.status_code == 303
    assert 'HttpOnly' in response.headers['set-cookie']
    assert 'Secure' in response.headers['set-cookie']
