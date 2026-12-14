BEGIN;
CREATE TABLE IF NOT EXISTS model_catalog (
    id text PRIMARY KEY,
    publisher text NOT NULL,
    tier text NOT NULL CHECK (tier IN ('small', 'general', 'reasoning')),
    license text NOT NULL,
    context_tokens integer NOT NULL CHECK (context_tokens > 0),
    parameters_b numeric,
    source_url text NOT NULL
);
CREATE TABLE IF NOT EXISTS provider_skus (
    id text PRIMARY KEY,
    model_id text NOT NULL REFERENCES model_catalog(id),
    provider text NOT NULL,
    deployment_mode text NOT NULL CHECK (deployment_mode IN ('managed_api', 'managed_endpoint', 'self_hosted')),
    region text,
    billing_model text NOT NULL,
    usd_input_per_million numeric,
    usd_output_per_million numeric,
    price_source text,
    observed_on date
);

INSERT INTO model_catalog VALUES
 ('gpt-oss-20b','OpenAI','general','Apache-2.0',131072,21,'https://huggingface.co/openai/gpt-oss-20b'),
 ('gpt-oss-120b','OpenAI','reasoning','Apache-2.0',131072,117,'https://huggingface.co/openai/gpt-oss-120b'),
 ('claude-sonnet-4-6','Anthropic','general','Commercial API',1000000,NULL,'https://platform.claude.com/docs/en/models/overview'),
 ('claude-opus-4-6','Anthropic','reasoning','Commercial API',1000000,NULL,'https://platform.claude.com/docs/en/models/overview'),
 ('claude-haiku-4-5','Anthropic','small','Commercial API',200000,NULL,'https://platform.claude.com/docs/en/models/overview'),
 ('gemini-2.5-flash','Google','general','Commercial API',1048576,NULL,'https://ai.google.dev/gemini-api/docs/models'),
 ('gemini-2.5-flash-lite','Google','small','Commercial API',1048576,NULL,'https://ai.google.dev/gemini-api/docs/models'),
 ('gemini-2.5-pro','Google','reasoning','Commercial API',1048576,NULL,'https://ai.google.dev/gemini-api/docs/models'),
 ('gpt-5.2','OpenAI','reasoning','Commercial API',400000,NULL,'https://developers.openai.com/api/docs/models/gpt-5.2'),
 ('Llama-3.1-8B-Instruct','Meta','small','Llama 3.1 Community',131072,8,'https://huggingface.co/meta-llama/Llama-3.1-8B-Instruct'),
 ('Llama-3.1-70B-Instruct','Meta','general','Llama 3.1 Community',131072,70,'https://huggingface.co/meta-llama/Llama-3.1-70B-Instruct'),
 ('Llama-3.1-405B-Instruct','Meta','general','Llama 3.1 Community',131072,405,'https://huggingface.co/meta-llama/Llama-3.1-405B-Instruct'),
 ('Llama-3.2-1B-Instruct','Meta','small','Llama 3.2 Community',131072,1,'https://huggingface.co/meta-llama/Llama-3.2-1B-Instruct'),
 ('Llama-3.2-3B-Instruct','Meta','small','Llama 3.2 Community',131072,3,'https://huggingface.co/meta-llama/Llama-3.2-3B-Instruct'),
 ('Llama-3.3-70B-Instruct','Meta','general','Llama 3.3 Community',131072,70,'https://huggingface.co/meta-llama/Llama-3.3-70B-Instruct'),
 ('Qwen3-0.6B','Alibaba','small','Apache-2.0',32768,0.6,'https://huggingface.co/Qwen/Qwen3-0.6B'),
 ('Qwen3-1.7B','Alibaba','small','Apache-2.0',32768,1.7,'https://huggingface.co/Qwen/Qwen3-1.7B'),
 ('Qwen3-4B','Alibaba','small','Apache-2.0',32768,4,'https://huggingface.co/Qwen/Qwen3-4B'),
 ('Qwen3-8B','Alibaba','small','Apache-2.0',32768,8,'https://huggingface.co/Qwen/Qwen3-8B'),
 ('Qwen3-14B','Alibaba','general','Apache-2.0',32768,14,'https://huggingface.co/Qwen/Qwen3-14B'),
 ('Qwen3-32B','Alibaba','general','Apache-2.0',32768,32,'https://huggingface.co/Qwen/Qwen3-32B'),
 ('Mistral-7B-Instruct-v0.3','Mistral','small','Apache-2.0',32768,7,'https://huggingface.co/mistralai/Mistral-7B-Instruct-v0.3'),
 ('Mistral-Small-3.1-24B-Instruct-2503','Mistral','general','Apache-2.0',131072,24,'https://huggingface.co/mistralai/Mistral-Small-3.1-24B-Instruct-2503'),
 ('DeepSeek-R1','DeepSeek','reasoning','MIT',131072,671,'https://huggingface.co/deepseek-ai/DeepSeek-R1'),
 ('DeepSeek-R1-0528','DeepSeek','reasoning','MIT',131072,671,'https://huggingface.co/deepseek-ai/DeepSeek-R1-0528'),
 ('gemma-3-1b-it','Google','small','Gemma Terms',32768,1,'https://huggingface.co/google/gemma-3-1b-it'),
 ('gemma-3-4b-it','Google','small','Gemma Terms',131072,4,'https://huggingface.co/google/gemma-3-4b-it'),
 ('gemma-3-12b-it','Google','general','Gemma Terms',131072,12,'https://huggingface.co/google/gemma-3-12b-it'),
 ('gemma-3-27b-it','Google','general','Gemma Terms',131072,27,'https://huggingface.co/google/gemma-3-27b-it')
ON CONFLICT (id) DO NOTHING;

INSERT INTO provider_skus (id, model_id, provider, deployment_mode, region, billing_model)
SELECT 'self/' || id, id, 'Self-managed', 'self_hosted', 'on-premises', 'accelerator-hours'
FROM model_catalog WHERE parameters_b IS NOT NULL ON CONFLICT (id) DO NOTHING;
INSERT INTO provider_skus (id, model_id, provider, deployment_mode, region, billing_model)
SELECT 'custom/' || id, id, 'Custom managed endpoint', 'managed_endpoint', NULL, 'accelerator-hours'
FROM model_catalog WHERE parameters_b IS NOT NULL ON CONFLICT (id) DO NOTHING;
INSERT INTO provider_skus VALUES
 ('openai/gpt-5.2','gpt-5.2','OpenAI','managed_api',NULL,'tokens',1.75,14,'https://developers.openai.com/api/docs/models/gpt-5.2',DATE '2026-12-10'),
 ('anthropic/sonnet-4.6','claude-sonnet-4-6','Anthropic','managed_api',NULL,'tokens',3,15,'https://platform.claude.com/docs/en/models/overview',DATE '2026-12-10'),
 ('anthropic/opus-4.6','claude-opus-4-6','Anthropic','managed_api',NULL,'tokens',5,25,'https://platform.claude.com/docs/en/models/overview',DATE '2026-12-10'),
 ('anthropic/haiku-4.5','claude-haiku-4-5','Anthropic','managed_api',NULL,'tokens',1,5,'https://platform.claude.com/docs/en/models/overview',DATE '2026-12-10'),
 ('google/flash','gemini-2.5-flash','Google Gemini API','managed_api',NULL,'tokens',0.30,2.50,'https://ai.google.dev/gemini-api/docs/pricing',DATE '2026-12-10'),
 ('google/flash-lite','gemini-2.5-flash-lite','Google Gemini API','managed_api',NULL,'tokens',0.10,0.40,'https://ai.google.dev/gemini-api/docs/pricing',DATE '2026-12-10'),
 ('google/pro','gemini-2.5-pro','Google Gemini API','managed_api',NULL,'tiered-tokens',NULL,NULL,'https://ai.google.dev/gemini-api/docs/pricing',NULL)
ON CONFLICT (id) DO NOTHING;
INSERT INTO provider_skus (id, model_id, provider, deployment_mode, region, billing_model, price_source)
SELECT 'foundry/gpt-5.2/regional-ptu/' || region, 'gpt-5.2', 'Microsoft Foundry', 'managed_api', region, 'regional-ptu',
       'https://learn.microsoft.com/en-us/azure/foundry/foundry-models/concepts/models-sold-directly-by-azure-region-availability?pivots=provisioned#regional-provisioned-managed'
FROM unnest(ARRAY['canadacentral', 'canadaeast', 'westus', 'westus3', 'swedencentral', 'uksouth']) AS r(region)
ON CONFLICT (id) DO NOTHING;
COMMIT;
