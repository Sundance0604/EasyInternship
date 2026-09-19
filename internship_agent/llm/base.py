from typing import Protocol
from pydantic import BaseModel


class JSONProvider(Protocol):
    async def complete(self, task: str, system: str, payload: dict, schema: type[BaseModel]) -> BaseModel: ...
