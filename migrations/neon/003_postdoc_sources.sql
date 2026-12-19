-- Add the postdoc sources and explicit, nullable coverage for old run records.
INSERT INTO sources (id, name, url, adapter, config) VALUES
  ('kth', 'KTH Royal Institute of Technology', 'https://www.kth.se/lediga-jobb/rss/', 'university-postdoc', '{"bootstrap_cursor":"0"}'),
  ('tum', 'Technical University of Munich', 'https://jobs.tum.de/stellen', 'university-postdoc', '{"bootstrap_cursor":"0"}'),
  ('ethz', 'ETH Zürich', 'https://jobs.ethz.ch/site/index', 'university-postdoc', '{"bootstrap_cursor":"0"}'),
  ('jobbnorge', 'Jobbnorge', 'https://publicapi.jobbnorge.no/v3/Jobs', 'jobbnorge', '{"bootstrap_cursor":"0"}'),
  ('aalto', 'Aalto University', 'https://www.aalto.fi/en/open-positions', 'university-postdoc', '{"bootstrap_cursor":"0"}')
ON CONFLICT (id) DO NOTHING;

ALTER TABLE sync_runs ADD COLUMN coverage jsonb;

-- Preserve the existing opportunity JSON/history. Regenerate only its search
-- index to include the optional original Research Field and profile labels.
ALTER TABLE opportunities DROP COLUMN search_vector;
ALTER TABLE opportunities ADD COLUMN search_vector tsvector GENERATED ALWAYS AS (
  to_tsvector('simple'::regconfig, coalesce(data->>'title','') || ' ' ||
    coalesce(data->>'description','') || ' ' || coalesce(data->>'programme','') || ' ' ||
    coalesce(data->>'organizer','') || ' ' || coalesce(data->>'topics','') || ' ' ||
    coalesce(data->>'research_fields','') || ' ' || coalesce(data->>'researcher_profiles',''))
) STORED;
CREATE INDEX opportunities_search ON opportunities USING GIN (search_vector);
CREATE INDEX opportunities_research_fields ON opportunities USING GIN ((data->'research_fields') jsonb_path_ops);
