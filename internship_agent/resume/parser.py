"""Read once per file hash. No remote resume parsing."""
import hashlib
from pathlib import Path
from internship_agent.domain.jobs import ResumeContext
from internship_agent.storage.files import atomic_text


def load_resume(config):
    profile = config.profile
    context = ResumeContext(name=profile.name, school=profile.school,
        availability=profile.availability, summary=profile.resume_summary)
    path = config.paths.resume_path
    if path:
        path = Path(path)
        content = path.read_bytes()
        fingerprint = hashlib.sha256(content).hexdigest()
        cache = config.paths.data_dir / 'resume_context.json'
        saved = ResumeContext.model_validate_json(cache.read_text(encoding='utf-8')) if cache.exists() else None
        if saved and saved.file_hash == fingerprint:
            context.summary = saved.summary
        else:
            if path.suffix.lower() == '.pdf':
                from pypdf import PdfReader
                text = '\n'.join(page.extract_text() or '' for page in PdfReader(path).pages)
            elif path.suffix.lower() in ('.txt', '.md'):
                text = content.decode('utf-8-sig')
            else:
                raise ValueError('简历仅支持 PDF、TXT 或 Markdown')
            if not text.strip():
                raise ValueError('简历没有可提取文字，请在设置中填写简历摘要')
            context.summary = text[:10000]
        context.file_hash = fingerprint
        atomic_text(cache, context.model_dump_json(indent=2))
        # A user-written summary explicitly overrides the automatic text excerpt.
        if profile.resume_summary.strip():
            context.summary = profile.resume_summary
    return context
