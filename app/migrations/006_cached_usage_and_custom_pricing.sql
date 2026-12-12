ALTER TABLE api_usage ADD COLUMN cached_input_tokens INTEGER NOT NULL DEFAULT 0;
ALTER TABLE api_usage ADD COLUMN currency TEXT NOT NULL DEFAULT 'USD';
ALTER TABLE provider_profiles ADD COLUMN input_price REAL;
ALTER TABLE provider_profiles ADD COLUMN cached_input_price REAL;
ALTER TABLE provider_profiles ADD COLUMN output_price REAL;
ALTER TABLE provider_profiles ADD COLUMN currency TEXT NOT NULL DEFAULT 'USD';
