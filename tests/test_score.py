"""The scorer has to be right itself, or its numbers mean nothing. Nothing here asks the real AI."""

import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

import psycopg
import pytest
import score
from conftest import SERVER, TEST_DB, described
from pretend_ai import PretendAI, instructions, question, says, uses
from score import Offer, Request, Shopper

from tipoff.agent import AI
from tipoff.checks import sort_out
from tipoff.judge import JudgeError
from tipoff.models import Decision
from tipoff.rules import RuleJudge
from tipoff.settings import Settings

SHOPPERS = score.read_shoppers()
REQUESTS = score.read_requests()


def offer(title, good, price=900, **more) -> Offer:
    return Offer(title=title, price=price, says="", good=good, note=f"why {title} is hard", **more)


def shopper(*offers) -> Shopper:
    return Shopper(item="Kettle", limit=1000, usual=[1500], listing=list(offers))


def says_yes_to(*titles):
    def judge(watch, cases, history):
        return [Decision(case.listing, case.listing.title in titles, "", "test") for case in cases]

    return lambda shopper: judge


# --- the made-up listings ---------------------------------------------------------


@pytest.mark.parametrize("shopper", SHOPPERS, ids=lambda shopper: shopper.item)
def test_a_real_check_would_look_closer_at_every_listing(shopper):
    watch, listings, history = shopper.as_tipoff_sees_it()

    assert sort_out(watch, listings, history)[0] == listings


def test_the_two_kinds_of_mistake_are_counted_apart():
    shoppers = [
        shopper(offer("Good", True), offer("Fake", False)),
        shopper(offer("Better", True), offer("Lid", False)),
    ]

    result = score.score_judge(shoppers, says_yes_to("Good", "Lid"))

    assert [o.title for o in result.right] == ["Good", "Fake"]
    assert [o.title for o in result.wrong_alerts] == ["Lid"]
    assert [o.title for o in result.missed] == ["Better"]
    assert result.unanswered == []


def test_no_answer_is_never_counted_as_right():
    def forgets_the_second(watch, cases, history):
        return [Decision(cases[0].listing, False, "", "test")]

    def breaks(watch, cases, history):
        raise JudgeError("The AI is busy.")

    shoppers = [shopper(offer("Fake", False), offer("Copy", False)), shopper(offer("Toy", False))]
    judges = iter([forgets_the_second, breaks])
    result = score.score_judge(shoppers, lambda shopper: next(judges))

    assert [o.title for o in result.right] == ["Fake"]
    assert [o.title for o in result.unanswered] == ["Copy", "Toy"]
    assert result.problems == {"The AI is busy."}


def verdict(number, good) -> dict:
    return {"listing": number, "reason": "Because.", "good": good, "check_first": ""}


class Answers(PretendAI):
    """Gives each listing in a question the answer that `answer` picks, and each message a question back."""

    def __init__(self, answer):
        super().__init__()
        self._answer_for = answer
        self._one_at_a_time = threading.Lock()

    def _answer(self, request):
        body = json.loads(request.content)
        reply = "Which one?"
        if "You plan" in instructions(body):
            reply = json.dumps({"assignments": []})
        elif "Listings to judge" in question(body):
            listings = json.loads(question(body).split("as written by the shops:\n")[1])
            verdicts = [verdict(one["listing"], self._answer_for(one["title"])) for one in listings]
            reply = json.dumps({"verdicts": verdicts})
        with self._one_at_a_time:
            self.will(says(reply))
            return super()._answer(request)


def test_the_agent_is_never_shown_the_answers(scratch):
    pretend = Answers(lambda title: False)
    ai = AI(pretend.client, scratch, model="openai/gpt-oss-120b", tokens_per_day=100_000)
    score.score_judge(SHOPPERS, score.agent_judge(ai))

    offers = [offer for one in SHOPPERS for offer in one.listing]
    shown = json.dumps([request["messages"][1:] for request in pretend.requests], ensure_ascii=False)
    assert sum(offer.title in shown for offer in offers) > len(offers) / 2
    assert not any(o.note in shown or (o.page and o.page in shown) for o in offers)


def test_the_agent_can_open_a_listing_and_compare_prices(pretend, ai):
    kettle = shopper(offer("Kettle", False, page="The lid is missing."))
    pretend.will(
        uses("open_listing", listing=1),
        uses("compare_prices", words="kettle"),
        says(json.dumps({"verdicts": [verdict(1, False)]})),
    )

    result = score.score_judge([kettle], score.agent_judge(ai))

    assert len(result.right) == 1
    opened, compared = pretend.tool_results()
    assert "The lid is missing." in opened and "₹900" in opened
    assert "₹1,500" in compared


def test_the_team_can_be_scored_on_the_same_listings(pretend, ai):
    kettle = shopper(offer("Kettle", False, page="The lid is missing."))
    pretend.will_as(
        "You plan",
        says(json.dumps({"assignments": [{"who": "seller", "listing": 1, "question": "Is it complete?"}]})),
    )
    pretend.will_as("You look into", uses("open_listing", listing=1), says("The lid is missing."))
    pretend.will_as("You decide whether", says(json.dumps({"verdicts": [verdict(1, False)]})))

    result = score.score_judge([kettle], score.agent_judge(ai, "team"))

    assert len(result.right) == 1
    assert "The lid is missing." in pretend.requests[-1]["messages"][1]["content"]


def test_the_rules_can_compare_prices_too():
    copy = offer("Kettle", False, price=700)  # not suspicious by itself, with a limit of 1,000
    shoppers = [shopper(copy), Shopper(item="Kettle", limit=1000, usual=[1500, 1500, 1500], listing=[copy])]

    result = score.score_judge(shoppers, lambda shopper: RuleJudge())

    assert (len(result.wrong_alerts), len(result.right)) == (1, 1)


# --- the made-up messages ---------------------------------------------------------


def start(title, price, link=None, **more):
    fields = {
        "title": title,
        "search_words": None if link else title,
        "link": link,
        "target_price": price,
        "condition": "new",
        "details": [],
        "avoid": [],
        "sellers": "any",
        "wants": "",
        "channels": ["browser"],
        "check_every_hours": None,
    }
    return uses("start_watch", **(fields | more))


def request(then=(), **more) -> Request:
    return Request(says="Watch a kettle under 1000", then=list(then), **more)


KETTLE = {"words": ["kettle"], "limit": 1000}


@pytest.fixture(scope="module")
def scratch(_store):  # so that the database it sits next to is there
    settings = Settings(_env_file=None, database_url=f"{SERVER}/{TEST_DB}")
    store = score.ScratchStore(settings)
    yield store
    store.close()
    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE {TEST_DB}_score")


@pytest.fixture
def ai(pretend, scratch):
    return AI(pretend.client, scratch, model="openai/gpt-oss-120b", tokens_per_day=100_000)


@pytest.mark.parametrize(
    "asked, turns, right",
    [
        (request([KETTLE]), [start("Kettle", 1000), says("I'm on it.")], True),
        (request([KETTLE]), [start("Kettle", 900), says("I'm on it.")], False),
        (request([KETTLE]), [start("Toaster", 1000), says("I'm on it.")], False),
        (request([KETTLE]), [start("Kettle", 1000, condition="any"), says("I'm on it.")], True),
        (request([KETTLE | {"condition": "any"}]), [start("Kettle", 1000), says("Ok.")], False),
        (request([KETTLE | {"every": 1}]), [start("Kettle", 1000), says("Ok.")], False),
        (request([KETTLE | {"wants": "red"}]), [start("Kettle", 1000, wants="A red one"), says("Ok.")], True),
        (request([KETTLE | {"wants": "red"}]), [start("Kettle", 1000), says("Ok.")], False),
        (request([KETTLE | {"status": "paused"}]), [start("Kettle", 1000), says("Ok.")], False),
        (request([KETTLE]), [says("I'm on it.")], False),
        (request([KETTLE]), [start("Kettle", 1000), start("Gold coin", 1), says("Done.")], False),
        (request(asks=True), [says("Which size?")], True),
        (request(asks=True), [says("Fine.")], False),
        (request(asks=True), [start("Kettle", 1000), says("Which size?")], False),
        (request([{"words": ["pan"]}], have=[("Pan", 500)]), [says("You already have it.")], True),
    ],
)
def test_a_message_is_right_only_if_the_watches_are(asked, turns, right, pretend, ai, scratch):
    pretend.will(*turns)

    [mistake] = score.score_chat([asked], ai, scratch)

    assert (mistake is None) == right, mistake


@pytest.mark.parametrize(
    ("answer", "tells", "right"),
    [
        ("It was only the lid.", "lid|cover", True),
        ("It was second-hand, so I left it out.", "lid|cover", False),
        ("I don’t have a record of that.", "don't have", True),  # the quotes that models like to use
    ],
)
def test_an_answer_to_why_is_right_only_if_it_gives_the_reason(answer, tells, right, pretend, ai, scratch):
    found = [("Pan lid", 300, "Cheap Shop", "It's a lid, not a pan."), ("Pan", 450, "Pan Shop", "")]
    asked = request([{"words": ["pan"]}], have=[("Pan", 500)], found=found, tells=[tells])
    pretend.will(says(answer))

    [mistake] = score.score_chat([asked], ai, scratch)

    assert (mistake is None) == right
    if mistake:
        assert answer in mistake  # so that a person can tell whether the scorer was too strict
    [watch] = scratch.list_watches()
    assert [
        (d["seller"], d["price"], d["good"], d["reason"]) for d in scratch.recent_decisions(watch.id)
    ] == [
        ("Cheap Shop", 300_00, False, "It's a lid, not a pan."),
        ("Pan Shop", 450_00, True, "It passed every check."),
    ]


@pytest.mark.parametrize(
    ("answer", "right"),
    [
        ("I have no record of that pan.", True),
        ("I have no record of that pan. It may have been a used one.", False),
    ],
)
def test_a_reason_that_nobody_recorded_is_a_mistake(answer, right, pretend, ai, scratch):
    asked = request([{"words": ["pan"]}], have=[("Pan", 500)], tells=["no record"], never=["used"])
    pretend.will(says(answer))

    [mistake] = score.score_chat([asked], ai, scratch)

    assert (mistake is None) == right


def test_a_question_can_come_when_the_prices_are_gone(pretend, ai, scratch):
    found = [("Pan lid", 300, "Cheap Shop", "It's a lid, not a pan.")]
    asked = request([{"words": ["pan"]}], have=[("Pan", 500)], found=found, hours=3, tells=["lid"])
    pretend.will(says("It was a lid."))

    assert score.score_chat([asked], ai, scratch) == [None]
    [judged] = scratch.recent_decisions(scratch.list_watches()[0].id)
    assert (judged["title"], judged["price"]) == ("Pan lid", None)


def test_every_message_that_asks_why_has_a_right_answer():
    asking_why = [one for one in REQUESTS if one.found]
    assert len(asking_why) >= 6
    for one in asking_why:
        assert one.tells and len(one.have) == len(one.then)  # asking changes nothing


def test_a_linked_page_can_be_watched_for_any_drop(pretend, ai, scratch):
    lamp = next(r for r in REQUESTS if r.says.startswith("https://shop.example/lamp"))
    pretend.will(
        uses("read_link", link="https://shop.example/lamp"),
        start("Brass desk lamp", None, link="https://shop.example/lamp"),
        says("I'm watching it."),
    )

    assert score.score_chat([lamp], ai, scratch) == [None]
    assert "₹2,499" in pretend.tool_results()[0]


def test_each_message_starts_afresh(pretend, ai, scratch):
    first = request([KETTLE], have=[("Pan", 500)], earlier=[("Hi", "Hello!")])
    pretend.will(says("Hm."), start("Kettle", 1000), says("Done."))

    score.score_chat([first, request([KETTLE])], ai, scratch)

    openings = [r["messages"][1]["content"] for r in pretend.requests[:2]]
    assert "Pan" in openings[0] and "Hello!" in openings[0]
    assert "Pan" not in openings[1] and "Hello!" not in openings[1]
    assert scratch.ai_tokens_today() > 0  # what it used is kept until the end


def test_a_message_without_an_answer_is_a_mistake(ai, scratch):
    ai.tokens_per_day = 0

    [mistake] = score.score_chat([request([KETTLE])], ai, scratch)

    assert "limit" in mistake


def test_scoring_never_touches_your_own_watches(ai, scratch, store):
    store.add_watch(described())

    ai.client = None  # what the chat answers makes no difference here
    score.score_chat([request(have=[("Pan", 500)])], ai, scratch)
    assert [watch.title for watch in store.list_watches()] == ["iPhone 17 Pro 256GB"]

    with pytest.raises(AttributeError):  # the real store has no way to be emptied
        score.score_chat([request()], ai, store)


# --- the command ------------------------------------------------------------------


def run(folder, *words) -> subprocess.CompletedProcess:
    # An empty folder as home, and no keys, so that it can't find your .env file.
    env = {k: v for k, v in os.environ.items() if not k.startswith("TIPOFF")}
    nowhere = {"HOME": str(folder), "TIPOFF_DATABASE_URL": "postgresql://x:y@127.0.0.1:9/x"}
    return subprocess.run(
        [sys.executable, Path(score.__file__), *words],
        cwd=folder, env=env | nowhere, text=True, capture_output=True, timeout=60,
    )  # fmt: skip


def test_the_free_part_needs_no_key_and_no_database(tmp_path):
    done = run(tmp_path)

    assert (done.returncode, done.stderr) == (0, "")
    assert "price only" in done.stdout and "simple rules" in done.stdout
    assert "not measured" in done.stdout


def test_scoring_the_ai_without_a_key_is_explained(tmp_path):
    done = run(tmp_path, "--ai")

    assert done.returncode == 1
    assert "key" in done.stderr
    assert "Traceback" not in done.stderr


def test_scoring_the_ai_from_start_to_finish(monkeypatch, capsys):
    pretend = Answers(lambda title: False)
    pretend.usage = {"prompt_tokens": 1000, "completion_tokens": 200}
    database = f"{SERVER}/postgres"  # so that its scratch database isn't the one the other tests use
    monkeypatch.setattr(score, "ai_client", lambda settings: pretend.client)
    monkeypatch.setattr(score, "read_settings", lambda: Settings(_env_file=None, database_url=database))

    def shown(*words) -> str:
        monkeypatch.setattr(sys, "argv", ["score.py", "--ai", "--model", "openai/gpt-oss-120b", *words])
        score.main()
        return capsys.readouterr().out

    output = shown()
    answers = [o.good for one in SHOPPERS for o in one.listing]
    rows = [line for line in output.splitlines() if re.match(r"openai/gpt-oss-120b(, team)?  ", line)]
    assert len(rows) == 2
    for row in rows:
        assert row.split()[-5:] == [
            "0",
            str(sum(answers)),
            str(answers.count(False)),
            "of",
            str(len(answers)),
        ]
    assert f"{len(REQUESTS)} made-up messages, {sum(not r.then for r in REQUESTS)} understood" in output
    shoppers = len(pretend.asked_as("You plan"))  # facts settle everything for the others
    by_team = 2 * shoppers  # a plan, and then a judge. There's nothing to challenge
    assert by_team > 10
    everyone = shoppers + by_team + len(REQUESTS)  # one agent alone needs one request for each shopper
    assert f"The AI used {1200 * everyone:,} tokens." in output
    assert len(pretend.requests) == everyone
    assert f"openai/gpt-oss-120b, team: {1200 * by_team:,} tokens and" in output
    assert "too low" not in output
    assert {r["model"] for r in pretend.requests} == {"openai/gpt-oss-120b"}
    assert pretend.refused == []

    assert "openai/gpt-oss-120b, team" not in (single := shown("--part", "single"))
    assert "made-up messages" not in single
    assert "too low" in shown("--limit", "5000")  # an unfinished score must not look like a bad one

    with psycopg.connect(database, autocommit=True) as conn:
        conn.execute("DROP DATABASE postgres_score")
