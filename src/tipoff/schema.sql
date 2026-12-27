-- Everything Tipoff remembers. Safe to run again: it only creates what's missing.

-- People with an account. Without accounts it's empty, and everything belongs to nobody in particular.
CREATE TABLE IF NOT EXISTS people (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email      text        NOT NULL UNIQUE,              -- in small letters
    password   bytea       NOT NULL,                     -- scrambled
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS sessions (
    token      bytea PRIMARY KEY,                        -- a hash of the cookie
    person_id  bigint      NOT NULL REFERENCES people ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS sessions_of ON sessions (person_id);
CREATE TABLE IF NOT EXISTS mail_links (
    token      bytea PRIMARY KEY,                        -- a hash of what's in the link
    email      text        NOT NULL,
    used       boolean     NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS watches (
    id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind              text        NOT NULL DEFAULT 'shopping',   -- or flight, hotel, event
    title             text        NOT NULL,
    query             text,                              -- set when the item was described in words
    url               text,                              -- set when a link was pasted
    details           jsonb       NOT NULL DEFAULT '[]', -- what must be true: [{"name": …, "value": …}]
    avoid             text[]      NOT NULL DEFAULT '{}', -- words that rule a listing out
    wants             text        NOT NULL DEFAULT '',   -- softer wishes in plain words, for the judge
    condition         text        NOT NULL CHECK (condition IN ('new', 'any')),
    sellers           text        NOT NULL DEFAULT 'any',         -- or 'known': only big shops
    target_price      bigint,                            -- in paise; empty means "any drop"
    currency          text        NOT NULL,
    channels          text[]      NOT NULL,
    check_every_hours int         NOT NULL,
    origin            text        NOT NULL DEFAULT '',   -- these six are for flights, hotels and events
    place             text        NOT NULL DEFAULT '',
    starts_on         date,
    ends_on           date,
    people            int         NOT NULL DEFAULT 1,
    nonstop           boolean     NOT NULL DEFAULT false,
    status            text        NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused', 'stopped')),
    next_check_at     timestamptz NOT NULL DEFAULT now(),
    last_check_at     timestamptz,
    failures          int         NOT NULL DEFAULT 0,    -- failed checks in a row
    last_error        text,
    lock              uuid,                              -- which check holds this watch right now
    locked_until      timestamptz,
    created_at        timestamptz NOT NULL DEFAULT now(),
    picture           text,                              -- its web address, for a pasted page
    CHECK ((query IS NULL) <> (url IS NULL))
);
CREATE INDEX IF NOT EXISTS watches_due ON watches (next_check_at) WHERE status = 'active';

-- The product pages of big shops that fit a watch, and what each one showed the last time.
CREATE TABLE IF NOT EXISTS pages (
    id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    watch_id  bigint      NOT NULL REFERENCES watches ON DELETE CASCADE,
    shop      text        NOT NULL,
    url       text        NOT NULL,
    title     text        NOT NULL,
    picture   text        NOT NULL,
    fits      boolean     NOT NULL,                      -- false: it turned out to sell something else
    price     bigint      NOT NULL,
    available boolean     NOT NULL,
    seen_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (watch_id, url)
);

-- Price history, only where it's allowed: pasted pages, big shops, flights and hotels. Not Shopify's catalog.
CREATE TABLE IF NOT EXISTS prices (
    watch_id  bigint      NOT NULL REFERENCES watches ON DELETE CASCADE,
    page_id   bigint      REFERENCES pages ON DELETE CASCADE,  -- empty: the watch's own price, the best one
    price     bigint,                                    -- empty before an event's tickets have a price
    available boolean     NOT NULL,
    seen_at   timestamptz NOT NULL DEFAULT now()
);

-- One message to the person, about one or more good listings.
CREATE TABLE IF NOT EXISTS alerts (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    watch_id   bigint      NOT NULL REFERENCES watches ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    read_at    timestamptz
);

-- What the judge said about each listing, good or bad.
CREATE TABLE IF NOT EXISTS decisions (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    watch_id     bigint      NOT NULL REFERENCES watches ON DELETE CASCADE,
    alert_id     bigint      REFERENCES alerts ON DELETE CASCADE,
    fingerprint  text        NOT NULL,
    good         boolean     NOT NULL,
    reason       text        NOT NULL,
    check_first  text        NOT NULL DEFAULT '',        -- for a good one: what to look at before paying
    evidence     jsonb       NOT NULL DEFAULT '[]',      -- [{"about": …, "verdict": …, "says": …}]
    judged_by    text        NOT NULL,
    source       text        NOT NULL,
    url          text        NOT NULL,
    title        text,                                   -- wiped after 24 hours for catalog items
    seller       text,                                   -- same
    price        bigint,                                 -- wiped after 10 minutes for catalog items
    currency     text        NOT NULL,
    decided_at   timestamptz NOT NULL DEFAULT now(),
    last_seen_at timestamptz NOT NULL DEFAULT now(),
    offer_id     text,                                   -- what stays the same when the price changes
    level        smallint,                               -- how far under the limit, in steps of 5%. Kept for
                                                         -- catalog items, whose price can't be
    price_now    bigint,                                 -- from Google: its price when it was last found
    picture      text                                    -- its web address. Empty for catalog items
);
CREATE INDEX IF NOT EXISTS decisions_seen ON decisions (watch_id, fingerprint);

-- What each check did, step by step. The page shows it, also while the check is still going.
CREATE TABLE IF NOT EXISTS runs (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    watch_id    bigint      NOT NULL REFERENCES watches ON DELETE CASCADE,
    started_at  timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    steps       jsonb       NOT NULL DEFAULT '[]',       -- [{"about", "who", "says", "state"}]
    looked      int         NOT NULL DEFAULT 0,          -- at how many listings
    failed      boolean     NOT NULL DEFAULT false,
    outcome     text        NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS runs_of ON runs (watch_id, id);

-- The programs that check in the background. Each one signs in, and says when it will be back.
CREATE TABLE IF NOT EXISTS workers (
    name    text PRIMARY KEY,
    seen_at timestamptz NOT NULL DEFAULT now(),
    back_at timestamptz NOT NULL
);

-- Sending an alert to one channel. Each channel succeeds or fails on its own.
CREATE TABLE IF NOT EXISTS deliveries (
    alert_id    bigint      NOT NULL REFERENCES alerts ON DELETE CASCADE,
    channel     text        NOT NULL,
    status      text        NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting', 'sent', 'failed')),
    attempts    int         NOT NULL DEFAULT 0,
    next_try_at timestamptz NOT NULL DEFAULT now(),
    last_error  text,
    sent_at     timestamptz,
    PRIMARY KEY (alert_id, channel)
);

-- Every AI call and how much it used, so the daily limit can be enforced.
CREATE TABLE IF NOT EXISTS ai_runs (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    purpose       text        NOT NULL,
    model         text        NOT NULL,
    input_tokens  int         NOT NULL,
    output_tokens int         NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now()
);

-- The product lists that big shops publish: only addresses, and the name in each in plain words.
CREATE TABLE IF NOT EXISTS shop_lists (
    shop      text PRIMARY KEY,
    asked_at  timestamptz,                               -- the last try
    loaded_at timestamptz,                               -- the last one that worked
    problem   text NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS shop_pages (
    url  text PRIMARY KEY,
    shop text NOT NULL REFERENCES shop_lists ON DELETE CASCADE,
    name text NOT NULL
);
CREATE INDEX IF NOT EXISTS shop_pages_shop ON shop_pages (shop);

-- Since when each shop's web address exists. Empty if the registry didn't say.
CREATE TABLE IF NOT EXISTS sites (
    address       text PRIMARY KEY,
    registered_on date,
    asked_at      timestamptz NOT NULL DEFAULT now()
);

-- What was said in the chat. Search results aren't kept, only what each side said.
CREATE TABLE IF NOT EXISTS chat_messages (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    role       text        NOT NULL CHECK (role IN ('person', 'tipoff')),
    text       text        NOT NULL,
    steps      text[]      NOT NULL DEFAULT '{}',        -- what the agent did before answering
    created_at timestamptz NOT NULL DEFAULT now()
);

-- A chat message that's being worked on, or that waits for a yes. LangGraph's own tables hold the rest of it,
-- under the same id. They know nothing about people, so the trigger empties them whenever a row here goes.
CREATE TABLE IF NOT EXISTS chat_runs (
    id         text PRIMARY KEY DEFAULT gen_random_uuid()::text,
    person_id  bigint      REFERENCES people ON DELETE CASCADE,
    asked      text        NOT NULL,                     -- the person's message
    steps      text[]      NOT NULL DEFAULT '{}',
    questions  jsonb,                                    -- what the person has to say yes to
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS chat_runs_of ON chat_runs (person_id);

CREATE OR REPLACE FUNCTION forget_checkpoints() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF to_regclass('checkpoint_writes') IS NOT NULL THEN -- LangGraph creates its tables at the first chat
        DELETE FROM checkpoints WHERE thread_id = OLD.id;
        DELETE FROM checkpoint_blobs WHERE thread_id = OLD.id;
        DELETE FROM checkpoint_writes WHERE thread_id = OLD.id;
    END IF;
    RETURN NULL;
END $$;
CREATE OR REPLACE TRIGGER forget_checkpoints AFTER DELETE ON chat_runs
    FOR EACH ROW EXECUTE FUNCTION forget_checkpoints();

-- Columns added later, for a database that already had these tables.
ALTER TABLE watches ADD COLUMN IF NOT EXISTS picture text;
ALTER TABLE decisions ADD COLUMN IF NOT EXISTS check_first text NOT NULL DEFAULT '';
ALTER TABLE watches ADD COLUMN IF NOT EXISTS kind text NOT NULL DEFAULT 'shopping';
ALTER TABLE watches ADD COLUMN IF NOT EXISTS origin text NOT NULL DEFAULT '';
ALTER TABLE watches ADD COLUMN IF NOT EXISTS place text NOT NULL DEFAULT '';
ALTER TABLE watches ADD COLUMN IF NOT EXISTS starts_on date;
ALTER TABLE watches ADD COLUMN IF NOT EXISTS ends_on date;
ALTER TABLE watches ADD COLUMN IF NOT EXISTS people int NOT NULL DEFAULT 1;
ALTER TABLE watches ADD COLUMN IF NOT EXISTS nonstop boolean NOT NULL DEFAULT false;
ALTER TABLE prices ALTER COLUMN price DROP NOT NULL;
ALTER TABLE ai_runs DROP COLUMN IF EXISTS cost_usd;  -- from when the AI wasn't free
ALTER TABLE decisions ADD COLUMN IF NOT EXISTS offer_id text;
ALTER TABLE decisions ADD COLUMN IF NOT EXISTS price_now bigint;
ALTER TABLE decisions ADD COLUMN IF NOT EXISTS picture text;
ALTER TABLE watches ADD COLUMN IF NOT EXISTS details jsonb NOT NULL DEFAULT '[]';
ALTER TABLE watches ADD COLUMN IF NOT EXISTS avoid text[] NOT NULL DEFAULT '{}';
ALTER TABLE watches ADD COLUMN IF NOT EXISTS sellers text NOT NULL DEFAULT 'any';
ALTER TABLE prices ADD COLUMN IF NOT EXISTS page_id bigint REFERENCES pages ON DELETE CASCADE;
ALTER TABLE prices DROP CONSTRAINT IF EXISTS prices_pkey;
CREATE UNIQUE INDEX IF NOT EXISTS prices_once ON prices (watch_id, page_id, seen_at) NULLS NOT DISTINCT;
ALTER TABLE decisions ADD COLUMN IF NOT EXISTS evidence jsonb NOT NULL DEFAULT '[]';
ALTER TABLE decisions ADD COLUMN IF NOT EXISTS level smallint;
ALTER TABLE watches ADD COLUMN IF NOT EXISTS person_id bigint REFERENCES people ON DELETE CASCADE;
ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS person_id bigint REFERENCES people ON DELETE CASCADE;
CREATE INDEX IF NOT EXISTS watches_of ON watches (person_id);
CREATE INDEX IF NOT EXISTS chat_messages_of ON chat_messages (person_id);
