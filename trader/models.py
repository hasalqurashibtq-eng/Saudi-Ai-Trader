from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone

RIYADH = timezone(timedelta(hours=3))  # السعودية لا تطبق التوقيت الصيفي


@dataclass
class Bar:
    ts: int        # بداية الشمعة، ثوانٍ منذ 1970 (UTC)
    open: float
    high: float
    low: float
    close: float
    volume: float

    @property
    def dt(self) -> datetime:
        return datetime.fromtimestamp(self.ts, RIYADH)

    @property
    def day(self) -> str:
        return self.dt.strftime("%Y-%m-%d")

    @property
    def minute_of_day(self) -> int:
        d = self.dt
        return d.hour * 60 + d.minute

    def to_dict(self) -> dict:
        return asdict(self)


def fmt_time(ts: int) -> str:
    return datetime.fromtimestamp(ts, RIYADH).strftime("%Y-%m-%d %H:%M")
