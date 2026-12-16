"""HTTP-клиент с вежливой задержкой, повторами и проверкой robots.txt."""
from __future__ import annotations

import logging
import random
import time
import urllib.robotparser
from urllib.parse import urlsplit

import requests

log = logging.getLogger(__name__)

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)


class PoliteSession:
    def __init__(
        self,
        min_delay: float = 2.0,
        max_delay: float = 4.0,
        retries: int = 3,
        timeout: float = 30.0,
        user_agent: str = DEFAULT_UA,
    ) -> None:
        self.min_delay = min_delay
        self.max_delay = max(max_delay, min_delay)
        self.retries = retries
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update(
            {"User-Agent": user_agent, "Accept-Language": "ko-KR,ko;q=0.9"}
        )
        self._last_request = 0.0
        self._robots: dict[str, urllib.robotparser.RobotFileParser] = {}

    def _sleep(self) -> None:
        wait = random.uniform(self.min_delay, self.max_delay)
        elapsed = time.monotonic() - self._last_request
        if elapsed < wait:
            time.sleep(wait - elapsed)

    def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        base = f"{parts.scheme}://{parts.netloc}"
        rp = self._robots.get(base)
        if rp is None:
            rp = urllib.robotparser.RobotFileParser()
            try:
                resp = self.session.get(base + "/robots.txt", timeout=self.timeout)
                rp.parse(resp.text.splitlines() if resp.ok else [])
            except requests.RequestException as exc:
                log.warning("robots.txt недоступен (%s), считаем всё разрешённым", exc)
                rp.parse([])
            self._robots[base] = rp
        return rp.can_fetch("*", url)

    def get_text(self, url: str) -> str:
        if not self.allowed(url):
            raise PermissionError(f"robots.txt запрещает {url}")
        last_exc: Exception | None = None
        for attempt in range(1, self.retries + 1):
            self._sleep()
            try:
                resp = self.session.get(url, timeout=self.timeout)
                self._last_request = time.monotonic()
                if resp.status_code in (429, 500, 502, 503, 504):
                    raise requests.HTTPError(f"HTTP {resp.status_code}")
                resp.raise_for_status()
                resp.encoding = resp.encoding or "utf-8"
                return resp.text
            except requests.RequestException as exc:
                self._last_request = time.monotonic()
                last_exc = exc
                backoff = 5 * attempt
                log.warning("%s: попытка %d/%d не удалась (%s), жду %d с",
                            url, attempt, self.retries, exc, backoff)
                time.sleep(backoff)
        raise RuntimeError(f"Не удалось загрузить {url}") from last_exc
