import logging

from sqlalchemy.exc import IntegrityError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from src.domain.models import AnalysisTrace, PromptVersion, Setting
from src.domain.prompts import (
    DEFAULT_PROMPT_NAME,
    DEFAULT_SYSTEM_PROMPT,
    DEFAULT_USER_PROMPT_TEMPLATE,
    PromptConfig,
    RenderedPrompt,
    render_prompt,
)

logger = logging.getLogger(__name__)

ACTIVE_PROMPT_SETTING_KEY = "active_prompt_version_id"


async def _get_setting_active_prompt(session: AsyncSession) -> PromptVersion | None:
    setting = await session.get(Setting, ACTIVE_PROMPT_SETTING_KEY)
    if setting is None or not setting.value:
        return None
    try:
        prompt_id = int(setting.value)
    except ValueError:
        logger.warning(
            "Invalid %s value %r; falling back to default prompt.",
            ACTIVE_PROMPT_SETTING_KEY,
            setting.value,
        )
        return None
    return await session.get(PromptVersion, prompt_id)


async def ensure_default_prompt_version(session: AsyncSession) -> PromptVersion:
    """Idempotently seed v1-default and ensure Setting points to a valid active prompt."""
    default_pv = (
        await session.exec(
            select(PromptVersion).where(PromptVersion.name == DEFAULT_PROMPT_NAME)
        )
    ).first()

    if default_pv is None:
        candidate = PromptVersion(
            name=DEFAULT_PROMPT_NAME,
            system_prompt=DEFAULT_SYSTEM_PROMPT,
            user_prompt_template=DEFAULT_USER_PROMPT_TEMPLATE,
            temperature=0.2,
            top_p=0.95,
            model_name=None,
            notes="Initial default prompt migrated from hardcoded NvidiaService prompt.",
        )
        session.add(candidate)
        try:
            await session.commit()
            await session.refresh(candidate)
            default_pv = candidate
            logger.info(
                "Seeded default PromptVersion '%s' (id=%s)",
                default_pv.name,
                default_pv.id,
            )
        except IntegrityError:
            await session.rollback()
            default_pv = (
                await session.exec(
                    select(PromptVersion).where(
                        PromptVersion.name == DEFAULT_PROMPT_NAME
                    )
                )
            ).first()
            if default_pv is None:
                raise

    active_pv = await _get_setting_active_prompt(session)
    if active_pv is not None:
        return active_pv

    assert default_pv.id is not None
    setting = await session.get(Setting, ACTIVE_PROMPT_SETTING_KEY)
    if setting is None:
        session.add(Setting(key=ACTIVE_PROMPT_SETTING_KEY, value=str(default_pv.id)))
    else:
        setting.value = str(default_pv.id)
        session.add(setting)

    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        existing_active = await _get_setting_active_prompt(session)
        if existing_active is not None:
            return existing_active
        raise

    return default_pv


async def get_active_prompt_version(session: AsyncSession) -> PromptVersion:
    """Return the active PromptVersion from Setting, auto-seeding v1-default if needed."""
    active_pv = await _get_setting_active_prompt(session)
    if active_pv is not None:
        return active_pv
    return await ensure_default_prompt_version(session)


async def get_prompt_version_by_id(
    session: AsyncSession, prompt_version_id: int
) -> PromptVersion | None:
    return await session.get(PromptVersion, prompt_version_id)


def prompt_version_to_config(pv: PromptVersion) -> PromptConfig:
    return PromptConfig(
        system_prompt=pv.system_prompt,
        user_prompt_template=pv.user_prompt_template,
        temperature=pv.temperature,
        top_p=pv.top_p,
        model_name=pv.model_name,
        prompt_version_id=pv.id,
        prompt_version_name=pv.name,
    )


def reconstruct_trace_prompt(
    pv: PromptVersion | None, trace: AnalysisTrace
) -> RenderedPrompt | None:
    """Deterministically reconstruct the exact prompt sent for an AnalysisTrace."""
    if pv is None:
        return None
    return render_prompt(
        pv.system_prompt,
        pv.user_prompt_template,
        hypothesis=trace.hypothesis_snapshot,
        article={
            "title": trace.article_title,
            "summary": trace.article_summary,
            "source": trace.article_source,
        },
        min_score=trace.min_score_snapshot,
    )
