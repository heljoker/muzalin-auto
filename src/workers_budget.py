"""Workers AI preflight contract. No shared production store is configured."""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Protocol

from flux_stills import FreeAllowance, MAX_DAILY_NEURONS, RESERVE_NEURONS

DAILY_LIMIT = 10_000
SAFETY_MARGIN = 1_000


@dataclass(frozen=True)
class Ledger:
    # Provision a new row explicitly for each account and UTC date. Missing != empty.
    ceiling: int = DAILY_LIMIT
    total: int = 0
    images: int = 0
    attempts: frozenset[str] = frozenset()


class Store(Protocol):
    def read(self, account: str, day: date) -> Ledger | None:
        """Strong read. Missing rows and read failures must deny spending."""
        ...

    def replace(self, account: str, day: date, old: Ledger, new: Ledger,
                expires: datetime) -> bool:
        """Atomic durable CAS before expires, checked on the store's UTC clock.

        Return False only for a definite conflict. Raise on uncertain outcomes.
        Rows are append-only in usage and cannot be reset or recreated.
        """
        ...


def utc_now():
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class Attempt:
    store: Store
    account: str
    day: date
    attempt_id: str

    def reserve_image(self, account, day, amount, image_cap, allowance):
        """Bound callback for flux_stills.generate_still(reserve=...)."""
        if account != self.account or day != self.day or amount != RESERVE_NEURONS:
            return False
        if type(image_cap) is not int or not RESERVE_NEURONS <= image_cap <= MAX_DAILY_NEURONS:
            return False
        return self._claim(allowance, RESERVE_NEURONS, image_cap)

    def reserve_text(self, allowance, upper_bound):
        """The trusted caller must bound the entire HTTP attempt, including reasoning."""
        return self._claim(allowance, upper_bound, None)

    def _claim(self, allowance, amount, image_cap):
        if (not self.account or not isinstance(self.attempt_id, str)
                or not 1 <= len(self.attempt_id.strip()) <= 128
                or type(amount) is not int or amount <= 0
                or not isinstance(allowance, FreeAllowance) or allowance.free_plan is not True
                or allowance.account_id != self.account
                or type(allowance.remaining_neurons) is not int
                or not 0 <= allowance.remaining_neurons <= DAILY_LIMIT):
            return False
        verified = allowance.verified_at
        if not isinstance(verified, datetime) or verified.utcoffset() is None:
            return False
        verified = verified.astimezone(timezone.utc)
        if verified.date() != self.day:
            return False
        midnight = verified.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        # Leave a dispatch/drain window before UTC reset. Late responses never refund.
        expires = min(verified + timedelta(minutes=5), midnight - timedelta(minutes=5))
        for _ in range(8):
            if not verified <= utc_now() < expires:
                return False
            try:
                old = self.store.read(self.account, self.day)
                if not isinstance(old, Ledger) or self.attempt_id in old.attempts:
                    return False
                if (not all(type(n) is int for n in (old.ceiling, old.images, old.total))
                        or not 0 <= old.images <= old.total <= old.ceiling <= DAILY_LIMIT
                        or old.images > MAX_DAILY_NEURONS or old.images % RESERVE_NEURONS
                        or not isinstance(old.attempts, frozenset)):
                    return False
                # Never replenish from a refreshed snapshot. Double counting is safer
                # than assuming that a provider reading includes in-flight requests.
                ceiling = min(old.ceiling, allowance.remaining_neurons)
                total = old.total + amount
                images = old.images + (amount if image_cap is not None else 0)
                if total + SAFETY_MARGIN > ceiling or (image_cap is not None and images > image_cap):
                    return False
                new = Ledger(ceiling, total, images, old.attempts | {self.attempt_id})
                result = self.store.replace(self.account, self.day, old, new, expires)
                if result is not False:
                    return result is True and verified <= utc_now() < expires
            except Exception:
                # An ambiguous commit may have consumed the attempt. Never send on error.
                return False
        return False
