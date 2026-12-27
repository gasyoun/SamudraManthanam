from pydantic_settings import BaseSettings
from pydantic import ConfigDict, field_validator

import logging
import re

# Site description: a Russian sentence. The site is `lang="ru"` end to end.
DEFAULT_SITE_DESCRIPTION = "Поисковая система по санскрито-русскому параллельному корпусу: «Бхагавадгита», «Махабхарата», упанишады и другие тексты."
_CYRILLIC = re.compile(r"[А-Яа-яЁё]")


class Settings(BaseSettings):
    APP_ENV: str = "development"
    DB_PATH: str = "corpus.db"
    STATE_DB_PATH: str = ""
    # Where the nightly word-of-day cron writes its static record (H4955).
    # Empty means "repo-relative default", fine for local dev; prod points
    # this at a service-user-owned data dir (e.g. /opt/samudra/db) since the
    # repo checkout itself is root-owned via git pull and can't be written
    # by the samudra service user.
    WORD_OF_DAY_RECORD_PATH: str = ""
    CORPUS_PATH: str = ""
    PUBLIC_BASE_URL: str = ""
    ALLOWED_ORIGINS: str = ""

    # Funnel / marketing
    SYSTEMA_SANSCRITICUM_URL: str = ""
    SITE_DESCRIPTION: str = DEFAULT_SITE_DESCRIPTION

    @field_validator("SITE_DESCRIPTION")
    @classmethod
    def _russian_description(cls, value: str) -> str:
        """Keep the meta description Russian (H7877).

        The live `.env` once carried a Latin-transliteration placeholder
        (`Poiskovaya sistema po …`), which every page then served as its meta
        description. A value without a single Cyrillic letter is never a
        Russian description, so it is ignored in favour of the built-in
        default — with a warning, never silently.
        """
        if _CYRILLIC.search(value):
            return value
        logging.getLogger(__name__).warning(
            "SITE_DESCRIPTION has no Cyrillic letters — ignoring the "
            "configured value and using the built-in Russian default")
        return DEFAULT_SITE_DESCRIPTION

    # Offline search packs (built by scripts/build_offline_pack.py)
    OFFLINE_PACKS_DIR: str = "offline-packs"

    # Admin
    ADMIN_SECRET_KEY: str = ""

    # Systema cabinet reverse-proxy assertion (H8790). Empty means the marked
    # cabinet lane is closed: any request carrying X-Systema-Cabinet-Request is
    # refused 403. Ordinary public requests (no marker) are unaffected.
    SAMUDRA_PROXY_SECRET: str = ""

    # AI Settings
    AI_PROVIDER: str = "openai-compatible"
    AI_BASE_URL: str = ""
    AI_API_KEY: str = ""
    AI_MODEL: str = "gpt-3.5-turbo" # or local model name

    # AI spend policy (H2866) — deny by default. Enforced in
    # app/services/ai_policy.py before ANY provider HTTP request; see that
    # module's docstring for the full rejection order and rationale.
    #
    # AI_ENABLED is the global kill switch. False means the two paid routes
    # answer 503 and no provider call is ever dispatched, regardless of how
    # well-funded AI_API_KEY is. Flipping it to true is not enough on its
    # own: AI_MODEL_PRICES must also price AI_MODEL, or every call still
    # fails closed as `unknown_model_price`.
    AI_ENABLED: bool = False

    # Hard output bound sent as `max_tokens` in every provider payload.
    # Must be 1..4096 (ai_policy.HARD_MAX_OUTPUT_TOKENS); outside that range
    # is a configuration error and fails closed rather than being clamped.
    AI_MAX_OUTPUT_TOKENS: int = 1024

    # Preventive worst-case ceiling for ONE call, in AI_COST_CURRENCY units.
    # Must be in (0, 1.0]. Worst-case = conservative input-token estimate at
    # the configured input price + the full AI_MAX_OUTPUT_TOKENS at the
    # output price. Over the ceiling → rejected before HTTP.
    AI_MAX_COST_PER_CALL: float = 0.05
    AI_COST_CURRENCY: str = "USD"

    # JSON price map. Empty by default ON PURPOSE: a hard-coded price table
    # goes stale silently and a stale price under-states cost, which widens
    # the ceiling without anyone noticing. Shape (prices per 1M tokens):
    #   {"currency": "USD",
    #    "models": {"gpt-4o-mini": {"input_per_1m": 0.15,
    #                               "output_per_1m": 0.60}}}
    # Verify the numbers against the provider's current price list before
    # setting this — nothing in the app can check them for you.
    AI_MODEL_PRICES: str = ""

    # AI response cache — avoids re-billing the provider for identical
    # (system_prompt + user_prompt + model) requests. Backed by state.db's
    # ai_cache table; falls back to a no-op when STATE_DB_PATH is unset.
    AI_CACHE_ENABLED: bool = True
    AI_CACHE_TTL_DAYS: int = 30

    model_config = ConfigDict(
        env_file=".env",
        extra="allow"
    )

settings = Settings()
