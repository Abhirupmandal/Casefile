"""
Translator agent: multilingual claim intake behind a typed boundary.

A typed wrapper over :class:`casefile.translation.service.TranslationService`,
the one translation path in this codebase: language detection, deterministic
translation, caching and dual SHA-256 provenance all live there. The agent adds
the agent-layer pieces — request validation, the typed contract, an execution
record — and spends no tokens, because no model is called.
"""

from __future__ import annotations

from datetime import UTC, datetime

from casefile.agents.base import AgentFailedError
from casefile.agents.context import AgentContext
from casefile.agents.results import AgentError, AgentErrorCategory, AgentExecutionRecord
from casefile.models.contracts import (
    SUPPORTED_LANGUAGE_CODES,
    TranslationAgentRequest,
    TranslationAgentResult,
)
from casefile.models.domain import AgentType
from casefile.translation.contracts import TranslatedDocument, TranslationFailureReason
from casefile.translation.errors import TranslationError
from casefile.translation.protocols import TranslationServiceClientProtocol
from casefile.translation.service import TranslationService

# One vocabulary for every caller: the translation taxonomy becomes agent errors.
_ERROR_MAP: dict[TranslationFailureReason, tuple[AgentErrorCategory, str]] = {
    TranslationFailureReason.TIMEOUT: (AgentErrorCategory.TIMEOUT, "TRANSLATION_TIMEOUT"),
    TranslationFailureReason.PROVIDER_UNAVAILABLE: (
        AgentErrorCategory.PROVIDER,
        "TRANSLATION_UNAVAILABLE",
    ),
    TranslationFailureReason.AMBIGUOUS_LANGUAGE: (
        AgentErrorCategory.INVALID_INPUT,
        "AMBIGUOUS_LANGUAGE",
    ),
    TranslationFailureReason.UNSUPPORTED_LANGUAGE: (
        AgentErrorCategory.INVALID_INPUT,
        "UNSUPPORTED_LANGUAGE",
    ),
    TranslationFailureReason.EMPTY_CONTENT: (AgentErrorCategory.INVALID_INPUT, "EMPTY_SOURCE_TEXT"),
}


def agent_error_for(exc: TranslationError) -> AgentError:
    """Map a translation failure onto the agent error taxonomy."""
    category, code = _ERROR_MAP.get(exc.reason, (AgentErrorCategory.PROVIDER, "TRANSLATION_FAILED"))
    return AgentError(category=category, code=code, message=exc.message, retryable=exc.retryable)


def _supported_code(raw: str) -> str:
    """Normalize an ISO 639-1 code, or return '' when it is unsupported."""
    code = raw.strip().lower()
    return code if code in SUPPORTED_LANGUAGE_CODES else ""


class TranslatorAgent:
    """Specialized translator behind the typed boundary; no model call."""

    agent_type = AgentType.TRANSLATOR
    output_contract_type = "translation_agent_result"

    def __init__(self, client: TranslationServiceClientProtocol) -> None:
        self._service = TranslationService(client)

    def run(
        self, payload: TranslationAgentRequest, ctx: AgentContext
    ) -> tuple[TranslationAgentResult, AgentExecutionRecord]:
        """Normalize one claim text; returns the contract plus its record."""
        started = datetime.now(UTC)
        error = self._input_error(payload)
        if error is not None:
            raise AgentFailedError(error, self._record(ctx, started, error))

        try:
            document = self._service.translate_document(
                document_ref=f"claim:{ctx.claim_id}",
                content=payload.text,
                source_language=payload.source_language,
                target_language=_supported_code(payload.target_language),
                claim_id=ctx.claim_id,
            )
        except TranslationError as exc:
            error = agent_error_for(exc)
            raise AgentFailedError(error, self._record(ctx, started, error)) from exc

        return self._result(payload, document), self._record(ctx, started, None, document)

    @staticmethod
    def _input_error(payload: TranslationAgentRequest) -> AgentError | None:
        """Return the first request-level failure, before any client is touched."""
        if not payload.text.strip():
            return AgentError(
                category=AgentErrorCategory.INVALID_INPUT,
                code="EMPTY_SOURCE_TEXT",
                message="TranslationAgentRequest carries no claim text",
            )
        if not _supported_code(payload.target_language):
            return AgentError(
                category=AgentErrorCategory.INVALID_INPUT,
                code="UNSUPPORTED_TARGET_LANGUAGE",
                message=(
                    f"Unsupported target language {payload.target_language!r}. "
                    f"Supported: {sorted(SUPPORTED_LANGUAGE_CODES)}"
                ),
            )
        source = (payload.source_language or "auto").strip().lower()
        if source != "auto" and not _supported_code(source):
            return AgentError(
                category=AgentErrorCategory.INVALID_INPUT,
                code="UNSUPPORTED_SOURCE_LANGUAGE",
                message=(
                    f"Unsupported source language {payload.source_language!r}. "
                    f"Supported: {sorted(SUPPORTED_LANGUAGE_CODES)}"
                ),
            )
        return None

    def _result(
        self, payload: TranslationAgentRequest, document: TranslatedDocument
    ) -> TranslationAgentResult:
        """Turn the service's hashed evidence into the agent contract."""
        return TranslationAgentResult(
            workflow_id=payload.workflow_id,
            source_language=document.original_language,
            target_language=document.target_language,
            translated_text=document.translated_content,
            was_translated=document.was_translated,
            original_content_hash=document.original_content_hash,
            translated_content_hash=document.translated_content_hash,
        )

    def _record(
        self,
        ctx: AgentContext,
        started: datetime,
        error: AgentError | None,
        document: TranslatedDocument | None = None,
    ) -> AgentExecutionRecord:
        """Record the execution; no model tokens are spent, so they stay zero."""
        metadata = document.metadata if document is not None else {}
        return AgentExecutionRecord(
            execution_id=ctx.execution_id,
            workflow_run_id=ctx.workflow_run_id,
            agent=self.agent_type,
            started_at=started,
            status="FAILURE" if error is not None else "SUCCESS",
            input_correlation_id=ctx.correlation_id,
            output_contract_type=self.output_contract_type,
            latency_ms=int(float(metadata.get("latency_ms", 0.0))),
            provider_name=str(metadata.get("provider", "")),
            model_name=str(metadata.get("model", "")),
            attempts=1,
            output_valid=error is None,
            error=error,
        )
