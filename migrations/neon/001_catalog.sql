CREATE TABLE sources (
  id text PRIMARY KEY, name text NOT NULL, url text NOT NULL, adapter text NOT NULL,
  config jsonb NOT NULL DEFAULT '{}', last_success_at timestamptz, cursor text,
  bootstrap_complete boolean NOT NULL DEFAULT false
);
INSERT INTO sources (id, name, url, adapter) VALUES
  ('eu-funding', 'EU Funding & Tenders', 'https://ec.europa.eu/info/funding-tenders/opportunities/portal/screen/home', 'sedia'),
  ('euraxess', 'EURAXESS', 'https://euraxess.ec.europa.eu/jobs/search', 'euraxess');

CREATE TABLE sync_runs (
  run_id text PRIMARY KEY, source_id text NOT NULL REFERENCES sources(id),
  started_at timestamptz NOT NULL, finished_at timestamptz,
  state text NOT NULL CHECK (state IN ('running','success','partial','failed','expired')),
  initial_import boolean NOT NULL, records integer NOT NULL DEFAULT 0,
  error text, cursor text
);
CREATE INDEX runs_source_time ON sync_runs (source_id, started_at DESC);
CREATE TABLE leases (
  source_id text PRIMARY KEY REFERENCES sources(id), run_id text NOT NULL REFERENCES sync_runs(run_id),
  expires_at timestamptz NOT NULL
);
CREATE TABLE ingest_batches (
  batch_id text PRIMARY KEY, run_id text NOT NULL REFERENCES sync_runs(run_id),
  source_id text NOT NULL REFERENCES sources(id), payload_hash text NOT NULL, created_at timestamptz NOT NULL
);
CREATE INDEX batches_created ON ingest_batches (created_at);

CREATE TABLE opportunities (
  id text PRIMARY KEY, source_id text NOT NULL REFERENCES sources(id), data jsonb NOT NULL,
  first_seen_at timestamptz NOT NULL, last_seen_at timestamptz NOT NULL,
  last_verified_at timestamptz NOT NULL, updated_at timestamptz NOT NULL, initial_import boolean NOT NULL,
  search_vector tsvector GENERATED ALWAYS AS (
    to_tsvector('simple'::regconfig, coalesce(data->>'title','') || ' ' ||
      coalesce(data->>'description','') || ' ' || coalesce(data->>'programme','') || ' ' ||
      coalesce(data->>'organizer','') || ' ' || coalesce(data->>'topics',''))
  ) STORED
);
CREATE INDEX opportunities_search ON opportunities USING GIN (search_vector);
CREATE INDEX opportunities_filters ON opportunities (source_id, (data->>'kind'), (data->>'source_status'));
CREATE INDEX opportunities_added ON opportunities (first_seen_at DESC);
CREATE INDEX opportunities_verified ON opportunities (source_id, last_verified_at, id);
CREATE TABLE source_records (
  source_id text NOT NULL REFERENCES sources(id), external_id text NOT NULL,
  opportunity_id text NOT NULL UNIQUE REFERENCES opportunities(id),
  raw text NOT NULL, normalized_hash text NOT NULL, fetched_at timestamptz NOT NULL,
  PRIMARY KEY (source_id, external_id)
);
CREATE TABLE deadlines (
  opportunity_id text NOT NULL REFERENCES opportunities(id) ON DELETE CASCADE,
  stage text NOT NULL, value text, timezone text, precision text NOT NULL, original text,
  PRIMARY KEY (opportunity_id, stage)
);
CREATE INDEX deadlines_date ON deadlines (value, opportunity_id);
CREATE TABLE changes (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  opportunity_id text NOT NULL REFERENCES opportunities(id), source_id text NOT NULL REFERENCES sources(id),
  field text NOT NULL, old_value jsonb, new_value jsonb, changed_at timestamptz NOT NULL
);
CREATE INDEX changes_opportunity ON changes (opportunity_id, changed_at DESC);

-- Update derived deadlines and history atomically with a changed opportunity.
CREATE FUNCTION sync_opportunity_details() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'UPDATE' THEN
    IF OLD.data = NEW.data THEN RETURN NEW; END IF;
    INSERT INTO changes (opportunity_id, source_id, field, old_value, new_value, changed_at)
    SELECT NEW.id, NEW.source_id, coalesce(a.key,b.key), a.value, b.value, NEW.updated_at
      FROM jsonb_each(OLD.data) a FULL JOIN jsonb_each(NEW.data) b ON a.key = b.key
      WHERE a.value IS DISTINCT FROM b.value;
    DELETE FROM deadlines WHERE opportunity_id = NEW.id;
  END IF;
  INSERT INTO deadlines (opportunity_id, stage, value, timezone, precision, original)
  SELECT NEW.id, d->>'stage', d->>'value', d->>'timezone', d->>'precision', d->>'original'
    FROM jsonb_array_elements(NEW.data->'deadlines') d;
  RETURN NEW;
END $$;
CREATE TRIGGER opportunity_details AFTER INSERT OR UPDATE OF data ON opportunities
  FOR EACH ROW EXECUTE FUNCTION sync_opportunity_details();
