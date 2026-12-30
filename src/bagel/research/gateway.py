"""A serial request queue. Never run the order/account startup synchronizer."""

import asyncio
import logging
import random
import time
from datetime import UTC
from functools import partial

from ib_async import IB, RequestError

from bagel.config import settings


class Failure(Exception):
    pass


def classify(error):
    if isinstance(error, TimeoutError):
        return "timeout"
    if isinstance(error, OSError):
        return "outage"
    message = error.message.lower()
    if "pacing" in message or error.code in (100, 420):
        return "pacing"
    if any(
        term in message
        for term in ("permission", "subscription", "not subscribed", "not authorized")
    ) or error.code in (354, 10167, 10168, 10189):
        return "permission"
    if error.code in (200, 321):
        return "invalid_contract"
    if error.code in (166,):
        return "expired"
    if error.code in (1100, 504, 502, 2105):
        return "outage"
    if "closed" in message:
        return "closed"
    if "no historical market data" in message or "no historical data" in message:
        return "no_history"
    if "no data" in message or error.code == 165:
        return "no_history"
    return f"api_{error.code}"


class Gateway:
    def __init__(self, client_id):
        logging.getLogger("ib_async").disabled = True
        for name in ("wrapper", "client", "ib", "decoder", "connection"):
            logging.getLogger(f"ib_async.{name}").disabled = True
        self.ib = IB()
        self.ib.RaiseRequestErrors = True
        self.client_id = client_id
        self.last = {}
        self.next_request = 0
        self.next_head = 0
        self.next_search = 0

    async def connect(self):
        try:
            await self.ib.client.connectAsync(
                settings.ib_host, settings.ib_port, self.client_id, 10
            )
            return (
                await asyncio.wait_for(self.ib.reqCurrentTimeAsync(), 10)
            ).astimezone(UTC)
        except (OSError, RequestError) as error:
            raise Failure("handshake_failed") from error

    def close(self):
        self.ib.client.disconnect()

    async def request(self, method, *args, **kwargs):
        call = partial(method, *args, **kwargs)
        key = (method.__name__, str(args), str(kwargs))
        for attempt in range(3):
            ready = max(self.next_request, self.last.get(key, 0) + 15.1)
            if method == self.ib.reqHeadTimeStampAsync:
                ready = max(ready, self.next_head)
            if method == self.ib.reqMatchingSymbolsAsync:
                ready = max(ready, self.next_search)
            await asyncio.sleep(ready - time.monotonic())
            now = time.monotonic()
            if method == self.ib.reqHeadTimeStampAsync:
                self.next_head = now + 10.2
            if method == self.ib.reqMatchingSymbolsAsync:
                self.next_search = now + 1.1
            self.last = {k: v for k, v in self.last.items() if v > now - 15.1}
            self.last[key] = now
            self.next_request = now + 0.45
            try:
                return await asyncio.wait_for(call(), 35)
            except (OSError, RequestError) as error:
                status = classify(error)
                if status not in ("pacing", "timeout") or attempt == 2:
                    raise Failure(status) from error
                await asyncio.sleep(16 * 2**attempt + random.random())

    async def details(self, query):
        return await self.request(self.ib.reqContractDetailsAsync, query)

    async def search(self, text):
        return await self.request(self.ib.reqMatchingSymbolsAsync, text)

    async def schedule(self, c, end, duration, rth):
        return await self.request(
            self.ib.reqHistoricalScheduleAsync, c, duration, end, rth, timeout=0
        )

    async def bars(self, c, end, duration, size, spec):
        return await self.request(
            self.ib.reqHistoricalDataAsync,
            c,
            end,
            duration,
            size,
            spec.field,
            spec.rth,
            formatDate=2,
            timeout=0,
        )

    async def head(self, c, spec):
        return await self.request(
            self.ib.reqHeadTimeStampAsync, c, spec.field, spec.rth, 2
        )
