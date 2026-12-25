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


def portal_pages():
    return [response(PORTAL + '/bmypage/', b''), response(PORTAL + '/bmypage/servlet/', b'')]


def test_login_uses_portal_selected_host_for_reads_and_writes():
    login = response(PORTAL + '/bmypage/', b'<div id="ybmHeaderUserName"></div>')
    discovery = response(PORTAL + '/bmypage/ME0002.json', {
        'accessible': '1', 'serviceUrl': LAUNCH, 'loginRelationType': '1',
    })
    landing = response(SHARD + '/b2/d/_html/index.html?code=test', b'')
    history = response(SHARD + '/b2/p/history', {'feed': {'entry': []}})
    write = response(SHARD + '/b2/p/new', {'feed': {'entry': []}})
    with patch.object(requests.Session, 'request', side_effect=portal_pages() + [login, discovery, landing, history, write]) as request:
        with b2cloud.login('customer', 'password', login_user_id='user') as session:
            assert b2cloud.search_history(session, shipment_number='test')['feed']['entry'] == []
            b2cloud.post_new(session, {'feed': {'entry': []}})

    calls = request.call_args_list[2:]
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
    with patch.object(requests.Session, 'request', side_effect=portal_pages() + [login, discovery]) as request:
        with pytest.raises(b2cloud.LoginError, match='接続先が不正'):
            b2cloud.login('customer', 'password')
    assert request.call_count == 4


def test_login_rejects_an_oauth_error_page_instead_of_returning_a_session():
    login = response(PORTAL + '/bmypage/', b'<div id="ybmHeaderUserName"></div>')
    discovery = response(PORTAL + '/bmypage/ME0002.json', {'serviceUrl': LAUNCH})
    failure = response('https://bmypageapi.kuronekoyamato.co.jp/bmypageapi/authorize_b2', b'')
    with patch.object(requests.Session, 'request', side_effect=portal_pages() + [login, discovery, failure]):
        with pytest.raises(b2cloud.LoginError, match='ログイン連携に失敗'):
            b2cloud.login('customer', 'password')


def test_webseikyu_still_uses_its_own_login_flow():
    login = response(PORTAL + '/bmypage/?bmypagesession=test', b'<div id="ybmHeaderUserName"></div>')
    url = 'https://webseikyu.kuronekoyamato.co.jp/seikyu/index.jsp?bmypagesession=test'
    with patch.object(requests.Session, 'request', side_effect=portal_pages() + [login, response(url, b'')]) as request:
        with b2cloud.login('customer', 'password', target='webseikyu'):
            pass
    assert request.call_count == 4
    assert request.call_args.args == ('GET', url)


@pytest.mark.parametrize('options', [{}, {'user_agent': ''}, {'user_agent': 'Mozilla/5.0 Test'}])
def test_browser_login_carries_yamato_cookies_and_user_agent_through_pdf_download(options):
    from email.message import Message
    from types import SimpleNamespace

    def reply(url, body, cookie):
        result = response(url, body)
        headers = Message()
        headers['Set-Cookie'] = f'{cookie}; Domain=.kuronekoyamato.co.jp; Path=/; Secure'
        result.raw = SimpleNamespace(_original_response=SimpleNamespace(msg=headers))
        return result

    home = PORTAL + '/bmypage/'
    form = home + 'servlet/jp.co.kuronekoyamato.wur.hmp.servlet.user.HMPLGI0010JspServlet'
    api = 'https://bmypageapi.kuronekoyamato.co.jp/bmypageapi/login'
    pdf = SHARD + '/b2/p/B2_OKURIJYO'
    responses = [
        reply(home, b'', 'portal=1'),
        reply(form, b'', 'form=2'),
        reply(home, b'<div id="ybmHeaderUserName"></div>', 'login=3'),
        response(home + 'ME0002.json', {'serviceUrl': LAUNCH}),
        reply(LAUNCH, b'', 'b2=4'),
        response(SHARD + '/b2/p/new', {'feed': {}}),
        response(pdf, b'%PDF-test'),
    ]
    with patch.object(requests.adapters.HTTPAdapter, 'send', side_effect=responses) as transport:
        with b2cloud.login('customer', 'password', **options) as session:
            b2cloud.post_new_checkonly(session, [])
            session.get('https://newb2web.kuronekoyamato.co.jp/b2/p/B2_OKURIJYO')

    sent = [call.args[0] for call in transport.call_args_list]
    assert [req.url for req in sent[:3]] == [home, form, api]
    expected = options.get('user_agent') or b2cloud._DEFAULT_USER_AGENT
    assert expected.startswith('Mozilla/5.0')
    assert all(req.headers['User-Agent'] == expected for req in sent)
    assert 'Cookie' not in sent[0].headers
    assert sent[1].headers['Referer'] == home
    assert sent[2].headers['Origin'] == PORTAL
    assert sent[2].headers['Cookie'] == 'portal=1; form=2'
    assert 'login=3' in sent[3].headers['Cookie']
    assert sent[-2].headers['Origin'] == SHARD
    assert sent[-1].url == pdf
    assert sent[-1].headers['Referer'] == SHARD + '/b2/'
    assert 'b2=4' in sent[-1].headers['Cookie']


def test_failed_portal_request_stops_before_login():
    failure = response(PORTAL + '/bmypage/', b'')
    failure.status_code = 403
    with patch.object(requests.Session, 'request', return_value=failure) as request:
        with pytest.raises(requests.HTTPError):
            b2cloud.login('customer', 'password')
    assert request.call_count == 1
    assert request.call_args.args == ('GET', PORTAL + '/bmypage/')
