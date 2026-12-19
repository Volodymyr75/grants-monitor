-- Register additional public sources without changing existing records or history.
UPDATE sources SET config = config || jsonb_build_object('bootstrap_cursor',
  CASE WHEN adapter = 'sedia' THEN '1' ELSE '0' END);

INSERT INTO sources (id, name, url, adapter, config) VALUES
  ('nrfu', 'НФДУ', 'https://nrfu.org.ua/contests/current-calls/', 'nrfu', '{"bootstrap_cursor":"0"}'),
  ('humboldt', 'Humboldt Foundation', 'https://www.humboldt-foundation.de/en/apply/sponsorship-programmes/humboldt-research-fellowship', 'humboldt', '{"bootstrap_cursor":"0"}'),
  ('ems', 'European Mathematical Society', 'https://euromathsoc.org/committee-european-solidarity', 'ems', '{"bootstrap_cursor":"0"}'),
  ('scienceforukraine', 'ScienceForUkraine · MTG', 'https://scienceforukraine.eu/mtg/', 'scienceforukraine', '{"bootstrap_cursor":"0"}')
ON CONFLICT (id) DO NOTHING;
