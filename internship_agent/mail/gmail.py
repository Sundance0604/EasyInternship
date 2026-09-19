"""Standalone Gmail OAuth and draft-only REST adapter. No Codex dependency."""
import asyncio
import base64
import json
import logging
from contextlib import contextmanager
from email import policy
from email.parser import BytesParser
from pathlib import Path
from google.auth.transport.requests import AuthorizedSession, Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from internship_agent.storage.files import atomic_text
from .simulated_gmail import SimulatedGmailAdapter

SCOPES = ['https://www.googleapis.com/auth/gmail.compose', 'openid', 'https://www.googleapis.com/auth/userinfo.email']
API = 'https://gmail.googleapis.com/gmail/v1/users/me'

class GmailError(RuntimeError):
    """Safe user-facing message: never include upstream response or credentials."""
    def __init__(self, message, uncertain=False):
        super().__init__(message)
        self.uncertain=uncertain

class GmailAccount:
    def __init__(self, config):
        self.directory = config.paths.data_dir / 'gmail'
        self.directory.mkdir(parents=True, exist_ok=True)
        self.client_path = config.mail.oauth_client_path or self.directory / 'client.json'
        self.token_path = config.mail.token_path or self.directory / 'token.json'
        self.account_path = self.directory / 'account.json'
        self.expected = config.mail.gmail_account.strip().lower()

    def status(self):
        info = json.loads(self.account_path.read_text(encoding='utf-8')) if self.account_path.exists() else {}
        return {'client_configured': self.client_path.exists(), 'authorized': self.token_path.exists(),
                'account': info.get('email'), 'expected_account': self.expected}

    @staticmethod
    def client_config(data):
        try:
            client = json.loads(data)['installed']
            if not client['client_id'].endswith('.apps.googleusercontent.com') or not client['client_secret']:
                raise ValueError()
            # Only Google's official endpoints may receive OAuth credentials.
            clean = {'installed': {'client_id': client['client_id'], 'client_secret': client['client_secret'],
                'auth_uri': 'https://accounts.google.com/o/oauth2/auth',
                'token_uri': 'https://oauth2.googleapis.com/token', 'redirect_uris': ['http://localhost']}}
        except (ValueError, KeyError, TypeError):
            raise GmailError('请导入 Google OAuth 桌面应用客户端 JSON。') from None
        return clean

    def import_client(self, data):
        atomic_text(self.client_path, json.dumps(self.client_config(data)))
        return self.status()

    def identity(self, session):
        try:
            r = session.get('https://www.googleapis.com/oauth2/v2/userinfo', timeout=30)
            r.raise_for_status()
            email = r.json()['email'].lower()
        except Exception:
            raise GmailError('无法核对 Google 账户，请检查网络或重新授权。') from None
        if not self.expected or email != self.expected:
            raise GmailError('授权账户与设置中的 Gmail 邮箱不一致，请选择正确账户。')
        return email

    def authorize(self, stop=None):
        if not self.client_path.exists():
            raise GmailError('请先导入 OAuth 桌面应用客户端 JSON。')
        if not self.expected:
            raise GmailError('请先在设置中保存目标 Gmail 邮箱。')
        logging.getLogger('google_auth_oauthlib.flow').setLevel(logging.WARNING)
        phase='浏览器授权回调'
        try:
            flow = InstalledAppFlow.from_client_config(self.client_config(self.client_path.read_bytes()), SCOPES,
                autogenerate_code_verifier=True)
            token_request=flow.oauth2session.request
            def bounded_request(method,url,**kwargs):
                kwargs['timeout']=kwargs.get('timeout') or 30
                return token_request(method,url,**kwargs)
            flow.oauth2session.request=bounded_request
            credentials = flow.run_local_server(host='127.0.0.1', port=0, open_browser=True,
                authorization_prompt_message='', success_message='授权完成，可以关闭此页面并返回实习工作台。',
                timeout_seconds=300, login_hint=self.expected, prompt='consent', access_type='offline')
            phase='账户核对'
            with AuthorizedSession(credentials) as session:
                email = self.identity(session)
            if stop and stop.is_set():
                raise GmailError('授权任务已取消，未保存登录凭据。')
            atomic_text(self.token_path, credentials.to_json())
            atomic_text(self.account_path, json.dumps({'email': email}))
        except GmailError:
            raise
        except Exception as exc:
            raise GmailError(f'Gmail 授权未完成（{phase}：{type(exc).__name__}），授权窗口有效期5分钟；请核对浏览器提示。') from None
        return self.status()

    @contextmanager
    def session(self):
        if not self.token_path.exists():
            raise GmailError('脚本尚未获得 Gmail 授权，请先在网页连接 Gmail。')
        try:
            credentials = Credentials.from_authorized_user_file(str(self.token_path), SCOPES)
            if not credentials.valid:
                credentials.refresh(Request())
            atomic_text(self.token_path, credentials.to_json())
        except Exception:
            raise GmailError('Gmail 登录已失效，请重新授权。') from None
        with AuthorizedSession(credentials) as session:
            email = self.identity(session)
            yield session, email
            atomic_text(self.token_path, credentials.to_json())

class GmailAdapter:
    def __init__(self, repository, config):
        self.repo = repository
        self.account = GmailAccount(config)

    @staticmethod
    def request(session, method, path, **kwargs):
        try:
            response = session.request(method, API + path, timeout=45, **kwargs)
        except Exception:
            raise GmailError('Gmail 网络请求未完成；请检查草稿箱后重试，程序不会自动重复创建。',uncertain=True) from None
        if response.status_code >= 400:
            raise GmailError(f'Gmail API 返回 HTTP {response.status_code}；请检查授权、API 启用状态与草稿是否仍存在。',uncertain=response.status_code>=500)
        return response.json()

    def sync(self, draft_id):
        lock = self.account.directory / 'draft-write.lock'
        try:
            handle = lock.open('x')
        except FileExistsError:
            raise GmailError('另一项 Gmail 保存正在进行；若上次程序意外退出，请核对草稿后移除 data/gmail/draft-write.lock。') from None
        try:
            with handle:
                return self._sync(draft_id)
        finally:
            lock.unlink(missing_ok=True)

    def _sync(self, draft_id):
        draft = next((d for d in self.repo.drafts() if d.id == draft_id), None)
        if not draft:
            raise GmailError('请先保存本地草稿。')
        with self.account.session() as (session, email):
            if draft.gmail_account and draft.gmail_account.lower() != email:
                raise GmailError('此草稿属于另一个 Gmail 账户，不能覆盖。')
            if draft.request.from_address and draft.request.from_address.lower() != email:
                raise GmailError('发件人与授权账户不一致，请修改草稿发件人。')
            # Regenerate MIME from the validated request, preserving receipts and exact PDF bytes.
            draft.request.from_address = email
            draft = asyncio.run(SimulatedGmailAdapter(self.repo).create_draft(draft.request))
            message = BytesParser(policy=policy.SMTP).parsebytes(Path(draft.eml_path).read_bytes())
            del message['X-Internship-Agent-Mode']
            message['Message-ID'] = f'<{draft.id}@internship-agent.local>'
            raw = base64.urlsafe_b64encode(message.as_bytes()).decode('ascii')
            marker = self.account.directory / f'pending-{draft.id}.json'
            if not draft.gmail_draft_id and marker.exists():
                matches = self.request(session, 'GET', '/drafts', params={'q': f'rfc822msgid:{draft.id}@internship-agent.local'})
                found = matches.get('drafts', [])
                if len(found) != 1:
                    raise GmailError('上次创建结果不确定，尚未找到唯一对应草稿；请在 Gmail 核对后再处理，避免重复。')
                draft.gmail_draft_id = found[0]['id']
            if draft.gmail_draft_id:
                # Never recreate a sent/deleted draft; GET/PUT must succeed with its existing ID.
                self.request(session, 'GET', '/drafts/' + draft.gmail_draft_id, params={'format':'minimal'})
                remote = self.request(session, 'PUT', '/drafts/' + draft.gmail_draft_id, json={'message': {'raw': raw}})
            else:
                atomic_text(marker, json.dumps({'draft_id': draft.id, 'account': email}))
                try:
                    remote = self.request(session, 'POST', '/drafts', json={'message': {'raw': raw}})
                except GmailError as exc:
                    if not exc.uncertain: marker.unlink(missing_ok=True)
                    raise
            draft.gmail_draft_id = remote['id']
            draft.gmail_message_id = remote['message']['id']
            draft.gmail_account = email
            draft.gmail_synced = True
            draft.simulated = False
            draft.provider = 'gmail'
            self.repo.save_draft(draft)
            atomic_text(self.repo.data_dir/'mail_queue'/f'{draft.id}.json', draft.model_dump_json(indent=2))
            marker.unlink(missing_ok=True)
            return draft
