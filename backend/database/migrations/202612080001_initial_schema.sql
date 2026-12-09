create extension if not exists pgcrypto;

create table if not exists public.bank_statements (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references auth.users(id) on delete cascade,
    original_filename text not null,
    storage_path text not null unique,
    status text not null default 'PENDING'
        check (status in ('PENDING', 'PROCESSING', 'COMPLETED', 'FAILED')),
    error_message text,
    transaction_count integer not null default 0 check (transaction_count >= 0),
    analysis_period_start date,
    analysis_period_end date,
    processed_at timestamptz,
    created_at timestamptz not null default now()
);

create table if not exists public.statement_pages (
    id uuid primary key default gen_random_uuid(),
    statement_id uuid not null references public.bank_statements(id) on delete cascade,
    page_number integer not null check (page_number > 0),
    extracted_text text not null,
    extraction_method text not null,
    created_at timestamptz not null default now(),
    unique (statement_id, page_number)
);

create table if not exists public.transactions (
    id uuid primary key default gen_random_uuid(),
    statement_id uuid not null references public.bank_statements(id) on delete cascade,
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

create table if not exists public.daily_balances (
    id uuid primary key default gen_random_uuid(),
    statement_id uuid not null references public.bank_statements(id) on delete cascade,
    balance_date date not null,
    closing_balance numeric(18, 2) not null,
    created_at timestamptz not null default now(),
    unique (statement_id, balance_date)
);

create table if not exists public.income_sources (
    id uuid primary key default gen_random_uuid(),
    statement_id uuid not null references public.bank_statements(id) on delete cascade,
    source_type text not null,
    description_key text,
    average_amount numeric(18, 2) not null check (average_amount >= 0),
    confidence numeric(5, 4) check (confidence between 0 and 1),
    evidence jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now()
);

create table if not exists public.loan_obligations (
    id uuid primary key default gen_random_uuid(),
    statement_id uuid not null references public.bank_statements(id) on delete cascade,
    lender_name text,
    estimated_monthly_emi numeric(18, 2) not null check (estimated_monthly_emi >= 0),
    confidence numeric(5, 4) check (confidence between 0 and 1),
    status text not null default 'OBSERVED',
    evidence jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now()
);

create table if not exists public.risk_flags (
    id uuid primary key default gen_random_uuid(),
    statement_id uuid not null references public.bank_statements(id) on delete cascade,
    flag_type text not null,
    severity text not null check (severity in ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')),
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

create table if not exists public.monthly_metrics (
    id uuid primary key default gen_random_uuid(),
    statement_id uuid not null references public.bank_statements(id) on delete cascade,
    month date not null,
    monthly_amb numeric(18, 2),
    metrics jsonb not null default '{}'::jsonb,
    created_at timestamptz not null default now(),
    unique (statement_id, month)
);

create table if not exists public.analysis_reports (
    id uuid primary key default gen_random_uuid(),
    statement_id uuid not null references public.bank_statements(id) on delete cascade,
    report jsonb not null,
    model_name text,
    created_at timestamptz not null default now()
);

create index if not exists bank_statements_user_created_idx on public.bank_statements(user_id, created_at desc);
create index if not exists statement_pages_statement_idx on public.statement_pages(statement_id, page_number);
create index if not exists transactions_statement_date_idx on public.transactions(statement_id, transaction_date desc);
create index if not exists transactions_statement_category_idx on public.transactions(statement_id, category);
create index if not exists risk_flags_statement_severity_idx on public.risk_flags(statement_id, severity, created_at desc);
create index if not exists analysis_reports_statement_created_idx on public.analysis_reports(statement_id, created_at desc);

alter table public.bank_statements enable row level security;
alter table public.statement_pages enable row level security;
alter table public.transactions enable row level security;
alter table public.daily_balances enable row level security;
alter table public.income_sources enable row level security;
alter table public.loan_obligations enable row level security;
alter table public.risk_flags enable row level security;
alter table public.monthly_metrics enable row level security;
alter table public.analysis_reports enable row level security;

create policy "owners access bank statements" on public.bank_statements
    for all to authenticated using (user_id = auth.uid()) with check (user_id = auth.uid());

create policy "owners access statement pages" on public.statement_pages
    for all to authenticated using (
        exists (select 1 from public.bank_statements s where s.id = statement_id and s.user_id = auth.uid())
    ) with check (
        exists (select 1 from public.bank_statements s where s.id = statement_id and s.user_id = auth.uid())
    );

create policy "owners access transactions" on public.transactions
    for all to authenticated using (
        exists (select 1 from public.bank_statements s where s.id = statement_id and s.user_id = auth.uid())
    ) with check (
        exists (select 1 from public.bank_statements s where s.id = statement_id and s.user_id = auth.uid())
    );

create policy "owners access daily balances" on public.daily_balances
    for all to authenticated using (
        exists (select 1 from public.bank_statements s where s.id = statement_id and s.user_id = auth.uid())
    ) with check (
        exists (select 1 from public.bank_statements s where s.id = statement_id and s.user_id = auth.uid())
    );

create policy "owners access income sources" on public.income_sources
    for all to authenticated using (
        exists (select 1 from public.bank_statements s where s.id = statement_id and s.user_id = auth.uid())
    ) with check (
        exists (select 1 from public.bank_statements s where s.id = statement_id and s.user_id = auth.uid())
    );

create policy "owners access loan obligations" on public.loan_obligations
    for all to authenticated using (
        exists (select 1 from public.bank_statements s where s.id = statement_id and s.user_id = auth.uid())
    ) with check (
        exists (select 1 from public.bank_statements s where s.id = statement_id and s.user_id = auth.uid())
    );

create policy "owners access risk flags" on public.risk_flags
    for all to authenticated using (
        exists (select 1 from public.bank_statements s where s.id = statement_id and s.user_id = auth.uid())
    ) with check (
        exists (select 1 from public.bank_statements s where s.id = statement_id and s.user_id = auth.uid())
    );

create policy "owners access monthly metrics" on public.monthly_metrics
    for all to authenticated using (
        exists (select 1 from public.bank_statements s where s.id = statement_id and s.user_id = auth.uid())
    ) with check (
        exists (select 1 from public.bank_statements s where s.id = statement_id and s.user_id = auth.uid())
    );

create policy "owners access analysis reports" on public.analysis_reports
    for all to authenticated using (
        exists (select 1 from public.bank_statements s where s.id = statement_id and s.user_id = auth.uid())
    ) with check (
        exists (select 1 from public.bank_statements s where s.id = statement_id and s.user_id = auth.uid())
    );

insert into storage.buckets (id, name, public, file_size_limit)
values ('bank-statements', 'bank-statements', false, 20971520)
on conflict (id) do update set public = false, file_size_limit = excluded.file_size_limit;

create policy "owners access private bank statement objects" on storage.objects
    for all to authenticated using (
        bucket_id = 'bank-statements' and (storage.foldername(name))[1] = auth.uid()::text
    ) with check (
        bucket_id = 'bank-statements' and (storage.foldername(name))[1] = auth.uid()::text
    );

grant usage on schema public to authenticated, service_role;
grant select, insert, update, delete on
    public.bank_statements,
    public.statement_pages,
    public.transactions,
    public.daily_balances,
    public.income_sources,
    public.loan_obligations,
    public.risk_flags,
    public.monthly_metrics,
    public.analysis_reports
to authenticated, service_role;
