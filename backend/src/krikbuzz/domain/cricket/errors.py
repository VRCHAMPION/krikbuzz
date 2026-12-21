"""Domain errors. Each one names a different kind of caller mistake or broken invariant."""


class CricketError(Exception):
    """Base class for every cricket-domain failure."""


class InvalidTeam(CricketError):
    """A team or match setup cannot start a match."""


class InvalidDelivery(CricketError):
    """A delivery outcome breaks the supported cricket rules."""


class IllegalState(CricketError):
    """The requested action is not possible in the current match state."""


class InvariantViolation(CricketError):
    """A state-consistency rule failed. This indicates a bug, not bad input."""
