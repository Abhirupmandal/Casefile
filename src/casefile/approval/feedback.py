"""
Active Learning Feedback Service & PII Sanitization Subsystem (Phase 12 §6, Phase 12.7).

Provides:
- Robust, multi-pattern PII sanitization (names, addresses, phones, emails, SSNs, VINs, policies)
- Structured human adjuster feedback capture linked to approval decisions
- Durable persistence in approval_feedback table via UnitOfWork
- Strict separation of duties and privacy protection for training exemplars
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from casefile.models.contracts import ApprovalFeedback
from casefile.models.persistence import ClaimRecord, get_session_factory
from casefile.storage.errors import PersistenceError
from casefile.storage.unit_of_work import UnitOfWork
from casefile.workflow.context import Clock, SystemClock


class FeedbackCategory:
    """Standard feedback categories for adjuster corrections."""

    EVIDENCE_DISCREPANCY = "EVIDENCE_DISCREPANCY"
    POLICY_MISINTERPRETATION = "POLICY_MISINTERPRETATION"
    DAMAGE_OVERESTIMATE = "DAMAGE_OVERESTIMATE"
    DAMAGE_UNDERESTIMATE = "DAMAGE_UNDERESTIMATE"
    FALSE_FRAUD_FLAG = "FALSE_FRAUD_FLAG"
    MISSED_FRAUD_FLAG = "MISSED_FRAUD_FLAG"
    INCORRECT_EXTRACTION = "INCORRECT_EXTRACTION"
    COUNTER_OFFER_DISPUTE = "COUNTER_OFFER_DISPUTE"
    OTHER = "OTHER"

    ALL = (
        EVIDENCE_DISCREPANCY,
        POLICY_MISINTERPRETATION,
        DAMAGE_OVERESTIMATE,
        DAMAGE_UNDERESTIMATE,
        FALSE_FRAUD_FLAG,
        MISSED_FRAUD_FLAG,
        INCORRECT_EXTRACTION,
        COUNTER_OFFER_DISPUTE,
        OTHER,
    )


class PIISanitizer:
    """Industrial-strength regex & dictionary PII anonymizer."""

    _EMAIL_PATTERN = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b")
    _PHONE_PATTERN = re.compile(r"(?:\+?\d{1,3}[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b")
    _SSN_PATTERN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
    _CREDIT_CARD_PATTERN = re.compile(r"\b(?:\d{4}[ -]?){3}\d{4}\b")
    _VIN_PATTERN = re.compile(r"\b[A-HJ-NPR-Z0-9]{17}\b", re.IGNORECASE)
    _POLICY_PATTERN = re.compile(r"\b(?:POL|POLICY)[-_#]?[A-Za-z0-9-]+\b", re.IGNORECASE)
    _ADDRESS_PATTERN = re.compile(
        r"\b\d{1,5}\s+(?:[A-Za-z0-9#.-]+\s+){1,4}(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Drive|Dr|Lane|Ln|Way|Court|Ct|Circle|Cir)\b",
        re.IGNORECASE,
    )

    _SENSITIVE_KEY_SUBSTRINGS = (
        "claimant",
        "ssn",
        "social_security",
        "credit_card",
        "password",
        "secret",
        "token",
        "vin",
        "phone",
        "email",
        "address",
        "policy_number",
    )

    def sanitize_text(
        self,
        text: str,
        custom_entities: list[str] | None = None,
    ) -> str:
        """Sanitize raw text by replacing PII patterns and custom entities."""
        if not text:
            return ""

        result = text

        # 1. Redact custom known entities (e.g. claimant name, policy ID)
        if custom_entities:
            for entity in sorted(custom_entities, key=len, reverse=True):
                clean_ent = entity.strip()
                if len(clean_ent) >= 3:
                    # Case-insensitive boundary or literal replacement
                    escaped = re.escape(clean_ent)
                    result = re.sub(rf"(?i)\b{escaped}\b", "[REDACTED_NAME]", result)

        # 2. Redact structured PII patterns
        result = self._EMAIL_PATTERN.sub("[REDACTED_EMAIL]", result)
        result = self._SSN_PATTERN.sub("[REDACTED_SSN]", result)
        result = self._CREDIT_CARD_PATTERN.sub("[REDACTED_FINANCIAL]", result)
        result = self._VIN_PATTERN.sub("[REDACTED_VIN]", result)
        result = self._PHONE_PATTERN.sub("[REDACTED_PHONE]", result)
        result = self._POLICY_PATTERN.sub("[REDACTED_POLICY]", result)
        result = self._ADDRESS_PATTERN.sub("[REDACTED_ADDRESS]", result)

        return result

    def sanitize_dict(
        self,
        data: dict[str, Any] | None,
        custom_entities: list[str] | None = None,
    ) -> dict[str, Any] | None:
        """Recursively scrub PII from dictionary payloads for active learning."""
        if data is None:
            return None

        clean: dict[str, Any] = {}
        for k, v in data.items():
            k_lower = k.lower()
            if any(sub in k_lower for sub in self._SENSITIVE_KEY_SUBSTRINGS):
                clean[k] = "[REDACTED]"
            elif isinstance(v, str):
                clean[k] = self.sanitize_text(v, custom_entities)
            elif isinstance(v, dict):
                clean[k] = self.sanitize_dict(v, custom_entities)
            elif isinstance(v, list):
                clean[k] = [
                    (
                        self.sanitize_dict(item, custom_entities)
                        if isinstance(item, dict)
                        else (
                            self.sanitize_text(item, custom_entities)
                            if isinstance(item, str)
                            else item
                        )
                    )
                    for item in v
                ]
            elif isinstance(v, (int, float, bool, Decimal)):
                clean[k] = v
            else:
                clean[k] = str(v)

        return clean


class FeedbackService:
    """Service layer orchestrating human adjuster feedback lifecycle and persistence."""

    def __init__(
        self,
        sessions: sessionmaker[Session] | Engine,
        clock: Clock | None = None,
        sanitizer: PIISanitizer | None = None,
    ) -> None:
        if isinstance(sessions, sessionmaker):
            self._sessions = sessions
        else:
            self._sessions = get_session_factory(sessions)
        self._clock: Clock = clock or SystemClock()
        self._sanitizer: PIISanitizer = sanitizer or PIISanitizer()

    def _unit(self) -> UnitOfWork:
        return UnitOfWork(self._sessions)

    @property
    def sanitizer(self) -> PIISanitizer:
        return self._sanitizer

    def submit_feedback(
        self,
        approval_id: UUID,
        actor_id: str,
        category: str,
        adjuster_notes: str,
        overridden_recommendation: str | None = None,
        sample_context: dict[str, Any] | None = None,
    ) -> ApprovalFeedback:
        """Capture and persist structured adjuster feedback with automatic PII sanitization."""
        if not actor_id or not actor_id.strip():
            raise ValueError("actor_id is required")
        if not category or not category.strip():
            raise ValueError("category is required")
        if not adjuster_notes or not adjuster_notes.strip():
            raise ValueError("adjuster_notes is required")

        category_upper = category.strip().upper()
        if category_upper not in FeedbackCategory.ALL:
            category_upper = FeedbackCategory.OTHER

        with self._unit() as uow:
            try:
                approval = uow.approvals.get(approval_id)
            except PersistenceError as exc:
                raise ValueError(f"Approval request '{approval_id}' not found") from exc

            claim_id = approval.claim_id
            workflow_run_id = approval.workflow_run_id

            # Extract dynamic claimant entities from claim record if available
            custom_entities: list[str] = []
            claim_row = uow.session.get(ClaimRecord, str(claim_id))
            if claim_row is not None:
                if claim_row.customer_id and len(claim_row.customer_id.strip()) >= 3:
                    custom_entities.append(claim_row.customer_id)
                    custom_entities.extend(
                        [p for p in claim_row.customer_id.split() if len(p) >= 3]
                    )
                if claim_row.policy_number:
                    custom_entities.append(claim_row.policy_number)

            sanitized_notes = self._sanitizer.sanitize_text(
                adjuster_notes, custom_entities=custom_entities
            )
            sanitized_sample = self._sanitizer.sanitize_dict(
                sample_context, custom_entities=custom_entities
            )

            feedback = ApprovalFeedback(
                feedback_id=uuid4(),
                approval_id=approval_id,
                claim_id=claim_id,
                workflow_run_id=workflow_run_id,
                actor_id=actor_id.strip(),
                category=category_upper,
                adjuster_notes=sanitized_notes,
                overridden_recommendation=overridden_recommendation,
                sanitized_sample=sanitized_sample,
                created_at=self._clock.now(),
            )

            uow.feedback.save_feedback(feedback)
            uow.commit()

        return feedback

    def get_feedback(self, feedback_id: UUID) -> ApprovalFeedback | None:
        """Fetch a single feedback record by ID."""
        with self._unit() as uow:
            return uow.feedback.get_feedback(feedback_id)

    def list_for_approval(self, approval_id: UUID) -> list[ApprovalFeedback]:
        """List all feedback records attached to an approval request."""
        with self._unit() as uow:
            return uow.feedback.list_for_approval(approval_id)

    def list_for_claim(self, claim_id: UUID) -> list[ApprovalFeedback]:
        """List all feedback records attached to a claim."""
        with self._unit() as uow:
            return uow.feedback.list_for_claim(claim_id)

    def list_all(
        self,
        limit: int = 100,
        offset: int = 0,
        category: str | None = None,
    ) -> list[ApprovalFeedback]:
        """List feedback records across all claims with optional pagination and category filter."""
        with self._unit() as uow:
            return uow.feedback.list_all(limit=limit, offset=offset, category=category)
