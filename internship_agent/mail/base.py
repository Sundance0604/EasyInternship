from typing import Protocol
from internship_agent.domain.jobs import MailDraftRequest, MailDraftResult


class MailAdapter(Protocol):
    async def create_draft(self, request: MailDraftRequest) -> MailDraftResult: ...
