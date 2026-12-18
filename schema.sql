create extension if not exists pgcrypto;
create table if not exists public.reports (
  id text primary key default encode(gen_random_bytes(24), 'hex'),
  report jsonb not null,
  created_at timestamptz not null default now()
);
alter table public.reports enable row level security;
-- No client policies: all access is through the server-side Supabase secret key.
