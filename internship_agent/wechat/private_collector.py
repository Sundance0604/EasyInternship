"""Private conversations use the same read-only sharded message tables."""
from internship_agent.domain.models import ResolvedSource
from .group_collector import WeChatGroupCollector


class WeChatPrivateCollector(WeChatGroupCollector):
    async def resolve_sources(self, names):
        sources = {}
        for name in names:
            for contact in self.db.search_contact(name):
                username = contact.get('username') or ''
                if not username or username.endswith('@chatroom') or username.startswith('gh_'):
                    continue
                display = contact.get('remark') or contact.get('nick_name') or username
                # Exact matches prevent accidentally collecting unrelated private chats.
                if name not in (username, display):
                    continue
                source = ResolvedSource(source_type='wechat_private', source_name=display, external_id=username)
                sources[source.id] = source
        return list(sources.values())
