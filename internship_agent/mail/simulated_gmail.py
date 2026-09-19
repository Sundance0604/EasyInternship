"""An entirely local Gmail simulation; no network client and no send method."""
import mimetypes
from pathlib import Path
from email.message import EmailMessage
from email.policy import SMTP
from internship_agent.domain.jobs import MailDraftResult
from internship_agent.domain.models import stable_id
from internship_agent.storage.files import atomic_bytes, atomic_text


class SimulatedGmailAdapter:
    def __init__(self, repository):
        self.repo=repository

    async def create_draft(self, request):
        draft_id=stable_id('simulated-gmail',request.job_id)
        message=EmailMessage(policy=SMTP)
        message['To']=', '.join(request.to)
        message['Subject']=request.subject
        if request.from_address: message['From']=request.from_address
        if request.cc: message['Cc']=', '.join(request.cc)
        message['X-Internship-Agent-Mode']='local-simulation-not-sent'
        message.set_content(request.body)
        for index,name in enumerate(request.attachment_paths):
            path=Path(name)
            if not path.is_file():
                raise ValueError('简历附件不存在，请重新选择')
            mime=mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
            maintype,subtype=mime.split('/',1)
            message.add_attachment(path.read_bytes(),maintype=maintype,subtype=subtype,filename=request.attachment_names[index] if request.attachment_names else path.name)
        directory=self.repo.data_dir/'mail_queue'
        eml=directory/f'{draft_id}.eml'
        draft=MailDraftResult(id=draft_id,job_id=request.job_id,eml_path=str(eml.resolve()),request=request)
        previous=next((d for d in self.repo.drafts() if d.id==draft_id),None)
        if previous and previous.gmail_draft_id:
            draft.gmail_draft_id=previous.gmail_draft_id
            draft.gmail_message_id=previous.gmail_message_id
            draft.gmail_account=previous.gmail_account
            draft.gmail_synced=previous.gmail_synced and previous.request==request
            draft.simulated=not draft.gmail_synced
        atomic_bytes(eml,message.as_bytes())
        atomic_text(directory/f'{draft_id}.json',draft.model_dump_json(indent=2))
        self.repo.save_draft(draft)
        return draft
