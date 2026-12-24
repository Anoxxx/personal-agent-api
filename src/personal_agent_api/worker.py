"""Keep a request alive independently of the client's HTTP connection."""

import asyncio
import logging
import time
from collections import defaultdict

import httpx

from .adapters import UpstreamError, dispatch
from .config import Settings
from .store import Conflict, Store


class Worker:
    def __init__(self, config: Settings, store: Store, client: httpx.AsyncClient):
        self.config = config
        self.store = store
        self.client = client
        self.locks = defaultdict(asyncio.Lock)
        self.tasks = set()

    def start(self):
        self.store.maintain(self.config.retention_seconds, startup=True)
        self.spawn(self.cleanup())

    def spawn(self, coro):
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def close(self):
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    async def cleanup(self):
        while True:
            await asyncio.sleep(min(60, self.config.retention_seconds))
            self.store.maintain(self.config.retention_seconds)

    def submit(self, agent, prompt, session_id, idem):
        mode = self.config.routes[agent].mode
        job, fresh = self.store.submit(
            agent, mode, prompt, session_id, idem, self.config.job_seconds
        )
        if fresh and job["status"] == "running":
            self.spawn(self.run(job))
        return job

    async def run(self, job):
        job_id, agent = job["id"], job["agent"]
        route = self.config.routes[agent]
        try:
            async with asyncio.timeout(job["expires_at"] - time.time()):
                # Avoid interleaving turns on stateful endpoints.
                async with self.locks[agent]:
                    if job["expires_at"] <= time.time():
                        raise TimeoutError
                    reply = await dispatch(self.client, route, job, self.store)
                    if route.mode == "push":
                        self.store.accepted(job_id)
                    else:
                        self.store.answer(job_id, agent, route.mode, reply)
        except UpstreamError as exc:
            self.store.fail(job_id, str(exc))
        except (httpx.ConnectError, httpx.ConnectTimeout):
            self.store.fail(job_id, "upstream_unreachable")
        except (httpx.HTTPError, TimeoutError):
            # A push receipt can be lost even when the agent received the request.
            if route.mode == "push":
                self.store.accepted(job_id)
            else:
                self.store.fail(job_id, "delivery_unknown")
        except (TypeError, KeyError, AttributeError, IndexError, ValueError):
            self.store.fail(job_id, "invalid_response")
        except Conflict:
            # A completion after local expiry must not resurrect the job.
            pass
        except asyncio.CancelledError:
            if route.mode == "push":
                self.store.accepted(job_id)
            else:
                self.store.fail(job_id, "delivery_unknown")
            raise
        except Exception as exc:
            logging.error("Dispatch failed for %s (%s)", job_id, type(exc).__name__)
            self.store.fail(job_id, "internal_error")
