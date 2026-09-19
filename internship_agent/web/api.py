"""Loopback-only React API. Keys stay server-side; all mutations require our client header."""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Event
from typing import Literal
from hashlib import sha256
from urllib.parse import urlsplit
from fastapi import FastAPI, Request, HTTPException, UploadFile, File
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, Field, ValidationError
from internship_agent.config.loader import load_config, save_config, merge
from internship_agent.config.schema import Config
from internship_agent.domain.jobs import ScreeningCriteria, MailDraftRequest
from internship_agent.services.controller import Controller
from internship_agent.storage.files import atomic_bytes
from .tasks import TaskManager
from internship_agent.mail.gmail import GmailAccount, GmailAdapter, GmailError


class ConfigChange(BaseModel):
    overrides: dict = Field(default_factory=dict)


class RunRequest(ConfigChange):
    action: Literal['sync','screen','both','search','search_official','demo']
    names: list[str] = Field(default_factory=list)
    official_names: list[str] = Field(default_factory=list)
    criteria: ScreeningCriteria | None = None
    force: bool = False


class DraftPreview(ConfigChange):
    job_id: str


class JobMark(BaseModel):
    status: Literal['active','ignored','applied']


def create_app(config_path,frontend_dir=None):
    config_path=Path(config_path).resolve()
    manager=TaskManager()
    @asynccontextmanager
    async def lifespan(app):
        yield
        manager.close()
    app=FastAPI(title='Internship Agent',docs_url=None,redoc_url=None,openapi_url=None,lifespan=lifespan)
    app.state.tasks=manager
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=['127.0.0.1','localhost','[::1]'])

    @app.middleware('http')
    async def local_client(request,call_next):
        if request.url.path.startswith('/api/'):
            origin=request.headers.get('origin')
            expected=f'{request.url.scheme}://{request.headers.get("host","")}'
            # Vite proxies API calls during development; no cross-origin CORS is exposed.
            if origin and origin not in (expected,'http://127.0.0.1:5173','http://localhost:5173'):
                return JSONResponse({'detail':'仅允许本地应用页面访问'},status_code=403)
            if request.headers.get('x-internship-client')!='1':
                return JSONResponse({'detail':'缺少本地客户端标识'},status_code=403)
        response=await call_next(request)
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Referrer-Policy']='no-referrer'
        if request.url.path.startswith('/api/'): response.headers['Cache-Control']='no-store'
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request,exc):
        # Do not include input values: validation payloads can contain API keys.
        return JSONResponse({'detail':'输入格式无效，请检查必填项、时间与邮箱格式。'},status_code=422)

    @app.exception_handler(ValidationError)
    async def invalid_model(request,exc):
        return JSONResponse({'detail':'配置无效，请检查地址、并发数与筛选条件。'},status_code=422)

    @app.exception_handler(GmailError)
    async def gmail_error(request,exc):
        return JSONResponse({'detail':str(exc)},status_code=409)

    @app.exception_handler(ValueError)
    async def invalid_value(request,exc):
        return JSONResponse({'detail':'操作参数无效，请检查来源、收件邮箱和文件路径。'},status_code=422)

    @app.exception_handler(Exception)
    async def unexpected(request,exc):
        return JSONResponse({'detail':f'操作失败（{type(exc).__name__}），请检查本地配置和数据。'},status_code=500)

    def settings(overrides=None):
        overrides=overrides or {}
        # Data store location is fixed for this server. Other settings may be session overrides.
        if 'data_dir' in overrides.get('paths',{}):
            overrides={**overrides,'paths':{k:v for k,v in overrides['paths'].items() if k!='data_dir'}}
        return load_config(config_path,overrides)

    def controller(overrides=None): return Controller(settings(overrides))

    def public_config(config):
        result=config.model_dump(mode='json'); result['llm'].pop('api_key',None)
        result['llm']['api_key_configured']=bool(config.llm.api_key.get_secret_value())
        return result

    @app.get('/api/health')
    def health():
        return {'application':'internship-agent','config_path':str(config_path)}

    @app.get('/api/config')
    def get_config(): return public_config(settings())

    @app.put('/api/config')
    def put_config(change:ConfigChange):
        config=settings(change.overrides); save_config(config_path,config); return public_config(config)

    @app.get('/api/overview')
    def overview():
        service=controller()
        return {'stats':service.stats(),'sources':[dict(**s.model_dump(),id=s.id) for s in service.sources()],
                'articles':service.repo.articles(),'results':service.results(),'drafts':service.drafts(),'task':manager.get(),'gmail':GmailAccount(service.config).status()}

    @app.post('/api/tasks',status_code=202)
    def start_task(request:RunRequest):
        service=controller(request.overrides)
        if request.action=='demo': action=service.demo
        elif request.action=='search_official':
            if not request.official_names: raise HTTPException(422,'请输入公众号名称')
            action=lambda stop,progress:service.search_official(request.official_names,stop,progress)
        elif request.action=='search':
            if not request.names: raise HTTPException(422,'请输入群名或关键词')
            action=lambda stop,progress:service.search(request.names,stop,progress)
        else:
            if not (request.names or request.official_names) or request.criteria is None: raise HTTPException(422,'请选择来源和筛选时间')
            if request.action=='screen':
                service.selected_source_ids(request.names,request.official_names)
                action=lambda stop,progress:service.screen(request.names,request.criteria,stop,progress,request.force,request.official_names)
            elif request.action=='sync': action=lambda stop,progress:service.sync(request.names,request.criteria,stop,progress,request.official_names)
            else: action=lambda stop,progress:service.sync_and_screen(request.names,request.criteria,stop,progress,request.force,request.official_names)
        try: return manager.start(action,request.action)
        except RuntimeError: raise HTTPException(409,'已有任务运行，请等待完成或停止它') from None

    @app.get('/api/tasks/{task_id}')
    def task(task_id:str):
        value=manager.get(task_id)
        if not value: raise HTTPException(404,'找不到任务；服务器重启后请重新筛选，已完成结果会复用')
        return value

    @app.post('/api/tasks/{task_id}/stop')
    def stop_task(task_id:str): return manager.cancel(task_id)

    @app.get('/api/jobs/{job_id}/raw')
    def raw(job_id:str): return controller().audit(job_id)

    @app.patch('/api/jobs/{job_id}')
    def mark(job_id:str,request:JobMark):
        controller().mark(job_id,request.status); return {'ok':True}

    @app.post('/api/drafts/preview')
    def preview(request:DraftPreview):
        return controller(request.overrides).draft_request(request.job_id)

    @app.post('/api/drafts')
    async def draft(request:MailDraftRequest):
        return await controller().create_draft(request,Event(),lambda *args:None)

    @app.post('/api/gmail/client')
    async def import_gmail_client(file:UploadFile=File(...)):
        content=await file.read(100001)
        if len(content)>100000: raise HTTPException(413,'OAuth 文件过大')
        return GmailAccount(settings()).import_client(content)

    @app.post('/api/gmail/authorize',status_code=202)
    def authorize_gmail():
        account=GmailAccount(settings())
        if not account.client_path.exists(): raise GmailError('请先导入 OAuth 桌面应用客户端 JSON。')
        async def action(stop,progress):
            progress('authorize',0,1,'请在浏览器中授权 Gmail，等待最长5分钟')
            return await asyncio.to_thread(account.authorize,stop)
        try: return manager.start(action,'gmail_auth')
        except RuntimeError: raise HTTPException(409,'请等待当前任务完成') from None

    @app.post('/api/drafts/{draft_id}/gmail')
    def save_to_gmail(draft_id:str):
        service=controller()
        return GmailAdapter(service.repo,service.config).sync(draft_id)

    @app.get('/api/drafts/{draft_id}/eml')
    def eml(draft_id:str):
        service=controller(); matches=[d for d in service.drafts() if d.id==draft_id]
        if not matches: raise HTTPException(404,'草稿不存在')
        path=Path(matches[0].eml_path).resolve()
        if not path.is_relative_to((service.config.paths.data_dir/'mail_queue').resolve()) or not path.is_file():
            raise HTTPException(404,'草稿文件不存在')
        return FileResponse(path,media_type='message/rfc822',filename='application.eml')

    @app.post('/api/resume')
    async def upload_resume(file:UploadFile=File(...)):
        suffix=Path(file.filename or '').suffix.lower()
        if suffix not in ('.pdf','.txt','.md'): raise HTTPException(422,'支持 PDF、TXT 或 Markdown 简历')
        data=await file.read(15*1024*1024+1)
        if len(data)>15*1024*1024: raise HTTPException(413,'简历文件最大 15 MB')
        if not data: raise HTTPException(422,'文件为空')
        path=settings().paths.data_dir/'uploads'/(sha256(data).hexdigest()+suffix)
        atomic_bytes(path,data)
        return {'path':str(path.resolve()),'name':file.filename}

    frontend=Path(frontend_dir) if frontend_dir else Path(__file__).resolve().parents[2]/'frontend'/'dist'
    if frontend.exists(): app.mount('/',StaticFiles(directory=frontend,html=True),name='react')
    else:
        @app.get('/')
        def missing_build(): return JSONResponse({'detail':'请先在 frontend 中运行 npm install 和 npm run build'},status_code=503)
    return app


def serve(config_path,port=None,open_browser=None):
    import uvicorn
    config=load_config(config_path)
    port=port if port is not None else config.app.web_port
    open_browser=open_browser if open_browser is not None else config.app.open_browser
    if open_browser:
        import webbrowser
        from threading import Timer
        Timer(1.5,lambda:webbrowser.open(f'http://127.0.0.1:{port}')).start()
    uvicorn.run(create_app(config_path),host='127.0.0.1',port=port,log_level='warning',access_log=False)
