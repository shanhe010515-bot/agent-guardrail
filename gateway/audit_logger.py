import asyncio, json, os, time
from typing import Optional

class AsyncAuditLogger:
    """使用 asyncio.Queue + 独立后台协程 + to_thread 写盘，绝不阻塞主事件循环"""
    def __init__(self, path: str, maxsize: int = 10000):
        self.path = path
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self._queue: asyncio.Queue = asyncio.Queue(maxsize=maxsize)
        self._task: Optional[asyncio.Task] = None
        self.dropped: int = 0

    def start(self):
        self._task = asyncio.create_task(self._worker())

    def enqueue(self, record: dict):
        record.setdefault("ts", time.strftime("%Y-%m-%dT%H:%M:%S%z"))
        try:
            self._queue.put_nowait(json.dumps(record, ensure_ascii=False))
        except asyncio.QueueFull:
            self.dropped += 1  # 队列满时丢弃日志保主链路，绝不反压卡死业务

    def _append_batch(self, lines: list[str]):
        with open(self.path, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")

    async def _worker(self):
        while True:
            item = await self._queue.get()
            if item is None:
                self._queue.task_done()
                break
            batch = [item]
            while len(batch) < 64:
                try:
                    nxt = self._queue.get_nowait()
                    if nxt is None:
                        await asyncio.to_thread(self._append_batch, batch)
                        self._queue.task_done()
                        return
                    batch.append(nxt)
                except asyncio.QueueEmpty:
                    break
            await asyncio.to_thread(self._append_batch, batch)
            for _ in batch:
                self._queue.task_done()

    async def stop(self):
        if self._task:
            await self._queue.put(None)
            await self._task

    @property
    def pending(self) -> int:
        return self._queue.qsize()
