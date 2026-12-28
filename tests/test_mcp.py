"""The MCP server: what another AI app can ask Tipoff, and what it can't do."""

import json
import os
import sys

import anyio
import psycopg
import pytest
from conftest import SERVER, TEST_DB, described, listing
from mcp import Client, StdioServerParameters

from tipoff.mcp_server import build, open_store
from tipoff.models import Decision, Problem
from tipoff.settings import Settings
from tipoff.store import Store

HERE = f"{SERVER}/{TEST_DB}"


def ask(server, tool: str, **inputs):
    """What an app gets back when its AI uses this tool."""

    async def talk():
        async with Client(server) as app:
            return await app.call_tool(tool, inputs)

    return anyio.run(talk)


def told(server, tool: str, **inputs):
    result = ask(server, tool, **inputs)
    assert not result.is_error, result.content
    return json.loads(result.content[0].text)


def decide(store, *decisions):
    store.finish_check(store.take_next_check(), list(decisions))


@pytest.fixture
def reader(store):
    """Tipoff's data as the server opens it."""
    opened = open_store(Settings(_env_file=None, database_url=HERE))
    yield opened
    opened.close()


@pytest.fixture
def server(reader):
    return build(reader)


def test_every_tool_says_that_it_only_reads(server):
    async def list_them():
        async with Client(server) as app:
            return (await app.list_tools()).tools

    tools = anyio.run(list_them)
    assert {tool.name for tool in tools} == {"list_watches", "explain_watch", "recent_deals", "turned_down"}
    assert all(tool.description and tool.annotations.read_only_hint for tool in tools)


def test_it_lists_the_watches(store, server):
    watch = store.add_watch(described(wants="Any colour"))
    [seen] = told(server, "list_watches")["watches"]
    assert (seen["watch"], seen["item"], seen["alert at"]) == (watch.id, "iPhone 17 Pro 256GB", "₹1,00,000")


def test_it_explains_why_a_watch_was_quiet(store, server):
    watch = store.add_watch(described())
    decide(store, Decision(listing(), False, "It looks like a case.", "rules"))
    explained = told(server, "explain_watch", watch=watch.id)
    [judged] = explained["turned down lately"]
    assert judged["reason"] == "It looks like a case."
    assert (judged["price"], judged["shop"]) == ("₹95,000", "Example Shop")
    assert explained["alerts sent lately"] == []
    assert explained["watch"]["alert at"] == "₹1,00,000"
    asked = told(server, "explain_watch", watch=watch.id, price=75_000)["the one they ask about"]
    assert "no record" in asked


def test_it_shows_recent_deals_and_what_was_turned_down(store, server):
    store.add_watch(described())
    good = Decision(
        listing(id="1", url="https://shop.example/1"), True, "It's the one.", "ai", "Unknown shop"
    )
    bad = Decision(listing(id="2", url="https://shop.example/2"), False, "It's a deposit.", "ai")
    decide(store, good, bad)

    [deal] = told(server, "recent_deals")
    assert (deal["reason"], deal["check first"]) == ("It's the one.", "Unknown shop")
    assert deal["link"] == "https://shop.example/1"
    [refused] = told(server, "turned_down")
    assert refused["reason"] == "It's a deposit."


def test_a_watch_that_does_not_exist_is_explained(server):
    result = ask(server, "explain_watch", watch=987)
    assert result.is_error
    assert "no watch number 987" in result.content[0].text


def test_a_mistake_inside_tipoff_stays_inside(reader, monkeypatch):
    monkeypatch.setattr(Store, "list_watches", lambda self: 1 / 0)
    result = ask(build(reader), "list_watches")
    assert result.is_error
    assert "division" not in result.content[0].text


def test_the_database_itself_refuses_changes(store, reader):
    """So a mistake in a tool, or a trick in a listing, still can't change anything."""
    watch = store.add_watch(described())
    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        reader.add_watch(described(title="Another", query="Another"))
    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        reader.change_watch(watch.id, status="stopped")
    assert [one.id for one in store.list_watches()] == [watch.id]


# --- whose data -------------------------------------------------------------------


@pytest.fixture
def two_people(store, sql):
    def person(email):
        return sql("INSERT INTO people (email, password) VALUES (%s, 'x') RETURNING id", email)[0]["id"]

    for name in ("ann", "ben"):
        store.of(person(f"{name}@example.com")).add_watch(described(title=f"{name}'s phone"))
    return store


@pytest.mark.parametrize("name", ["ann", "ben"])
def test_it_only_shows_one_persons_things(two_people, name):
    settings = Settings(_env_file=None, database_url=HERE, owner_email=f"{name.title()}@Example.com")
    reader = open_store(settings)
    try:
        assert [one["item"] for one in told(build(reader), "list_watches")["watches"]] == [f"{name}'s phone"]
        other = next(
            one.id for person in two_people_ids(two_people) for one in person if name not in one.title
        )
        assert ask(build(reader), "explain_watch", watch=other).is_error
    finally:
        reader.close()


def two_people_ids(store):
    with store.pool.connection() as conn:
        return [
            store.of(row["id"]).list_watches() for row in conn.execute("SELECT id FROM people").fetchall()
        ]


def test_an_unknown_owner_is_explained_instead_of_showing_nothing(store):
    with pytest.raises(Problem, match="TIPOFF_OWNER_EMAIL"):
        open_store(Settings(_env_file=None, database_url=HERE, owner_email="nobody@example.com"))


# --- the real program -------------------------------------------------------------


def test_an_app_can_start_it_and_talk_to_it(store, tmp_path):
    """The way Cursor does: as a program, over its input and output."""
    store.add_watch(described())
    clean = {k: v for k, v in os.environ.items() if not k.startswith("TIPOFF")}
    program = StdioServerParameters(
        command=sys.executable,
        args=["-m", "tipoff.cli", "mcp"],
        env=clean | {"HOME": str(tmp_path), "TIPOFF_DATABASE_URL": HERE},
        cwd=tmp_path,
    )
    [watch] = told(program, "list_watches")["watches"]
    assert watch["item"] == "iPhone 17 Pro 256GB"
