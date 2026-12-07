-- Phase 4 step 5: headlines and FinBERT sentiment (CLAUDE.md rules 17 and 21).
--
-- Source decided with the user on 2026-12-07: the GDELT Project's DOC 2.0 API, whose terms allow
-- academic and commercial use with attribution (https://www.gdeltproject.org/about.html). Google
-- News RSS was rejected: its feed restricts use to "a personal feed reader".
--
-- Only the headline, publisher domain, URL and time are stored, never article text. Shared
-- reference data: written by jobs/news.py and jobs/sentiment.py, readable by signed-in users.

create table public.news_items (
  id            bigint generated always as identity primary key,
  security_id   uuid not null references public.securities (id) on delete cascade,
  url           text not null,
  title         text not null,
  source_domain text,
  published_at  timestamptz not null,           -- GDELT's "seendate": when it first saw the article (UTC)
  provider      text not null default 'GDELT',
  fetched_at    timestamptz not null default now(),
  unique (security_id, url)
);

create index news_items_security_time_idx on public.news_items (security_id, published_at desc);

alter table public.news_items enable row level security;
create policy news_items_select on public.news_items
  for select to authenticated using (true);

-- One row per headline per model. score = P(positive) - P(negative), in [-1, 1].
create table public.sentiment_scores (
  news_item_id bigint not null references public.news_items (id) on delete cascade,
  model        text not null,                   -- e.g. 'ProsusAI/finbert'
  positive     numeric(6, 5) not null,
  negative     numeric(6, 5) not null,
  neutral      numeric(6, 5) not null,
  label        text not null check (label in ('positive', 'negative', 'neutral')),
  score        numeric(6, 5) not null check (score between -1 and 1),
  scored_at    timestamptz not null default now(),
  primary key (news_item_id, model)
);

alter table public.sentiment_scores enable row level security;
create policy sentiment_scores_select on public.sentiment_scores
  for select to authenticated using (true);

-- Which (security, window) queries have been made, so the slow, rate-limited fetch can resume
-- and skip windows it already has. Internal to the jobs: RLS on, no policies.
create table public.news_fetches (
  security_id   uuid not null references public.securities (id) on delete cascade,
  window_start  date not null,
  window_end    date not null,
  articles_seen integer not null,               -- returned by GDELT
  kept          integer not null,               -- headline names the company
  fetched_at    timestamptz not null default now(),
  primary key (security_id, window_start, window_end)
);

alter table public.news_fetches enable row level security;
