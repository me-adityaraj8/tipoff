"""Where prices come from. Each source returns Listings, so new ones are easy to add."""

from tipoff.models import Problem


class SourceError(Problem):
    """A price couldn't be read."""
