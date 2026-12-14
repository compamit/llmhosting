BEGIN;
ALTER TABLE model_catalog
    ADD COLUMN attention_type text NOT NULL DEFAULT 'gqa' CHECK (attention_type IN ('mha','gqa','mla')),
    ADD COLUMN serving_role text NOT NULL DEFAULT 'generation',
    ADD COLUMN d_kv_latent integer,
    ADD COLUMN d_rope integer;

UPDATE model_catalog
SET attention_type = 'mla', attention_layers = 61, d_kv_latent = 512, d_rope = 64,
    architecture_source = 'https://huggingface.co/deepseek-ai/' || id || '/blob/main/config.json'
WHERE id IN ('DeepSeek-V3','DeepSeek-R1','DeepSeek-R1-0528');
UPDATE model_catalog SET active_params_b = 5.1 WHERE lower(id) = 'gpt-oss-120b';
UPDATE model_catalog SET active_params_b = 3.6 WHERE lower(id) = 'gpt-oss-20b';
UPDATE model_catalog SET serving_role = 'reasoning' WHERE tier = 'reasoning';
UPDATE model_catalog SET serving_role = 'code_generation' WHERE id = 'Qwen2.5-Coder-32B-Instruct';

ALTER TABLE provider_skus
    ADD COLUMN processing_tier text,
    ADD COLUMN usd_cache_read_per_million numeric,
    ADD COLUMN usd_cache_write_per_million numeric;

UPDATE provider_skus
SET processing_tier = 'standard', usd_cache_read_per_million = .175, observed_on = DATE '2026-12-14'
WHERE id = 'openai/gpt-5.2';
UPDATE provider_skus
SET processing_tier = 'standard_5m_cache',
    usd_cache_read_per_million = usd_input_per_million * .1,
    usd_cache_write_per_million = usd_input_per_million * 1.25,
    price_source = 'https://platform.claude.com/docs/en/about-claude/pricing', observed_on = DATE '2026-12-14'
WHERE id IN ('anthropic/sonnet-4.6','anthropic/haiku-4.5');
UPDATE provider_skus
SET processing_tier = 'standard_5m_cache', usd_input_per_million = 5, usd_output_per_million = 25,
    usd_cache_read_per_million = .5, usd_cache_write_per_million = 6.25,
    price_source = 'https://platform.claude.com/docs/en/about-claude/pricing', observed_on = DATE '2026-12-14'
WHERE id = 'anthropic/opus-4.6';

INSERT INTO accelerator_catalog VALUES
 ('NVIDIA RTX PRO 6000 Blackwell Server Edition',96,'https://aws.amazon.com/ec2/instance-types/g7e/')
ON CONFLICT DO NOTHING;

CREATE TABLE accelerator_sku_catalog (
    provider text NOT NULL,
    id text NOT NULL,
    accelerator_id text NOT NULL REFERENCES accelerator_catalog(id),
    gpus integer NOT NULL CHECK (gpus > 0),
    vcpus integer NOT NULL CHECK (vcpus > 0),
    system_memory_gib numeric NOT NULL CHECK (system_memory_gib > 0),
    source_url text NOT NULL,
    PRIMARY KEY (provider, id)
);
INSERT INTO accelerator_sku_catalog VALUES
 ('AWS','g7e.2xlarge','NVIDIA RTX PRO 6000 Blackwell Server Edition',1,8,64,'https://aws.amazon.com/ec2/instance-types/g7e/'),
 ('AWS','g6e.xlarge','NVIDIA L40S',1,4,32,'https://aws.amazon.com/ec2/instance-types/g6e/');
COMMIT;
