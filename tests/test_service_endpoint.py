import json
from unittest.mock import patch

import pytest
import requests

import b2cloud


PORTAL = 'https://bmypage.kuronekoyamato.co.jp'
SHARD = 'https://newb2web-s2.kuronekoyamato.co.jp'
LAUNCH = SHARD + '/b2/d/_html/index.html?oauth&call_service_code=A'


def response(url, body):
    result = requests.Response()
    result.status_code = 200
    result.url = url
    result._content = body if isinstance(body, bytes) else json.dumps(body).encode()
    return result


def test_login_uses_portal_selected_host_for_reads_and_writes():
    login = response(PORTAL + '/bmypage/', b'<div id="ybmHeaderUserName"></div>')
    discovery = response(PORTAL + '/bmypage/ME0002.json', {
        'accessible': '1', 'serviceUrl': LAUNCH, 'loginRelationType': '1',
    })
    landing = response(SHARD + '/b2/d/_html/index.html?code=test', b'')
    history = response(SHARD + '/b2/p/history', {'feed': {'entry': []}})
    write = response(SHARD + '/b2/p/new', {'feed': {'entry': []}})
    with patch.object(requests.Session, 'request', side_effect=[login, discovery, landing, history, write]) as request:
        with b2cloud.login('customer', 'password', login_user_id='user') as session:
            assert b2cloud.search_history(session, shipment_number='test')['feed']['entry'] == []
            b2cloud.post_new(session, {'feed': {'entry': []}})

    calls = request.call_args_list
    assert calls[1].args == ('POST', PORTAL + '/bmypage/ME0002.json')
    assert calls[1].kwargs['data'] == {'serviceId': '06'}
    assert calls[2].args == ('GET', LAUNCH)
    assert calls[3].args == ('GET', SHARD + '/b2/p/history')
    assert calls[4].args == ('POST', SHARD + '/b2/p/new')
    assert calls[4].kwargs['headers']['Origin'] == SHARD


def test_login_does_not_send_portal_session_to_an_untrusted_service():
    login = response(PORTAL + '/bmypage/', b'<div id="ybmHeaderUserName"></div>')
    discovery = response(PORTAL + '/bmypage/ME0002.json', {
        'accessible': '1', 'serviceUrl': SHARD + '.example.org/b2',
        'loginRelationType': '2', 'bmypagesession': 'test-token',
    })
    with patch.object(requests.Session, 'request', side_effect=[login, discovery]) as request:
        with pytest.raises(b2cloud.LoginError, match='接続先が不正'):
            b2cloud.login('customer', 'password')
    assert request.call_count == 2


def test_login_rejects_an_oauth_error_page_instead_of_returning_a_session():
    login = response(PORTAL + '/bmypage/', b'<div id="ybmHeaderUserName"></div>')
    discovery = response(PORTAL + '/bmypage/ME0002.json', {'serviceUrl': LAUNCH})
    failure = response('https://bmypageapi.kuronekoyamato.co.jp/bmypageapi/authorize_b2', b'')
    with patch.object(requests.Session, 'request', side_effect=[login, discovery, failure]):
        with pytest.raises(b2cloud.LoginError, match='ログイン連携に失敗'):
            b2cloud.login('customer', 'password')


def test_webseikyu_still_uses_its_own_login_flow():
    login = response(PORTAL + '/bmypage/?bmypagesession=test', b'<div id="ybmHeaderUserName"></div>')
    url = 'https://webseikyu.kuronekoyamato.co.jp/seikyu/index.jsp?bmypagesession=test'
    with patch.object(requests.Session, 'request', side_effect=[login, response(url, b'')]) as request:
        with b2cloud.login('customer', 'password', target='webseikyu'):
            pass
    assert request.call_count == 2
    assert request.call_args.args == ('GET', url)
