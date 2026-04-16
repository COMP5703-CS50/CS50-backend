CREATE EXTENSION IF NOT EXISTS timescaledb;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS public.stocks (
    id UUID NOT NULL DEFAULT gen_random_uuid(),
    symbol TEXT NOT NULL UNIQUE,
    stock_name TEXT NULL,
    stock_exchange TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id)
);

CREATE TABLE IF NOT EXISTS public.financial_1h (
    id UUID NOT NULL DEFAULT gen_random_uuid(),
    stock_id UUID NOT NULL REFERENCES public.stocks (id),
    ts TIMESTAMPTZ NOT NULL,
    open DOUBLE PRECISION NOT NULL,
    high DOUBLE PRECISION NOT NULL,
    low DOUBLE PRECISION NOT NULL,
    close DOUBLE PRECISION NOT NULL,
    volume INTEGER NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id, ts),
    UNIQUE (stock_id, ts)
);

CREATE INDEX IF NOT EXISTS idx_financial_1h_stock_id_ts ON public.financial_1h (stock_id, ts);

SELECT create_hypertable('public.financial_1h', 'ts', if_not_exists => TRUE, migrate_data => TRUE);

CREATE TABLE IF NOT EXISTS public.financial_1m (
    id UUID NOT NULL DEFAULT gen_random_uuid(),
    stock_id UUID NOT NULL REFERENCES public.stocks (id),
    ts TIMESTAMPTZ NOT NULL,
    open DOUBLE PRECISION NOT NULL,
    high DOUBLE PRECISION NOT NULL,
    low DOUBLE PRECISION NOT NULL,
    close DOUBLE PRECISION NOT NULL,
    volume INTEGER NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id, ts),
    UNIQUE (stock_id, ts)
);

CREATE INDEX IF NOT EXISTS idx_financial_1m_stock_id_ts ON public.financial_1m (stock_id, ts);

SELECT create_hypertable('public.financial_1m', 'ts', if_not_exists => TRUE, migrate_data => TRUE);

CREATE TABLE IF NOT EXISTS public.financial_1y (
    id UUID NOT NULL DEFAULT gen_random_uuid(),
    stock_id UUID NOT NULL REFERENCES public.stocks (id),
    ts TIMESTAMPTZ NOT NULL,
    open DOUBLE PRECISION NOT NULL,
    high DOUBLE PRECISION NOT NULL,
    low DOUBLE PRECISION NOT NULL,
    close DOUBLE PRECISION NOT NULL,
    volume INTEGER NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id, ts),
    UNIQUE (stock_id, ts)
);

CREATE INDEX IF NOT EXISTS idx_financial_1y_stock_id_ts ON public.financial_1y (stock_id, ts);

SELECT create_hypertable('public.financial_1y', 'ts', if_not_exists => TRUE, migrate_data => TRUE);

CREATE TABLE IF NOT EXISTS public.detected_patterns (
    id UUID NOT NULL DEFAULT gen_random_uuid(),
    analysis_id TEXT NOT NULL,
    instrument TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    detected_at TIMESTAMPTZ NOT NULL,
    pattern TEXT NOT NULL,
    category TEXT NOT NULL,
    pattern_type TEXT NULL,
    window_start INTEGER NOT NULL,
    window_end INTEGER NOT NULL,
    confidence DOUBLE PRECISION NOT NULL,
    confirmed BOOLEAN NOT NULL DEFAULT TRUE,
    structure_detected BOOLEAN NOT NULL DEFAULT TRUE,
    signal JSON NOT NULL DEFAULT '{}'::json,
    pre_trend JSON NOT NULL DEFAULT '{}'::json,
    post_trend JSON NOT NULL DEFAULT '{}'::json,
    PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS idx_detected_patterns_instrument_detected_at
    ON public.detected_patterns (instrument, detected_at);
CREATE INDEX IF NOT EXISTS idx_detected_patterns_analysis_id
    ON public.detected_patterns (analysis_id);
CREATE INDEX IF NOT EXISTS idx_detected_patterns_category
    ON public.detected_patterns (category);

