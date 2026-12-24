-- Canonical Parquet warehouse views. Run this file from the repo root in any
-- DuckDB connection, e.g. duckdb -c ".read schema/warehouse_views.sql".

CREATE SCHEMA IF NOT EXISTS md;
CREATE OR REPLACE VIEW md.bar AS SELECT * FROM read_parquet('data/warehouse/2026_12_parquet/md/bar/**/*.parquet', hive_partitioning=true, union_by_name=true);

CREATE SCHEMA IF NOT EXISTS md;
CREATE OR REPLACE VIEW md.intraday_minute_meta AS SELECT * FROM read_parquet('data/warehouse/2026_12_parquet/md/intraday_minute_meta/**/*.parquet', hive_partitioning=true, union_by_name=true);

-- storage v3: physical md/intraday_minute no longer stores volume_shares/extra.
-- volume_shares = volume * volume_multiplier (exact for all 18,749,040 rows).
-- extra is rebuilt from md.intraday_minute_meta (per instrument/day ids + constants)
-- and avg_increment_raw (lag formula; first point from meta.first_avg_increment_raw).
CREATE OR REPLACE VIEW md.intraday_minute AS
WITH joined AS (
  SELECT s.*,
         s.volume * s.volume_multiplier AS volume_shares,
         m.raw_id, m.run_id, m.batch_id, m.minute_template, m.volume_raw_unit,
         m.first_avg_increment_raw
  FROM read_parquet('data/warehouse/2026_12_parquet/md/intraday_minute/**/*.parquet',
                    hive_partitioning=true, union_by_name=true) s
  LEFT JOIN read_parquet('data/warehouse/2026_12_parquet/md/intraday_minute_meta/**/*.parquet',
                         hive_partitioning=true, union_by_name=true) m
    ON s.instrument_id = m.instrument_id
   AND s.trade_date = m.trade_date
   AND s.source_protocol = m.source_protocol
),
calc AS (
  SELECT joined.*,
         CASE WHEN point_index > 0 THEN
           CAST(round((avg_price - lag(avg_price) OVER (
             PARTITION BY instrument_id, trade_date, source_protocol ORDER BY point_index)) * 10000) AS BIGINT)
         ELSE first_avg_increment_raw END AS avg_increment_raw
  FROM joined
)
SELECT instrument_id, market_key, point_index, minute_at, time_inferred, last_price, avg_price,
       volume, volume_unit, volume_multiplier, volume_shares, amount, source_protocol, batch_id,
       observed_at, quality,
       json_object('avg_increment_raw', avg_increment_raw,
                   'volume_raw_unit', volume_raw_unit,
                   'minute_template', minute_template,
                   'source_row_index', point_index,
                   '_raw_id', raw_id,
                   '_run_id', run_id,
                   '_batch_id', batch_id) AS extra,
       trade_date
FROM calc;

CREATE SCHEMA IF NOT EXISTS md;
CREATE OR REPLACE VIEW md.quote_snapshot AS SELECT * FROM read_parquet('data/warehouse/2026_12_parquet/md/quote_snapshot/**/*.parquet', hive_partitioning=true, union_by_name=true);

CREATE SCHEMA IF NOT EXISTS md;
CREATE OR REPLACE VIEW md.quote_metric AS SELECT * FROM read_parquet('data/warehouse/2026_12_parquet/md/quote_metric/**/*.parquet', hive_partitioning=true, union_by_name=true);

CREATE SCHEMA IF NOT EXISTS fund;
CREATE OR REPLACE VIEW fund.company_finance AS SELECT * FROM read_parquet('data/warehouse/2026_12_parquet/fund/company_finance/**/*.parquet', hive_partitioning=true, union_by_name=true);

CREATE SCHEMA IF NOT EXISTS fund;
CREATE OR REPLACE VIEW fund.corporate_action AS SELECT * FROM read_parquet('data/warehouse/2026_12_parquet/fund/corporate_action/**/*.parquet', hive_partitioning=true, union_by_name=true);

CREATE SCHEMA IF NOT EXISTS ref;
CREATE OR REPLACE VIEW ref.instrument AS SELECT * FROM read_parquet('data/warehouse/2026_12_parquet/ref/instrument/**/*.parquet', hive_partitioning=true, union_by_name=true);

CREATE SCHEMA IF NOT EXISTS ref;
CREATE OR REPLACE VIEW ref.market AS SELECT * FROM read_parquet('data/warehouse/2026_12_parquet/ref/market/**/*.parquet', hive_partitioning=true, union_by_name=true);

CREATE SCHEMA IF NOT EXISTS ref;
CREATE OR REPLACE VIEW ref.trading_day AS SELECT * FROM read_parquet('data/warehouse/2026_12_parquet/ref/trading_day/**/*.parquet', hive_partitioning=true, union_by_name=true);

CREATE SCHEMA IF NOT EXISTS ref;
CREATE OR REPLACE VIEW ref.trading_session AS SELECT * FROM read_parquet('data/warehouse/2026_12_parquet/ref/trading_session/**/*.parquet', hive_partitioning=true, union_by_name=true);

CREATE SCHEMA IF NOT EXISTS ops;
CREATE OR REPLACE VIEW ops.ingest_run AS SELECT * FROM read_parquet('data/warehouse/2026_12_parquet/ops/ingest_run/**/*.parquet', hive_partitioning=true, union_by_name=true);

CREATE SCHEMA IF NOT EXISTS ops;
CREATE OR REPLACE VIEW ops.raw_payload AS SELECT * FROM read_parquet('data/warehouse/2026_12_parquet/ops/raw_payload/**/*.parquet', hive_partitioning=true, union_by_name=true);

-- storage v2 governance tables (populated by tools/warehouse_admin.py backfill-manifest)
CREATE SCHEMA IF NOT EXISTS ops;
CREATE OR REPLACE VIEW ops.dataset_manifest AS SELECT * FROM read_parquet('data/warehouse/2026_12_parquet/ops/dataset_manifest/**/*.parquet', hive_partitioning=true, union_by_name=true);

CREATE SCHEMA IF NOT EXISTS ops;
CREATE OR REPLACE VIEW ops.schema_version AS SELECT * FROM read_parquet('data/warehouse/2026_12_parquet/ops/schema_version/**/*.parquet', hive_partitioning=true, union_by_name=true);

-- replay-only convenience view
CREATE OR REPLACE VIEW ops.replay_frames AS SELECT * FROM read_parquet('data/warehouse/2026_12_parquet/ops/raw_payload/parse_outcome=REPLAY_FRAME/**/*.parquet', hive_partitioning=true, union_by_name=true);

-- ============================================================================
-- K-line aggregation contract: STORE ONLY BASE PERIODS, DERIVE THE REST.
--
-- Stored base facts are `md.bar` freq='5m' and '1d', `md.intraday_minute`
-- (分时分钟点) and `md.trade_tick` second-precision trades (MAC SymbolTransaction).
-- No physical 1m/3m/5s/10m/15m/30m/60m/1w/1mo/1q/1y rows are persisted.
-- The views below derive every aggregatable period on read:
--   * 1m      <- md.intraday_minute (standard minute points; CLOSE_ONLY)
--   * 3m      <- md.bar_1m (CLOSE_ONLY, inherits the close-only quality)
--   * 5s      <- md.trade_tick (second-precision MAC trades; OHLCV)
--   * 10m/15m/30m/60m <- md.bar freq='5m', bucketed inside each trading session
--   * 1w/1mo/1q/1y    <- md.bar freq='1d'
--
-- Rules (implemented in the SQL below):
--   open = first child open, high = max(high), low = min(low), close = last child close;
--   volume/amount = sum children; bar_count = sum(bar_count);
--   is_complete = bool_and(child is_complete);
--   no cross-adjust_type or cross-trading-session aggregation;
--   intraday buckets are anchored to ref.trading_session start_time and do not
--   concatenate across the 11:30-13:00 lunch break;
--   daily-derived trade_date/bar_time = last trading day in the calendar bucket
--   (bar_time is that day 00:00:00, like the physical 1d rows);
--   extra.derived_from and extra.bucket_start document the derivation.
--
-- 5s needs second-level data: it cannot be derived from 1m/5m/1d bases.
-- `tools/ingest_second_ticks.py` fetches only the requested instrument-day's
-- MAC SymbolTransaction rows into md.trade_tick; md.bar_5s then aggregates
-- them in 5-second buckets (see the view comment below for boundary rules).
-- Without a requested trade_tick partition the 5s view is simply empty.
-- HTTP period=13 is the multi-second family: `times` is the interval in
-- seconds (5s means period=13,t=5; times=1 is about 3 seconds upstream).
-- The current warehouse has 0 rows of freq='5m' (only 1d is materialized), so
-- `md.bar_intraday_derived` returns no rows until the 5m base is backfilled;
-- the 1m/3m and 1w/1mo/1q/1y views work against today's rows.
-- ============================================================================

-- Canonical view over the second-precision tick partitions written by
-- tools/ingest_second_ticks.py.  Project the 22 contract columns explicitly:
-- the documented partition layout (year/month/trade_date) makes DuckDB expose
-- extra hive columns, which the md.bar_all UNION BY NAME does not need.
CREATE OR REPLACE VIEW md.trade_tick AS
SELECT
  instrument_id, market_key, trade_date, event_at, event_time_raw,
  time_basis, seq_in_day, seq_basis, row_ordinal, price, volume,
  volume_unit, volume_multiplier, volume_shares, side, side_raw,
  trade_count, source_protocol, batch_id, observed_at, quality, extra
FROM read_parquet('data/warehouse/2026_12_parquet/md/trade_tick/**/*.parquet',
                  hive_partitioning=true, union_by_name=true);

-- 5-second bars from second-precision trades (MAC SymbolTransaction).
--
-- Bucket convention: a bar labelled L covers [L-5s, L) -- the same half-open
-- convention TDX's seconds K-line uses for regular intraday times.  We use a
-- clean session-anchored variant instead of copying every upstream TDX edge
-- quirk:
--   * pre-open auction trades (before 09:30) fold into the first 09:30:05 bar;
--   * 09:30:00..11:30:00 bucket ends clamp at 11:30:00;
--   * 13:00:00..15:04:59 bucket ends clamp at 15:00:00, so the closing auction
--     printed just after 15:00 lands in the 15:00:00 bar;
--   * AFTER_HOURS (bs_flag=5) and the lunch gap are excluded;
--   * only time_basis='SECONDS_SINCE_MIDNIGHT' rows with known volume_shares
--     are used (standard minute-precision ticks never enter this view).
-- amount is the tick-level sum(price * volume_shares); bar_count is the number
-- of seconds-tick rows in the bucket (MAC rows are ~3s groups, not raw prints).
CREATE OR REPLACE VIEW md.bar_5s AS
WITH base AS (
  SELECT *
  FROM md.trade_tick
  WHERE event_at IS NOT NULL
    AND time_basis = 'SECONDS_SINCE_MIDNIGHT'
    AND side <> 'AFTER_HOURS'
    AND price IS NOT NULL
    AND volume_shares IS NOT NULL
    AND quality NOT IN ('SUSPECT', 'UNVERIFIED')
),
clock AS (
  SELECT *, CAST(date_diff('second', CAST(trade_date AS TIMESTAMP), event_at) AS BIGINT) AS sec_of_day
  FROM base
),
bucketed AS (
  SELECT *,
    CASE
      WHEN sec_of_day < 34200 THEN 34205
      WHEN sec_of_day <= 41400 THEN LEAST(CAST(floor(sec_of_day / 5) AS BIGINT) * 5 + 5, 41400)
      WHEN sec_of_day >= 46800 AND sec_of_day < 54300
        THEN LEAST(CAST(floor(sec_of_day / 5) AS BIGINT) * 5 + 5, 54000)
    END AS bucket_sec
  FROM clock
)
SELECT
  instrument_id,
  market_key,
  CAST(trade_date AS TIMESTAMP) + to_seconds(bucket_sec) AS bar_time,
  '5s'::VARCHAR AS freq,
  'none'::VARCHAR AS adjust_type,
  arg_min(price, event_at) AS open,
  max(price) AS high,
  min(price) AS low,
  arg_max(price, event_at) AS close,
  CAST(NULL AS DECIMAL(20,6)) AS pre_close,
  CAST(sum(volume_shares) AS BIGINT) AS volume,
  CAST(sum(price * volume_shares) AS DECIMAL(24,4)) AS amount,
  CAST(NULL AS DOUBLE) AS turnover_pct,
  CAST(NULL AS BIGINT) AS float_shares,
  CAST(NULL AS INTEGER) AS up_count,
  CAST(NULL AS INTEGER) AS down_count,
  CAST(count(*) AS INTEGER) AS bar_count,
  CAST(trade_date < CURRENT_DATE AS BOOLEAN) AS is_complete,
  'OHLC'::VARCHAR AS ohlc_quality,
  'derived.md.trade_tick[5s]'::VARCHAR AS source_protocol,
  CASE WHEN bool_and(quality = 'OK') THEN 'OK' ELSE 'PARTIAL' END AS quality,
  CAST(json_object('derived_from', 'md.trade_tick', 'bucket_seconds', 5,
                   'bucket_start', strftime(CAST(trade_date AS TIMESTAMP) + to_seconds(bucket_sec - 5),
                                            '%Y-%m-%dT%H:%M:%S')) AS JSON) AS extra,
  trade_date,
  CAST(year(trade_date) AS BIGINT) AS year
FROM bucketed
WHERE bucket_sec IS NOT NULL
GROUP BY instrument_id, market_key, trade_date, bucket_sec;

CREATE OR REPLACE VIEW md.bar_1m AS
WITH src AS (
  SELECT * FROM md.intraday_minute WHERE minute_at IS NOT NULL
)
SELECT
  instrument_id,
  market_key,
  CAST(minute_at + INTERVAL 1 MINUTE AS TIMESTAMP) AS bar_time,
  '1m'::VARCHAR AS freq,
  'none'::VARCHAR AS adjust_type,
  CAST(NULL AS DECIMAL(20,6)) AS open,
  CAST(NULL AS DECIMAL(20,6)) AS high,
  CAST(NULL AS DECIMAL(20,6)) AS low,
  CAST(arg_max(last_price, point_index) AS DECIMAL(20,6)) AS close,
  CAST(NULL AS DECIMAL(20,6)) AS pre_close,
  CAST(sum(volume_shares) AS BIGINT) AS volume,
  CAST(sum(amount) AS DECIMAL(24,4)) AS amount,
  CAST(NULL AS DOUBLE) AS turnover_pct,
  CAST(NULL AS BIGINT) AS float_shares,
  CAST(NULL AS INTEGER) AS up_count,
  CAST(NULL AS INTEGER) AS down_count,
  CAST(count(*) AS INTEGER) AS bar_count,
  CAST(trade_date < CURRENT_DATE AS BOOLEAN) AS is_complete,
  'CLOSE_ONLY'::VARCHAR AS ohlc_quality,
  'derived.md.intraday_minute'::VARCHAR AS source_protocol,
  CASE WHEN bool_and(quality = 'OK') THEN 'OK' ELSE 'PARTIAL' END AS quality,
  CAST(json_object('avg_price', arg_max(avg_price, point_index),
                   'time_inferred', bool_and(time_inferred),
                   'derived_from', 'md.intraday_minute') AS JSON) AS extra,
  CAST(trade_date AS DATE) AS trade_date,
  CAST(year(trade_date) AS BIGINT) AS year
FROM src
GROUP BY instrument_id, market_key, trade_date, minute_at;

CREATE OR REPLACE VIEW md.bar_3m AS
WITH base AS (
  SELECT * FROM md.bar_1m
),
sessions AS (
  SELECT market_key, session_date, start_time, end_time
  FROM ref.trading_session
  WHERE is_tradable AND is_primary
),
bucketed AS (
  SELECT b.*, b.trade_date + s.start_time AS session_start,
         CAST(floor((date_diff('minute', b.trade_date + s.start_time, b.bar_time) - 1) / 3) AS INTEGER) AS bucket_idx,
         b.trade_date + s.end_time AS session_end
  FROM base b
  JOIN sessions s
    ON s.market_key = b.market_key
   AND s.session_date = b.trade_date
   AND CAST(b.bar_time AS TIME) > s.start_time
   AND CAST(b.bar_time AS TIME) <= s.end_time
)
SELECT
  instrument_id,
  market_key,
  CAST(LEAST(session_start + to_minutes((bucket_idx + 1) * 3), session_end) AS TIMESTAMP) AS bar_time,
  '3m'::VARCHAR AS freq,
  adjust_type,
  CAST(NULL AS DECIMAL(20,6)) AS open,
  CAST(NULL AS DECIMAL(20,6)) AS high,
  CAST(NULL AS DECIMAL(20,6)) AS low,
  arg_max(close, bar_time) AS close,
  CAST(NULL AS DECIMAL(20,6)) AS pre_close,
  CAST(sum(volume) AS BIGINT) AS volume,
  CAST(sum(amount) AS DECIMAL(24,4)) AS amount,
  CAST(NULL AS DOUBLE) AS turnover_pct,
  CAST(NULL AS BIGINT) AS float_shares,
  CAST(NULL AS INTEGER) AS up_count,
  CAST(NULL AS INTEGER) AS down_count,
  CAST(sum(bar_count) AS INTEGER) AS bar_count,
  CAST(bool_and(is_complete) AS BOOLEAN) AS is_complete,
  'CLOSE_ONLY'::VARCHAR AS ohlc_quality,
  'derived.md.bar_1m'::VARCHAR AS source_protocol,
  CASE WHEN bool_and(quality = 'OK') THEN 'OK' ELSE 'PARTIAL' END AS quality,
  CAST(json_object('derived_from', 'md.bar_1m', 'bucket_minutes', 3,
                   'bucket_start', strftime(session_start + to_minutes(bucket_idx * 3), '%Y-%m-%dT%H:%M:%S')) AS JSON) AS extra,
  trade_date,
  CAST(year(trade_date) AS BIGINT) AS year
FROM bucketed
GROUP BY instrument_id, market_key, adjust_type, trade_date, session_start, session_end, bucket_idx;

CREATE OR REPLACE VIEW md.bar_intraday_derived AS
WITH bucket_sizes AS (
  SELECT * FROM (VALUES (10), (15), (30), (60)) t(n)
),
base AS (
  SELECT * FROM md.bar WHERE freq = '5m'
),
sessions AS (
  SELECT market_key, session_date, start_time, end_time
  FROM ref.trading_session
  WHERE is_tradable AND is_primary
),
bucketed AS (
  SELECT b.* EXCLUDE (freq), bs.n AS bucket_minutes,
         b.trade_date + s.start_time AS session_start,
         CAST(floor((date_diff('minute', b.trade_date + s.start_time, b.bar_time) - 1) / bs.n) AS INTEGER) AS bucket_idx,
         b.trade_date + s.end_time AS session_end
  FROM base b
  JOIN sessions s
    ON s.market_key = b.market_key
   AND s.session_date = b.trade_date
   AND CAST(b.bar_time AS TIME) > s.start_time
   AND CAST(b.bar_time AS TIME) <= s.end_time
  CROSS JOIN bucket_sizes bs
)
SELECT
  instrument_id,
  market_key,
  CAST(LEAST(session_start + to_minutes((bucket_idx + 1) * bucket_minutes), session_end) AS TIMESTAMP) AS bar_time,
  CASE bucket_minutes WHEN 10 THEN '10m' WHEN 15 THEN '15m' WHEN 30 THEN '30m' WHEN 60 THEN '60m' END AS freq,
  adjust_type,
  arg_min(open, bar_time) AS open,
  max(high) AS high,
  min(low) AS low,
  arg_max(close, bar_time) AS close,
  arg_min(pre_close, bar_time) AS pre_close,
  CAST(sum(volume) AS BIGINT) AS volume,
  CAST(sum(amount) AS DECIMAL(24,4)) AS amount,
  CAST(NULL AS DOUBLE) AS turnover_pct,
  CAST(NULL AS BIGINT) AS float_shares,
  CAST(NULL AS INTEGER) AS up_count,
  CAST(NULL AS INTEGER) AS down_count,
  CAST(sum(bar_count) AS INTEGER) AS bar_count,
  CAST(bool_and(is_complete) AS BOOLEAN) AS is_complete,
  'OHLC'::VARCHAR AS ohlc_quality,
  'derived.md.bar[5m]'::VARCHAR AS source_protocol,
  CASE WHEN bool_and(quality = 'OK') THEN 'OK' ELSE 'PARTIAL' END AS quality,
  CAST(json_object('derived_from', 'md.bar[freq=5m]', 'bucket_minutes', bucket_minutes,
                   'bucket_start', strftime(session_start + to_minutes(bucket_idx * bucket_minutes), '%Y-%m-%dT%H:%M:%S')) AS JSON) AS extra,
  trade_date,
  CAST(year(trade_date) AS BIGINT) AS year
FROM bucketed
GROUP BY instrument_id, market_key, adjust_type, trade_date, session_start, session_end, bucket_idx, bucket_minutes;

CREATE OR REPLACE VIEW md.bar_daily_derived AS
WITH base AS (
  SELECT * FROM md.bar WHERE freq = '1d'
),
bucketed AS (
  SELECT * EXCLUDE (freq), '1w'::VARCHAR AS freq, date_trunc('week', trade_date) AS bucket_start FROM base
  UNION ALL SELECT * EXCLUDE (freq), '1mo'::VARCHAR AS freq, date_trunc('month', trade_date) AS bucket_start FROM base
  UNION ALL SELECT * EXCLUDE (freq), '1q'::VARCHAR AS freq, date_trunc('quarter', trade_date) AS bucket_start FROM base
  UNION ALL SELECT * EXCLUDE (freq), '1y'::VARCHAR AS freq, date_trunc('year', trade_date) AS bucket_start FROM base
)
SELECT
  instrument_id,
  market_key,
  CAST(max(trade_date) AS TIMESTAMP) AS bar_time,
  freq,
  adjust_type,
  arg_min(open, trade_date) AS open,
  max(high) AS high,
  min(low) AS low,
  arg_max(close, trade_date) AS close,
  arg_min(pre_close, trade_date) AS pre_close,
  CAST(sum(volume) AS BIGINT) AS volume,
  CAST(sum(amount) AS DECIMAL(24,4)) AS amount,
  CAST(NULL AS DOUBLE) AS turnover_pct,
  CAST(NULL AS BIGINT) AS float_shares,
  CAST(NULL AS INTEGER) AS up_count,
  CAST(NULL AS INTEGER) AS down_count,
  CAST(sum(bar_count) AS INTEGER) AS bar_count,
  CAST(bool_and(is_complete) AS BOOLEAN) AS is_complete,
  'OHLC'::VARCHAR AS ohlc_quality,
  'derived.md.bar[1d]'::VARCHAR AS source_protocol,
  CASE WHEN bool_and(quality = 'OK') THEN 'OK' ELSE 'PARTIAL' END AS quality,
  CAST(json_object('derived_from', 'md.bar[freq=1d]', 'bucket_start', strftime(bucket_start, '%Y-%m-%d')) AS JSON) AS extra,
  CAST(max(trade_date) AS DATE) AS trade_date,
  CAST(year(max(trade_date)) AS BIGINT) AS year
FROM bucketed
GROUP BY instrument_id, market_key, freq, adjust_type, bucket_start;

-- One read-only view across base + all aggregatable derived periods.
-- Query it with instrument_id/freq/trade_date predicates; an unfiltered
-- `count(*)` would expand the 936M-point intraday source and is not advised.
CREATE OR REPLACE VIEW md.bar_all AS
SELECT * FROM md.bar
UNION ALL BY NAME SELECT * FROM md.bar_1m
UNION ALL BY NAME SELECT * FROM md.bar_3m
UNION ALL BY NAME SELECT * FROM md.bar_5s
UNION ALL BY NAME SELECT * FROM md.bar_intraday_derived
UNION ALL BY NAME SELECT * FROM md.bar_daily_derived;
