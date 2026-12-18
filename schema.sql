create extension if not exists pgcrypto;
create table if not exists public.reports (
  id text primary key default encode(gen_random_bytes(24), 'hex'),
  report jsonb not null,
  created_at timestamptz not null default now()
);
alter table public.reports enable row level security;
-- No client policies: all access is through the server-side Supabase secret key.

-- Meeting-morning emails, sent by the scheduled GitHub Actions job (scripts/send_scheduled_emails.py).
create table if not exists public.scheduled_emails (
  id bigint generated always as identity primary key,
  report_id text not null references public.reports(id) on delete cascade,
  recipient text not null,
  send_on date not null,
  sent_at timestamptz,
  last_error text,
  created_at timestamptz not null default now()
);
create index if not exists scheduled_emails_due_idx on public.scheduled_emails (send_on) where sent_at is null;
alter table public.scheduled_emails enable row level security;
-- No client policies: all access is through the server-side Supabase secret key.
