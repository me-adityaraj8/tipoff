"""One password for the one person who uses Tipoff. It's needed once the page is on the internet.

Nothing is stored. The cookie says until when it's good, and a signature that only this password can make
proves that Tipoff wrote it. So a new password signs everyone out.
"""

import hashlib
import hmac
import time

from tipoff.models import Problem

COOKIE = "tipoff"
KEPT_FOR = 30 * 86_400  # seconds
WRONG_TRIES = 10  # a minute, by everyone together
now = time.time


class TooManyTries(Problem):
    pass


class Login:
    def __init__(self, password: str):
        # Slow to work out, so that a stolen cookie doesn't help much with guessing the password.
        self._key = hashlib.scrypt(password.encode(), salt=b"tipoff", n=2**14, r=8, p=1)
        self._password = _digest(password)
        self._wrong: list[float] = []

    def sign_in(self, password: str) -> str | None:
        """The cookie for the right password, or None. After too many wrong ones, everyone waits."""
        self._wrong = [then for then in self._wrong if then > now() - 60]
        if len(self._wrong) >= WRONG_TRIES:
            raise TooManyTries("Too many tries. Wait a minute, then try again.")
        if not hmac.compare_digest(_digest(password), self._password):
            self._wrong.append(now())
            return None
        until = str(int(now()) + KEPT_FOR)
        return f"{until}.{self._sign(until)}"

    def knows(self, cookie: str | None) -> bool:
        until, _, signature = (cookie or "").partition(".")
        good = hmac.compare_digest(signature.encode(), self._sign(until).encode())
        return good and int(until) > now()  # only this class signs, so what's signed is a number

    def _sign(self, until: str) -> str:
        return hmac.new(self._key, until.encode(), "sha256").hexdigest()


def _digest(password: str) -> bytes:
    return hashlib.sha256(password.encode()).digest()
