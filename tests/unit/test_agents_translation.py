"""
Unit Tests: Translator agent (deterministic translation service, no model call).

The agent must reuse the one translation path, keep the service's dual-hash
provenance, and map the translation taxonomy onto typed agent errors rather
than inventing its own failure vocabulary.
"""

from uuid import UUID, uuid4

import pytest

from casefile.agents.base import AgentFailedError
from casefile.agents.context import AgentContext
from casefile.agents.results import AgentErrorCategory
from casefile.agents.translator import TranslatorAgent
from casefile.models.contracts import TranslationAgentRequest
from casefile.models.domain import AgentType
from casefile.translation.contracts import compute_sha256
from casefile.translation.fake import FakeTranslationServiceClient

_SPANISH = "Informe de accidente: dano en el parachoques delantero, reclamacion 1200 EUR."
_ENGLISH = "Accident report: damage to the front bumper, claim 1200 EUR."


def _context(run_id: UUID) -> AgentContext:
    return AgentContext(claim_id=uuid4(), workflow_run_id=run_id, agent=AgentType.TRANSLATOR)


def _request(
    run_id: UUID,
    *,
    text: str = _SPANISH,
    source_language: str | None = None,
    target_language: str = "en",
) -> TranslationAgentRequest:
    return TranslationAgentRequest(
        workflow_id=run_id,
        text=text,
        source_language=source_language,
        target_language=target_language,
    )


def _failure(
    client: FakeTranslationServiceClient, request: TranslationAgentRequest, run_id: UUID
) -> AgentFailedError:
    with pytest.raises(AgentFailedError) as exc_info:
        TranslatorAgent(client).run(request, _context(run_id))
    return exc_info.value


@pytest.mark.unit
class TestTranslatorAgent:
    def test_translates_and_keeps_dual_hash_provenance(self) -> None:
        run_id = uuid4()
        client = FakeTranslationServiceClient()

        result, record = TranslatorAgent(client).run(_request(run_id), _context(run_id))

        assert result.workflow_id == run_id
        assert result.source_language == "es"
        assert result.target_language == "en"
        assert result.was_translated is True
        assert "accident report" in result.translated_text.lower()
        assert result.original_content_hash == compute_sha256(_SPANISH)
        assert result.translated_content_hash == compute_sha256(result.translated_text)
        assert record.agent is AgentType.TRANSLATOR
        assert record.status == "SUCCESS"
        assert record.output_contract_type == "translation_agent_result"
        assert record.provider_name == client.provider_name
        assert record.input_tokens == 0
        assert record.output_tokens == 0
        assert record.error is None

    def test_english_text_is_not_translated(self) -> None:
        run_id = uuid4()
        client = FakeTranslationServiceClient()

        result, _ = TranslatorAgent(client).run(
            _request(run_id, text=_ENGLISH, source_language="en"), _context(run_id)
        )

        assert result.was_translated is False
        assert result.source_language == "en"
        assert result.translated_text == _ENGLISH
        assert (
            result.original_content_hash
            == result.translated_content_hash
            == compute_sha256(_ENGLISH)
        )
        assert client.call_count == 1

    def test_timeout_maps_to_a_retryable_timeout_error(self) -> None:
        run_id = uuid4()
        client = FakeTranslationServiceClient()
        client.fail_with_timeout = True

        failure = _failure(client, _request(run_id), run_id)

        assert failure.error.code == "TRANSLATION_TIMEOUT"
        assert failure.error.category is AgentErrorCategory.TIMEOUT
        assert failure.error.retryable is True
        assert failure.record is not None
        assert failure.record.status == "FAILURE"
        assert failure.record.output_valid is False

    def test_unavailable_provider_is_reported_as_provider_failure(self) -> None:
        run_id = uuid4()
        client = FakeTranslationServiceClient()
        client.fail_with_unavailable = True

        failure = _failure(client, _request(run_id), run_id)

        assert failure.error.code == "TRANSLATION_UNAVAILABLE"
        assert failure.error.category is AgentErrorCategory.PROVIDER

    def test_ambiguous_detection_fails_closed(self) -> None:
        run_id = uuid4()
        client = FakeTranslationServiceClient()
        client.ambiguous_texts.add(_SPANISH.lower())

        failure = _failure(client, _request(run_id), run_id)

        assert failure.error.code == "AMBIGUOUS_LANGUAGE"
        assert failure.error.category is AgentErrorCategory.INVALID_INPUT

    def test_unsupported_source_language_is_rejected_before_any_call(self) -> None:
        run_id = uuid4()
        client = FakeTranslationServiceClient()

        failure = _failure(client, _request(run_id, source_language="it"), run_id)

        assert failure.error.code == "UNSUPPORTED_SOURCE_LANGUAGE"
        assert client.detection_call_count == 0
        assert client.call_count == 0

    def test_unsupported_target_language_is_rejected_before_any_call(self) -> None:
        run_id = uuid4()
        client = FakeTranslationServiceClient()

        failure = _failure(client, _request(run_id, target_language="ja"), run_id)

        assert failure.error.code == "UNSUPPORTED_TARGET_LANGUAGE"
        assert client.call_count == 0

    def test_empty_claim_text_is_rejected_before_any_call(self) -> None:
        run_id = uuid4()
        client = FakeTranslationServiceClient()

        failure = _failure(client, _request(run_id, text="   "), run_id)

        assert failure.error.code == "EMPTY_SOURCE_TEXT"
        assert client.call_count == 0
