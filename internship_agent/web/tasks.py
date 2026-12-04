"""Single local background job at a time, with durable business results in SQLite."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock
from uuid import uuid4
from fastapi.encoders import jsonable_encoder
from internship_agent.llm.openai_compatible import ProviderError
from internship_agent.tencent_docs.mcp import DocsError


class TaskManager:
    def __init__(self, diagnostics=None):
        self.diagnostics=diagnostics
        self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix='internship')
        self.lock=Lock(); self.tasks={}; self.active=None

    def start(self,action,kind):
        with self.lock:
            if self.active and self.tasks[self.active]['state']=='running':
                raise RuntimeError('已有任务正在执行')
            task_id=uuid4().hex; stop=Event()
            self.tasks[task_id]={'id':task_id,'kind':kind,'state':'running','stage':'queued','current':0,'total':0,
                                 'message':'任务已排队','errors':[],'result':None,'stop':stop}
            self.active=task_id
        def progress(stage,current,total,message):
            with self.lock:
                task=self.tasks[task_id]
                task.update(stage=stage,current=current,total=total,message=message)
                if stage=='error': task['errors'].append(message)
        def execute():
            try:
                result=asyncio.run(action(stop,progress))
                with self.lock:
                    failed=getattr(result,'failed',0) or bool(getattr(result,'errors',{}))
                    self.tasks[task_id].update(state='cancelled' if stop.is_set() else ('partial_failure' if failed else 'succeeded'),
                                              result=jsonable_encoder(result),message='已停止并保存完成结果' if stop.is_set() else '任务完成')
            except Exception as exc:
                stage=self.tasks[task_id]['stage']
                event_id=None
                if self.diagnostics:
                    event_id=self.diagnostics.record_exception(exc,stage=stage,task_id=task_id)
                    message=self.diagnostics.hint(exc,stage)
                else:
                    message=str(exc) if isinstance(exc,(ProviderError,DocsError)) else f'操作失败（{type(exc).__name__}），请导出诊断日志。'
                with self.lock: self.tasks[task_id].update(state='failed',message=message,diagnostic_id=event_id)
        self.pool.submit(execute)
        return self.get(task_id)

    def get(self,task_id=None):
        with self.lock:
            task=self.tasks.get(task_id or self.active)
            return {k:v for k,v in task.items() if k!='stop'} if task else None

    def cancel(self,task_id):
        with self.lock:
            task=self.tasks.get(task_id)
            if task and task['state']=='running':
                task['stop'].set(); task['message']='正在停止，等待已发出的请求完成'
        return self.get(task_id)

    def close(self):
        with self.lock:
            for task in self.tasks.values(): task['stop'].set()
        self.pool.shutdown(wait=True)
