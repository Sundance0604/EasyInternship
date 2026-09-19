import asyncio
import base64
from contextlib import contextmanager
from email import policy
from email.parser import BytesParser
import pytest
from internship_agent.config.schema import Config
from internship_agent.mail.gmail import GmailAccount, GmailAdapter, GmailError
from internship_agent.mail.simulated_gmail import SimulatedGmailAdapter
from internship_agent.domain.jobs import MailDraftRequest
from internship_agent.pipeline.job_extractor import JobExtractor
from internship_agent.pipeline.candidate_builder import build_candidates
from internship_agent.storage.job_repository import JobRepository
from test_ai_workflow import FakeProvider, seed


def test_standalone_gmail_create_update_and_attachment(tmp_path):
    config=Config(); config.paths.data_dir=tmp_path; config.mail.gmail_account='me@example.com'
    repo=JobRepository(tmp_path); candidate=build_candidates(seed(repo,1))[0]
    repo.save_candidate(candidate); jobs=asyncio.run(JobExtractor(FakeProvider()).extract(candidate));repo.save_jobs(candidate,jobs)
    pdf=tmp_path/'resume.pdf'; pdf.write_bytes(b'%PDF-test-original')
    req=MailDraftRequest(job_id=jobs[0].id,to=['hr@example.com'],cc=['cc@example.com'],subject='Application',body='Three days per week',attachment_paths=[str(pdf)],attachment_names=['Application.pdf'])
    draft=asyncio.run(SimulatedGmailAdapter(repo).create_draft(req))
    adapter=GmailAdapter(repo,config);calls=[]
    @contextmanager
    def session(): yield object(),'me@example.com'
    adapter.account.session=session
    def request(session,method,path,**kwargs):
        assert 'send' not in path
        calls.append((method,path))
        if method in ('POST','PUT'):
            mime=BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(kwargs['json']['message']['raw']))
            assert mime['From']=='me@example.com' and mime['Cc']=='cc@example.com'
            att=next(mime.iter_attachments())
            assert att.get_filename()=='Application.pdf' and att.get_payload(decode=True)==pdf.read_bytes()
        return {'id':'remote-draft','message':{'id':'remote-message'}}
    adapter.request=request
    first=adapter.sync(draft.id);second=adapter.sync(draft.id)
    assert first.gmail_synced and first.provider=='gmail' and not first.simulated
    assert second.gmail_draft_id==first.gmail_draft_id
    assert calls==[('POST','/drafts'),('GET','/drafts/remote-draft'),('PUT','/drafts/remote-draft')]
    changed=req.model_copy(update={'from_address':'wrong@example.com'})
    asyncio.run(SimulatedGmailAdapter(repo).create_draft(changed))
    with pytest.raises(GmailError,match='发件人'): adapter.sync(draft.id)
    assert len(calls)==3


def test_oauth_requires_local_client_and_keeps_secrets_out_of_status(tmp_path):
    config=Config();config.paths.data_dir=tmp_path;account=GmailAccount(config)
    with pytest.raises(GmailError): account.authorize()
    with pytest.raises(GmailError): account.import_client(b'{"web":{}}')
    account.import_client(b'{"installed":{"client_id":"test.apps.googleusercontent.com","client_secret":"private","token_uri":"https://malicious.example"}}')
    assert account.status()['client_configured'] and not account.status()['authorized']
    assert 'private' not in str(account.status())
    assert 'malicious' not in account.client_path.read_text()


def test_central_config_resolves_gmail_and_resume_paths(tmp_path):
    import json
    from internship_agent.config.loader import load_config, save_config
    path=tmp_path/'config.json'
    path.write_text(json.dumps({'_说明':{'note':'preserve me'},'mail':{'gmail_account':'me@example.com','oauth_client_path':'credentials/client.json','token_path':'private/token.json'},'paths':{'resume_path':'resume.pdf'}}))
    config=load_config(path)
    account=GmailAccount(config)
    assert account.client_path==tmp_path/'credentials/client.json'
    assert account.token_path==tmp_path/'private/token.json'
    assert config.paths.resume_path==tmp_path/'resume.pdf'
    save_config(path,config)
    assert json.loads(path.read_text(encoding='utf-8'))['_说明']['note']=='preserve me'
