"""Loopback-only research workbench. Credentials stay in the backend."""
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, Field, ValidationError
from internship_agent.config.loader import load_config, save_config
from internship_agent.domain.research import ResearchCriteria
from internship_agent.pipeline.research_service import ResearchService
from internship_agent.tencent_docs.mcp import MCPClient, DocsError
from internship_agent.diagnostics import Diagnostics
from internship_agent.network import EnvironmentSetupError
from .tasks import TaskManager

class ConfigChange(BaseModel):
    overrides: dict = Field(default_factory=dict)

class RunRequest(BaseModel):
    groups: list[str] = Field(default_factory=list)
    private_chats: list[str] = Field(default_factory=list)
    official_accounts: list[str] = Field(default_factory=list)
    criteria: ResearchCriteria | None = None
    publish: bool = True

def create_app(config_path, frontend_dir=None):
    config_path = Path(config_path).resolve()
    diagnostics = Diagnostics(config_path)
    manager = TaskManager(diagnostics)
    @asynccontextmanager
    async def lifespan(app):
        yield
        manager.close()
    app = FastAPI(title='微信固收研报工作台', docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.tasks = manager
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost', '[::1]'])
    @app.middleware('http')
    async def local_client(request, call_next):
        if request.url.path.startswith('/api/'):
            origin = request.headers.get('origin')
            expected = f'{request.url.scheme}://{request.headers.get("host", "")}'
            if origin and origin not in (expected, 'http://127.0.0.1:5173', 'http://localhost:5173'):
                return JSONResponse({'detail': '仅允许本地页面访问'}, status_code=403)
            if request.headers.get('x-internship-client') != '1':
                return JSONResponse({'detail': '缺少本地客户端标识'}, status_code=403)
        response = await call_next(request)
        response.headers.update({'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer', 'Cache-Control': 'no-store'})
        return response
    @app.exception_handler(RequestValidationError)
    @app.exception_handler(ValidationError)
    @app.exception_handler(ValueError)
    async def invalid(request, exc):
        return JSONResponse({'detail': '配置或输入无效，请检查来源、日期、运行状态和参数。'}, status_code=422)
    @app.exception_handler(DocsError)
    @app.exception_handler(EnvironmentSetupError)
    async def docs_error(request, exc):
        event_id=diagnostics.record_exception(exc,stage='connection_check')
        return JSONResponse({'detail': diagnostics.hint(exc,'connection_check'), 'diagnostic_id':event_id}, status_code=409)
    @app.exception_handler(Exception)
    async def unexpected(request, exc):
        event_id=diagnostics.record_exception(exc,stage='api')
        return JSONResponse({'detail': diagnostics.hint(exc,'api'), 'diagnostic_id':event_id}, status_code=500)
    def settings(): return load_config(config_path)
    def service(): return ResearchService(settings(),diagnostics=diagnostics)
    def public(config):
        result = config.model_dump(mode='json')
        for section, key in [('llm', 'api_key'), ('tencent_docs', 'token')]:
            result[section].pop(key, None)
            result[section][key+'_configured'] = bool(getattr(getattr(config, section), key).get_secret_value())
        return result
    @app.get('/api/health')
    def health(): return {'application': 'internship-agent', 'config_path': str(config_path)}
    @app.get('/api/config')
    def get_config(): return public(settings())
    @app.put('/api/config')
    def put_config(change: ConfigChange):
        overrides = change.overrides
        for section, key in [('llm', 'api_key'), ('tencent_docs', 'token')]:
            if section in overrides and not overrides[section].get(key): overrides[section].pop(key, None)
        if 'paths' in overrides: overrides['paths'].pop('data_dir', None)
        config = load_config(config_path, overrides)
        save_config(config_path, config)
        return public(config)
    @app.post('/api/diagnostics/check')
    def check_environment(): return diagnostics.report()
    @app.get('/api/diagnostics/export')
    def export_diagnostics():
        return Response(diagnostics.bundle(),media_type='application/zip',headers={
            'Content-Disposition':'attachment; filename="EasyInternship-diagnostics.zip"'})
    @app.get('/api/overview')
    def overview():
        repo = service().repo
        return {'runs': repo.runs(), 'sources': [dict(**x.model_dump(), id=x.id) for x in repo.sources()], 'task': manager.get()}
    @app.post('/api/tencent-docs/check')
    async def docs_check():
        config = settings()
        async with MCPClient(config.tencent_docs.token.get_secret_value()) as client:
            result = await client.call('get_sheet_info', file_id=config.tencent_docs.file_id)
        return {'connected': True, 'sheet_count': len(result.get('sheets', []))}
    @app.post('/api/tasks', status_code=202)
    def start_task(request: RunRequest):
        config = settings()
        if not (request.groups or request.private_chats or request.official_accounts): raise HTTPException(422, '请填写至少一个微信来源')
        end = datetime.now(ZoneInfo(config.app.timezone))
        start = (end-timedelta(days=config.research.days-1)).replace(hour=0, minute=0, second=0, microsecond=0)
        criteria = request.criteria or ResearchCriteria(start_time=start, end_time=end)
        action = lambda stop, progress: service().execute(request.groups, request.private_chats, request.official_accounts, criteria, stop, progress, request.publish)
        try: return manager.start(action, 'research')
        except RuntimeError: raise HTTPException(409, '已有任务运行') from None
    @app.get('/api/tasks/{task_id}')
    def task(task_id: str):
        result = manager.get(task_id)
        if not result: raise HTTPException(404, '任务不存在，历史研报可在记录中查看')
        return result
    @app.post('/api/tasks/{task_id}/stop')
    def stop_task(task_id: str): return manager.cancel(task_id)
    @app.post('/api/runs/{run_id}/publish', status_code=202)
    def publish(run_id: str):
        try: return manager.start(lambda stop, progress: service().publish(run_id, stop, progress), 'publish')
        except RuntimeError: raise HTTPException(409, '已有任务运行') from None
    @app.api_route('/api/{unknown:path}', methods=['GET', 'POST', 'PUT', 'PATCH', 'DELETE'])
    def unknown_api(unknown: str): raise HTTPException(404, '接口不存在')
    frontend = Path(frontend_dir) if frontend_dir else Path(__file__).resolve().parents[2]/'frontend'/'dist'
    if frontend.exists(): app.mount('/', StaticFiles(directory=frontend, html=True), name='react')
    else:
        @app.get('/')
        def missing(): return JSONResponse({'detail': '请先运行 setup.bat 构建前端'}, status_code=503)
    return app

def serve(config_path, port=None, open_browser=None):
    import uvicorn
    config = load_config(config_path)
    port = port or config.app.web_port
    if open_browser if open_browser is not None else config.app.open_browser:
        import webbrowser
        from threading import Timer
        Timer(1.5, lambda: webbrowser.open(f'http://127.0.0.1:{port}')).start()
    uvicorn.run(create_app(config_path), host='127.0.0.1', port=port, log_level='warning', access_log=False)
