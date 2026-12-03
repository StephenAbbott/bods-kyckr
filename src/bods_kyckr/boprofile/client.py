"""Client for Kyckr's UBO Register Profile API.

The flow is always asynchronous (Kyckr's own documentation):

1. ``POST /v2/companies/{kyckrId}/uboregister`` places an order and returns
   ``orderId``. **Every successful call is a new, chargeable order.**
2. ``GET /v2/orders/{orderId}`` until ``status`` is ``Success`` (or
   ``Failed``). Kyckr asks callers to poll every 30 seconds or more and to
   lengthen the interval while the order stays ``Pending``.
3. ``GET /v2/orders/{orderId}/download?format=json`` returns the profile.
   Until the order succeeds it answers ``204 No Content``.

Access needs legitimate interest under the EU AML framework (AMLR); Kyckr's
account managers grant it.
"""

from __future__ import annotations

import logging
import time
from typing import Callable

import requests

from bods_kyckr.boprofile.reader import is_bo_profile

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.kyckr.com/v2"
TEST_BASE_URL = "https://test-api.kyckr.com/v2"

MIN_POLL_INTERVAL_S = 30.0


class OrderFailed(RuntimeError):
    """The order finished with ``status: Failed``."""


class OrderTimeout(RuntimeError):
    """The order was still pending when the wait ran out."""


def _data(body: dict) -> dict:
    """Kyckr wraps answers in ``{"data": …}``; accept either shape."""
    inner = body.get("data") if isinstance(body, dict) else None
    return inner if isinstance(inner, dict) else body


class BOProfileClient:
    """Order, poll and download Kyckr BO profiles.

    Usage::

        client = BOProfileClient(api_token="…")
        order_id = client.order_profile("FR|MTIzNDU2Nzg5", customer_reference="BO-1")
        profile = client.wait_for_profile(order_id)
    """

    def __init__(
        self,
        api_token: str,
        base_url: str = DEFAULT_BASE_URL,
        timeout: int = 60,
        session: requests.Session | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = session or requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {api_token}",
            "Accept": "application/json",
        })

    def order_profile(
        self, kyckr_id: str, customer_reference: str | None = None
    ) -> int:
        """Place a chargeable order for a profile and return its ``orderId``.

        If this call times out or fails with a 5xx, check ``GET /v2/orders``
        for an order carrying ``customer_reference`` before calling again.
        """
        url = f"{self.base_url}/companies/{requests.utils.quote(kyckr_id, safe='')}/uboregister"
        body = {"customerReference": customer_reference} if customer_reference else None
        logger.info("Ordering BO profile: %s", url)
        response = self.session.post(url, json=body, timeout=self.timeout)
        response.raise_for_status()
        return int(_data(response.json())["orderId"])

    def get_order(self, order_id: int | str) -> dict:
        """Read an order: its ``status``, ``links`` and ``failureReason``."""
        url = f"{self.base_url}/orders/{order_id}"
        response = self.session.get(url, timeout=self.timeout)
        response.raise_for_status()
        return _data(response.json())

    def download_profile(self, order_id: int | str) -> dict | None:
        """Download the JSON profile, or ``None`` while the order is pending."""
        url = f"{self.base_url}/orders/{order_id}/download"
        response = self.session.get(
            url, params={"format": "json"}, timeout=self.timeout
        )
        response.raise_for_status()
        if response.status_code == 204 or not response.content:
            return None
        body = response.json()
        if not is_bo_profile(body) and is_bo_profile(_data(body)):
            body = _data(body)
        return body

    def wait_for_profile(
        self,
        order_id: int | str,
        poll_interval_s: float = MIN_POLL_INTERVAL_S,
        max_wait_s: float = 1800.0,
        backoff: float = 1.5,
        sleep: Callable[[float], None] = time.sleep,
    ) -> dict:
        """Poll an order until it succeeds, then download the profile.

        The interval starts at ``poll_interval_s`` (never under 30 seconds,
        Kyckr's floor) and grows by ``backoff`` each time the order is still
        pending. Raises :class:`OrderFailed` or :class:`OrderTimeout`.
        """
        interval = max(poll_interval_s, MIN_POLL_INTERVAL_S)
        waited = 0.0
        while True:
            order = self.get_order(order_id)
            status = order.get("status")
            if status == "Success":
                profile = self.download_profile(order_id)
                if profile is not None:
                    return profile
            elif status == "Failed":
                raise OrderFailed(
                    f"Order {order_id} failed: {order.get('failureReason') or 'no reason given'}"
                )
            if waited + interval > max_wait_s:
                raise OrderTimeout(
                    f"Order {order_id} still {status or 'pending'} after {waited:.0f} s"
                )
            sleep(interval)
            waited += interval
            interval *= backoff
