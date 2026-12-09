-- Multi-user schema: the bank account number is the primary identifier for
-- everything in this database. There is no Supabase Auth, no login, and no
-- row level security anywhere in this migration -- the backend connects
-- with the service_role key (which bypasses RLS) and this app has no
-- end-user session to enforce row ownership against. That is an explicit,
-- accepted trade-off for a learning/practice project, not a production
-- posture: anyone who can reach this API can read or write any account's
-- data by account number alone.

create extension if not exists pgcrypto;

create table public.accounts (
    account_number text primary key check (account_number ~ '^[A-Za-z0-9]{4,34}$'),
    first_seen_at timestamptz not null default now(),
    last_statement_at timestamptz,
    total_statements integer not null default 0 check (total_statements >= 0),
    latest_risk_tier text check (latest_risk_tier in ('LOW', 'MEDIUM', 'HIGH')),
    latest_credit_score integer check (latest_credit_score between 0 and 100),
    created_at timestamptz not null default now()
);

create table public.bank_statements (
    id uuid primary key default gen_random_uuid(),
    account_number text not null references public.accounts(account_number) on delete cascade,
    original_filename text not null,
    uploaded_at timestamptz not null default now(),
    transaction_count integer not null default 0 check (transaction_count >= 0),
    analysis_period_start date,
    analysis_period_end date,
    status text not null default 'COMPLETED' check (status in ('COMPLETED', 'FAILED')),
    error_message text,
    total_credits numeric(18, 2),
    total_debits numeric(18, 2),
    average_monthly_balance numeric(18, 2),
    balance_status text check (balance_status in ('RELIABLE', 'PARTIAL', 'INSUFFICIENT_DATA')),
    recurring_monthly_income numeric(18, 2),
    observed_monthly_emi numeric(18, 2),
    observed_foir_percent numeric(7, 4),
    risk_flag_count integer not null default 0 check (risk_flag_count >= 0),
    low_balance_episode_count integer not null default 0 check (low_balance_episode_count >= 0),
    ai_short_report text,
    ai_short_report_status text,
    ai_model text,
    created_at timestamptz not null default now()
);

create table public.transactions (
    id uuid primary key default gen_random_uuid(),
    statement_id uuid not null references public.bank_statements(id) on delete cascade,
    account_number text not null references public.accounts(account_number) on delete cascade,
    transaction_date date not null,
    value_date date,
    description text not null,
    debit numeric(18, 2) not null default 0 check (debit >= 0),
    credit numeric(18, 2) not null default 0 check (credit >= 0),
    unclassified_amount numeric(18, 2) check (unclassified_amount is null or unclassified_amount >= 0),
    closing_balance numeric(18, 2),
    transaction_type text not null check (transaction_type in ('DEBIT', 'CREDIT', 'UNKNOWN')),
    category text not null default 'UNKNOWN',
    subcategory text,
    counterparty text,
    payment_reference text,
    source_page integer,
    extraction_method text not null,
    classification_confidence numeric(5, 4) check (classification_confidence between 0 and 1),
    classification_source text not null default 'PENDING_REVIEW',
    classification_model text,
    classification_at timestamptz,
    is_recurring_candidate boolean not null default false,
    created_at timestamptz not null default now()
);

create table public.daily_balances (
    id uuid primary key default gen_random_uuid(),
    statement_id uuid not null references public.bank_statements(id) on delete cascade,
    balance_date date not null,
    closing_balance numeric(18, 2) not null,
    created_at timestamptz not null default now(),
    unique (statement_id, balance_date)
);

create table public.monthly_metrics (
    id uuid primary key default gen_random_uuid(),
    statement_id uuid not null references public.bank_statements(id) on delete cascade,
    month date not null,
    monthly_amb numeric(18, 2),
    days_observed integer,
    days_in_month integer,
    is_partial_period boolean,
    created_at timestamptz not null default now(),
    unique (statement_id, month)
);

create table public.income_sources (
    id uuid primary key default gen_random_uuid(),
    statement_id uuid not null references public.bank_statements(id) on delete cascade,
    source_type text not null,
    description_key text,
    average_amount numeric(18, 2) not null check (average_amount >= 0),
    confidence numeric(5, 4) check (confidence between 0 and 1),
    evidence jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now()
);

create table public.loan_obligations (
    id uuid primary key default gen_random_uuid(),
    statement_id uuid not null references public.bank_statements(id) on delete cascade,
    lender_name text,
    estimated_monthly_emi numeric(18, 2) not null check (estimated_monthly_emi >= 0),
    confidence numeric(5, 4) check (confidence between 0 and 1),
    status text not null default 'OBSERVED',
    evidence jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now()
);

create table public.risk_flags (
    id uuid primary key default gen_random_uuid(),
    statement_id uuid not null references public.bank_statements(id) on delete cascade,
    flag_type text not null,
    severity text not null check (severity in ('LOW', 'MEDIUM', 'HIGH')),
    transaction_id uuid references public.transactions(id) on delete set null,
    amount numeric(18, 2),
    detection_date date,
    description text not null,
    evidence jsonb not null default '{}'::jsonb,
    confidence numeric(5, 4) check (confidence between 0 and 1),
    detection_rule text not null,
    status text not null default 'OPEN',
    created_at timestamptz not null default now()
);

create table public.unusual_transactions (
    id uuid primary key default gen_random_uuid(),
    statement_id uuid not null references public.bank_statements(id) on delete cascade,
    transaction_id uuid references public.transactions(id) on delete set null,
    severity text not null check (severity in ('LOW', 'MEDIUM', 'HIGH')),
    reason text not null,
    confidence numeric(5, 4) check (confidence between 0 and 1),
    source text not null default 'GEMINI_AI_ADVISORY',
    created_at timestamptz not null default now()
);

-- Each row is one distinct dip below the configured threshold (consecutive
-- low-balance days collapsed into a single episode) -- see
-- backend/app/engines/balance_engine.py:detect_low_balance_episodes().
create table public.low_balance_episodes (
    id uuid primary key default gen_random_uuid(),
    statement_id uuid not null references public.bank_statements(id) on delete cascade,
    account_number text not null references public.accounts(account_number) on delete cascade,
    start_date date not null,
    end_date date not null,
    day_count integer not null check (day_count > 0),
    minimum_balance numeric(18, 2) not null,
    created_at timestamptz not null default now()
);

-- One row per statement: the rule-based credit-risk tier and score (never
-- produced by an LLM -- see backend/app/engines/trust_engine.py), plus the
-- optional Gemini-written narrative for that same tier.
create table public.credit_assessments (
    id uuid primary key default gen_random_uuid(),
    statement_id uuid not null unique references public.bank_statements(id) on delete cascade,
    account_number text not null references public.accounts(account_number) on delete cascade,
    status text not null check (status in ('ASSESSED', 'INSUFFICIENT_DATA')),
    risk_tier text check (risk_tier in ('LOW', 'MEDIUM', 'HIGH')),
    score integer check (score between 0 and 100),
    basis text not null default 'RULE_BASED',
    factors jsonb not null default '[]'::jsonb,
    ai_conclusion_status text,
    ai_conclusion_model text,
    ai_conclusion_text text,
    ai_key_reasons jsonb not null default '[]'::jsonb,
    warnings jsonb not null default '[]'::jsonb,
    created_at timestamptz not null default now()
);

create index bank_statements_account_idx on public.bank_statements(account_number, uploaded_at desc);
create index transactions_statement_idx on public.transactions(statement_id, transaction_date);
create index transactions_account_idx on public.transactions(account_number);
create index risk_flags_statement_idx on public.risk_flags(statement_id, severity);
create index unusual_transactions_statement_idx on public.unusual_transactions(statement_id);
create index low_balance_episodes_statement_idx on public.low_balance_episodes(statement_id);
create index low_balance_episodes_account_idx on public.low_balance_episodes(account_number);
create index credit_assessments_account_idx on public.credit_assessments(account_number, created_at desc);

-- The backend talks to Postgres exclusively as service_role (no RLS, no
-- other credential is ever used -- see the header comment above). A fresh
-- Supabase project does not grant service_role privileges on tables
-- created through the SQL editor automatically, so this has to be
-- explicit, both for the tables created above and for anything created by
-- a future migration in this schema.
grant usage on schema public to service_role;
grant select, insert, update, delete on all tables in schema public to service_role;
grant usage, select on all sequences in schema public to service_role;
alter default privileges in schema public grant select, insert, update, delete on tables to service_role;
alter default privileges in schema public grant usage, select on sequences to service_role;
