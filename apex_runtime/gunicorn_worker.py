"""Drain actual HTTP work, including streamed responses, on Gunicorn 26."""
import asyncio
from gunicorn.workers.gasgi import ASGIWorker
from .background import quiesce


class DrainingWorker(ASGIWorker):
    def load_wsgi(self):
        super().load_wsgi()
        self.http = set()
        application = self.asgi
        self.combined = application.app

        async def observed(scope, receive, send):
            if scope['type'] != 'http':
                return await application(scope, receive, send)
            task = asyncio.current_task()
            self.http.add(task)
            try:
                return await application(scope, receive, send)
            finally:
                self.http.discard(task)
        self.asgi = observed

    def handle_exit_signal(self):
        super().handle_exit_signal()
        for server in self.servers:
            server.close()
        if hasattr(self, 'combined'):
            quiesce(self.combined)

    async def _shutdown(self):
        # Gunicorn's socket counter includes idle browser preconnects without
        # HTTP headers. They must not exhaust the transaction grace period.
        for server in self.servers:
            server.close()
        quiesce(self.combined)
        deadline = self.loop.time() + self.cfg.graceful_timeout - 13
        if not self._quick_shutdown:
            await asyncio.sleep(.1)
            while self.http and self.loop.time() < deadline:
                self.notify()
                await asyncio.sleep(.05)
            if self.http:
                self.log.warning("Drain budget reached with %d active HTTP requests", len(self.http))
            if self.lifespan:
                await self.lifespan.shutdown()
            await asyncio.to_thread(quiesce, self.combined, finish=True)
        # The upstream worker's _cleanup closes idle connections. Interrupted
        # sessions lose their backend connection and PostgreSQL rolls back.

