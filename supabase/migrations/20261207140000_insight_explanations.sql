-- Phase 4 step 7: cache of Claude's plain-language explanations (CLAUDE.md rule 16).
--
-- Keyed by a hash of exactly what Claude was given (topic, prompt version, model, the facts), so the
-- same figures are never sent twice, and a changed figure (new prices, a new trade, a new day)
-- produces a new entry. Only answers that passed the number check are stored. User data: the
-- backend scopes every query by user_id (rule 13); RLS lets a user read only their own rows.

create table public.insight_explanations (
  id          bigint generated always as identity primary key,
  user_id     uuid not null references auth.users (id) on delete cascade,
  topic       text not null check (topic in ('health', 'suggestions', 'tax_timing', 'tax')),
  input_hash  text not null,                    -- sha256 hex of the canonical input
  model       text not null,
  summary     text not null,
  points      jsonb not null default '[]'::jsonb,
  attempts    smallint not null,                -- 2 = the first answer was rejected and rewritten
  created_at  timestamptz not null default now(),
  unique (user_id, input_hash)
);

create index insight_explanations_user_topic_idx on public.insight_explanations (user_id, topic, created_at desc);

alter table public.insight_explanations enable row level security;
create policy insight_explanations_select on public.insight_explanations
  for select to authenticated using (user_id = (select auth.uid()));
