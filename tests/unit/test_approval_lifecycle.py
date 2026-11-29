"""Approval lifecycle contracts for CASEFILE.

Exercises the real request -> decision -> terminal-command types in
``casefile.approval.model``: required fields, deadline and role validation,
verdict coercion, partial-approval amount rules, and immutability. Service-level
lifecycle (races, expiry, idempotency) lives in ``test_approval_service.py``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from casefile.approval.model import (
    ApprovalActor,
    ApprovalDecision,
    ApprovalRequest,
    ApprovalRole,
    ApprovalVerdict,
    CancelApproval,
    ExpireApproval,
    HumanActor,
)
from casefile.models.domain import ApprovalStatus

_NOW = datetime(2026, 1, 1, tzinfo=UTC)


def _request(**overrides: Any) -> ApprovalRequest:
    payload: dict[str, Any] = {
        "workflow_run_id": uuid4(),
        "claim_id": uuid4(),
        "recommendation": {"notes": "Bumper estimate verified", "amount": "1500.00"},
        "requested_at": _NOW,
        "decision_deadline": _NOW + timedelta(hours=24),
    }
    payload.update(overrides)
    return ApprovalRequest(**payload)


def _human(actor_id: str = "reviewer-1") -> HumanActor:
    return HumanActor(actor_id=actor_id, display_name=f"Reviewer {actor_id}")


class TestApprovalRequest:
    """The request contract that opens a human-approval gate."""

    def test_request_defaults_are_pending_and_reviewer_scoped(self) -> None:
        request = _request()

        assert request.status == ApprovalStatus.PENDING
        assert request.required_role == ApprovalRole.CLAIM_REVIEWER
        assert request.confidence == pytest.approx(0.9)
        assert request.request_version == 1

    def test_deadline_must_follow_requested_at(self) -> None:
        with pytest.raises(ValidationError, match="decision_deadline must follow requested_at"):
            _request(decision_deadline=_NOW - timedelta(minutes=1))

    def test_confidence_is_bounded(self) -> None:
        with pytest.raises(ValidationError):
            _request(confidence=1.5)

    def test_requester_cannot_be_blank(self) -> None:
        with pytest.raises(ValidationError, match="requested_by cannot be empty"):
            _request(requested_by="   ")

    def test_request_is_immutable(self) -> None:
        request = _request()

        with pytest.raises(ValidationError):
            request.status = ApprovalStatus.APPROVED

    def test_to_domain_request_maps_recommendation_and_summary(self) -> None:
        request = _request()

        domain = request.to_domain_request()

        assert domain.approval_id == request.approval_id
        assert domain.workflow_run_id == request.workflow_run_id
        assert domain.required_role == ApprovalRole.CLAIM_REVIEWER.value
        assert domain.deadline == request.decision_deadline
        assert domain.reviewer_summary == "Bumper estimate verified"
        payout = domain.recommendation.estimated_payout
        assert payout is not None
        assert payout.amount == Decimal("1500.00")


class TestApprovalActor:
    """Actor identity: who is allowed to operate the gate."""

    def test_display_name_defaults_to_actor_id(self) -> None:
        actor = ApprovalActor(actor_id="ops-7")

        assert actor.display_name == "ops-7"
        assert actor.role == ApprovalRole.CLAIM_REVIEWER
        assert actor.is_human is True

    def test_unknown_role_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="Invalid approval role"):
            ApprovalActor(actor_id="ops-7", role="WIZARD")

    def test_human_alias_role_is_accepted(self) -> None:
        assert ApprovalActor(actor_id="ops-7", role="HUMAN").role == "HUMAN"

    def test_actor_id_cannot_be_blank(self) -> None:
        with pytest.raises(ValueError, match="actor identity fields cannot be empty"):
            ApprovalActor(actor_id="   ")

    def test_human_actor_admits_only_the_human_role(self) -> None:
        assert _human().role == "HUMAN"

        with pytest.raises(ValidationError):
            HumanActor(actor_id="agent-1", display_name="Agent", role="CLAIM_REVIEWER")  # type: ignore[arg-type]


class TestApprovalDecision:
    """The typed approve/reject command."""

    def test_decision_keyword_is_coerced_to_verdict(self) -> None:
        # ``decision`` is a legacy alias accepted by the before-validator.
        decision = ApprovalDecision.model_validate(
            {
                "approval_id": uuid4(),
                "actor": _human(),
                "decision": "APPROVE",
            }
        )

        assert decision.verdict == ApprovalVerdict.APPROVE
        assert decision.decision == ApprovalVerdict.APPROVE
        assert decision.decided_by == decision.actor

    def test_decision_key_defaults_to_a_non_empty_token(self) -> None:
        decision = ApprovalDecision(approval_id=uuid4(), actor=_human())

        assert decision.decision_key
        with pytest.raises(ValidationError, match="decision_key cannot be empty"):
            ApprovalDecision(approval_id=uuid4(), actor=_human(), decision_key="  ")

    def test_reject_cannot_carry_an_approved_amount(self) -> None:
        with pytest.raises(ValidationError, match="approved_amount cannot be specified for REJECT"):
            ApprovalDecision(
                approval_id=uuid4(),
                actor=_human(),
                verdict=ApprovalVerdict.REJECT,
                approved_amount=Decimal("10.00"),
            )

    def test_partial_approval_requires_both_amounts(self) -> None:
        with pytest.raises(ValidationError, match="requested_amount is required"):
            ApprovalDecision(
                approval_id=uuid4(),
                actor=_human(),
                verdict=ApprovalVerdict.APPROVE_PARTIAL,
                approved_amount=Decimal("500.00"),
            )

        with pytest.raises(ValidationError, match="approved_amount is required"):
            ApprovalDecision(
                approval_id=uuid4(),
                actor=_human(),
                verdict=ApprovalVerdict.APPROVE_PARTIAL,
                requested_amount=Decimal("500.00"),
            )

    def test_partial_approval_cannot_exceed_the_request(self) -> None:
        with pytest.raises(ValidationError, match="cannot exceed requested_amount"):
            ApprovalDecision(
                approval_id=uuid4(),
                actor=_human(),
                verdict=ApprovalVerdict.APPROVE_PARTIAL,
                requested_amount=Decimal("500.00"),
                approved_amount=Decimal("500.01"),
            )

    def test_amounts_are_limited_to_two_decimal_places(self) -> None:
        with pytest.raises(ValidationError, match="2 decimal places"):
            ApprovalDecision(
                approval_id=uuid4(),
                actor=_human(),
                approved_amount=Decimal("10.005"),
            )

    def test_amounts_must_be_positive(self) -> None:
        with pytest.raises(ValidationError, match="approved_amount must be positive"):
            ApprovalDecision(
                approval_id=uuid4(),
                actor=_human(),
                approved_amount=Decimal("0.00"),
            )

    def test_decision_is_immutable(self) -> None:
        decision = ApprovalDecision(approval_id=uuid4(), actor=_human())

        with pytest.raises(ValidationError):
            decision.verdict = ApprovalVerdict.REJECT


class TestTerminalCommands:
    """Expiry and cancellation commands share the same actor contract."""

    def test_expire_requires_identity(self) -> None:
        command = ExpireApproval(approval_id=uuid4(), actor=_human(), reason="deadline passed")

        assert command.reason == "deadline passed"

        with pytest.raises(ValidationError):
            # ``actor`` is required: omitting it is the point of the test.
            ExpireApproval(approval_id=uuid4())  # type: ignore[call-arg]

    def test_cancel_defaults_to_empty_reason(self) -> None:
        assert CancelApproval(approval_id=uuid4(), actor=_human()).reason == ""

    def test_commands_are_immutable(self) -> None:
        command = CancelApproval(approval_id=uuid4(), actor=_human())

        with pytest.raises(ValidationError):
            command.reason = "changed"
