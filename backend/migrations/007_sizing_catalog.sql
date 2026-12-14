BEGIN;
ALTER TABLE model_catalog
    ADD COLUMN active_params_b numeric,
    ADD COLUMN attention_layers integer,
    ADD COLUMN kv_heads integer,
    ADD COLUMN head_dimension integer,
    ADD COLUMN weight_access text NOT NULL DEFAULT 'open_weights',
    ADD COLUMN commercial_terms text NOT NULL DEFAULT 'license_review',
    ADD COLUMN architecture_source text;
ALTER TABLE provider_skus ADD COLUMN lifecycle text NOT NULL DEFAULT 'catalog_candidate';

INSERT INTO model_catalog (id,publisher,tier,license,context_tokens,parameters_b,source_url,
    active_params_b,attention_layers,kv_heads,head_dimension,architecture_source) VALUES
 ('Qwen2.5-7B-Instruct','Alibaba','small','Apache-2.0',32768,7.61,'https://huggingface.co/Qwen/Qwen2.5-7B-Instruct',NULL,28,4,128,'https://huggingface.co/Qwen/Qwen2.5-7B-Instruct/blob/main/config.json'),
 ('Qwen2.5-14B-Instruct','Alibaba','small','Apache-2.0',32768,14.7,'https://huggingface.co/Qwen/Qwen2.5-14B-Instruct',NULL,48,8,128,'https://huggingface.co/Qwen/Qwen2.5-14B-Instruct/blob/main/config.json'),
 ('Qwen2.5-72B-Instruct','Alibaba','general','Qwen License',32768,72.7,'https://huggingface.co/Qwen/Qwen2.5-72B-Instruct',NULL,NULL,NULL,NULL,NULL),
 ('Qwen2.5-Coder-32B-Instruct','Alibaba','general','Apache-2.0',32768,32.5,'https://huggingface.co/Qwen/Qwen2.5-Coder-32B-Instruct',NULL,NULL,NULL,NULL,NULL),
 ('phi-4','Microsoft','small','MIT',16384,14,'https://huggingface.co/microsoft/phi-4',NULL,40,10,128,'https://huggingface.co/microsoft/phi-4/blob/main/config.json'),
 ('Mixtral-8x22B-Instruct-v0.1','Mistral','reasoning','Apache-2.0',65536,141,'https://huggingface.co/mistralai/Mixtral-8x22B-Instruct-v0.1',39,NULL,NULL,NULL,NULL),
 ('DeepSeek-V3','DeepSeek','reasoning','DeepSeek Model License',131072,671,'https://huggingface.co/deepseek-ai/DeepSeek-V3',37,NULL,NULL,NULL,NULL),
 ('gpt-4.1','OpenAI','general','Commercial API',1047576,NULL,'https://developers.openai.com/api/docs/models/gpt-4.1',NULL,NULL,NULL,NULL,NULL),
 ('gpt-4.1-mini','OpenAI','small','Commercial API',1047576,NULL,'https://developers.openai.com/api/docs/models/gpt-4.1-mini',NULL,NULL,NULL,NULL,NULL)
ON CONFLICT (id) DO NOTHING;

UPDATE model_catalog SET weight_access = 'proprietary', commercial_terms = 'provider_terms' WHERE license = 'Commercial API';
UPDATE model_catalog SET commercial_terms = 'permissive_license' WHERE license IN ('MIT', 'Apache-2.0');
UPDATE model_catalog SET active_params_b = 37 WHERE id IN ('DeepSeek-R1','DeepSeek-R1-0528');
INSERT INTO provider_skus (id, model_id, provider, deployment_mode, region, billing_model)
SELECT 'self/' || id, id, 'Self-managed', 'self_hosted', 'on-premises', 'accelerator-hours'
FROM model_catalog WHERE weight_access = 'open_weights' ON CONFLICT (id) DO NOTHING;
INSERT INTO provider_skus (id, model_id, provider, deployment_mode, region, billing_model)
SELECT 'custom/' || id, id, 'Custom managed endpoint', 'managed_endpoint', NULL, 'accelerator-hours'
FROM model_catalog WHERE weight_access = 'open_weights' ON CONFLICT (id) DO NOTHING;
INSERT INTO provider_skus (id, model_id, provider, deployment_mode, billing_model, price_source, lifecycle) VALUES
 ('foundry/gpt-4.1','gpt-4.1','Microsoft Foundry','managed_api','regional-quote',
  'https://learn.microsoft.com/en-us/azure/foundry/foundry-models/concepts/models-sold-directly-by-azure-region-availability','verify_region'),
 ('foundry/gpt-4.1-mini','gpt-4.1-mini','Microsoft Foundry','managed_api','regional-quote',
  'https://learn.microsoft.com/en-us/azure/foundry/foundry-models/concepts/models-sold-directly-by-azure-region-availability','verify_region')
ON CONFLICT (id) DO NOTHING;

CREATE TABLE accelerator_catalog (
    id text PRIMARY KEY, memory_gib numeric NOT NULL, source_url text NOT NULL
);
INSERT INTO accelerator_catalog VALUES
 ('NVIDIA L40S',48,'https://docs.nvidia.com/nim/large-language-models/1.7.0/supported-models.html'),
 ('NVIDIA H100 SXM',80,'https://docs.nvidia.com/nim/large-language-models/1.7.0/supported-models.html'),
 ('NVIDIA H200 SXM',141,'https://docs.nvidia.com/nim/large-language-models/1.7.0/supported-models.html'),
 ('NVIDIA A100 SXM',80,'https://docs.nvidia.com/nim/large-language-models/1.7.0/supported-models.html');
COMMIT;
