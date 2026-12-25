"""XT-999: real salons' requests never reach a free model. In production (ENVIRONMENT=production) only paid model
slots are kept: Anthropic always, a pool or speech slot only with a declared price or *_PAID=true. A free slot left
in the production config is dropped, so with nothing paid the AI is simply off. Elsewhere the free pool stays."""
from app.ai.config import load_ai_config
from app.ai.stt import load_stt_config

FREE = {"LLM_1_BASE_URL": "https://openrouter.ai/api/v1", "LLM_1_MODEL": "free/model:free", "LLM_1_API_KEY": "k1"}
PRICED = {"LLM_2_BASE_URL": "https://api.example.com/v1", "LLM_2_MODEL": "paid-model", "LLM_2_API_KEY": "k2",
          "LLM_2_PRICE_IN": "0.5", "LLM_2_PRICE_OUT": "1.5"}
MARKED = {"LLM_3_BASE_URL": "https://api.example.org/v1", "LLM_3_MODEL": "plan-model", "LLM_3_API_KEY": "k3",
          "LLM_3_PAID": "true"}


def _indexes(config):
    return [slot.index for slot in config.slots]


def test_production_keeps_only_paid_pool_slots():
    env = {"ENVIRONMENT": "production", **FREE, **PRICED, **MARKED}
    assert _indexes(load_ai_config(env)) == [2, 3]


def test_production_with_only_free_slots_has_no_ai():
    assert load_ai_config({"ENVIRONMENT": "production", **FREE}).slots == ()


def test_staging_keeps_the_free_pool():
    assert _indexes(load_ai_config({"ENVIRONMENT": "staging", **FREE, **PRICED})) == [1, 2]


def test_anthropic_is_paid_in_production():
    config = load_ai_config({"ENVIRONMENT": "production", "LLM_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "sk",
                             "ANTHROPIC_MODEL_FAST": "claude-opus-5-5"})
    assert [(s.kind, s.model_fast) for s in config.slots] == [("anthropic", "claude-opus-5-5")]


def test_production_speech_needs_a_paid_slot():
    free = {"STT_1_BASE_URL": "https://api.groq.com/openai/v1", "STT_1_MODEL": "whisper", "STT_1_API_KEY": "g"}
    paid = {"STT_2_BASE_URL": "https://api.example.com/v1", "STT_2_MODEL": "whisper-1", "STT_2_API_KEY": "p",
            "STT_2_PAID": "true"}
    assert _indexes(load_stt_config({"ENVIRONMENT": "production", **free, **paid}).ai) == [2]
    assert _indexes(load_stt_config({"ENVIRONMENT": "staging", **free, **paid}).ai) == [1, 2]


def test_staging_on_production_settings_may_allow_the_free_pool_explicitly():
    # staging runs with ENVIRONMENT=production but holds test data only; it says so with AI_FREE_MODELS_ALLOWED
    env = {"ENVIRONMENT": "production", "AI_FREE_MODELS_ALLOWED": "true", **FREE, **PRICED}
    assert _indexes(load_ai_config(env)) == [1, 2]
    stt = {"ENVIRONMENT": "production", "AI_FREE_MODELS_ALLOWED": "true",
           "STT_1_BASE_URL": "https://api.groq.com/openai/v1", "STT_1_MODEL": "whisper", "STT_1_API_KEY": "g"}
    assert _indexes(load_stt_config(stt).ai) == [1]
