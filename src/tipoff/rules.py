"""Judging without AI: whatever the evidence says.

Used when there's no AI key, and as the bar that the AI agent has to beat.
"""

from tipoff.evidence import Case
from tipoff.models import Decision, Watch
from tipoff.trip_rules import judge_trip


class RuleJudge:
    def __call__(self, watch: Watch, cases: list[Case], history: list[dict]) -> list[Decision]:
        if watch.kind != "shopping":
            return judge_trip(watch, [case.listing for case in cases], history)
        return [by_evidence(case) for case in cases]


def by_evidence(case: Case) -> Decision:
    """Any clear problem turns a listing down. Doubts don't, but the person hears about them."""
    if case.problem:
        return Decision(case.listing, False, case.problem.says, "rules", evidence=case.evidence)
    doubts = " ".join(one.says for one in case.evidence if one.verdict == "careful")
    return Decision(case.listing, True, _why(case), "rules", doubts, case.evidence)


def _why(case: Case) -> str:
    """What makes it worth an alert: a drop on its own page, or else how it compares with other shops."""
    for about in ("history", "market"):
        if good := [one.says for one in case.evidence if one.about == about and one.verdict == "yes"]:
            return " ".join(good)
    says = next((one.says for one in case.evidence if one.about == "price"), "It fits what you asked for.")
    unsure = [one.says for one in case.evidence if one.about == "market" and one.verdict == "unknown"]
    return " ".join([says, *unsure])
