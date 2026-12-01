"""Workflow transition unit tests for CASEFILE - event-driven transitions."""

from casefile.models.contracts import WorkflowState
from casefile.workflow.transitions import is_allowed
from casefile.workflow.triggers import Trigger


class TestWorkflowStateProperties:
    """Test WorkflowState enum properties."""

    def test_terminal_states(self) -> None:
        """Test terminal states cannot transition."""
        terminal_states = [
            WorkflowState.APPROVED,
            WorkflowState.REJECTED,
            WorkflowState.FAILED,
            WorkflowState.ESCALATION,
            WorkflowState.BUDGET_EXHAUSTED,
            WorkflowState.TIMEOUT,
            WorkflowState.MAX_STEPS_EXCEEDED,
            WorkflowState.MAX_REWORK_EXCEEDED,
        ]
        for state in terminal_states:
            assert state.is_terminal is True

    def test_non_terminal_states(self) -> None:
        """Test non-terminal states can transition."""
        non_terminal_states = [
            WorkflowState.RECEIVED,
            WorkflowState.EXTRACTION,
            WorkflowState.INVESTIGATION,
            WorkflowState.REVIEW,
            WorkflowState.REWORK_LOOP,
            WorkflowState.HUMAN_APPROVAL,
        ]
        for state in non_terminal_states:
            assert state.is_terminal is False

    def test_value_consistency(self) -> None:
        """Test state values match expected strings."""
        state_map = {
            WorkflowState.RECEIVED: "RECEIVED",
            WorkflowState.EXTRACTION: "EXTRACTION",
            WorkflowState.INVESTIGATION: "INVESTIGATION",
            WorkflowState.REVIEW: "REVIEW",
            WorkflowState.REWORK_LOOP: "REWORK_LOOP",
            WorkflowState.HUMAN_APPROVAL: "HUMAN_APPROVAL",
            WorkflowState.APPROVED: "APPROVED",
            WorkflowState.REJECTED: "REJECTED",
        }
        for state, expected_value in state_map.items():
            assert state.value == expected_value


class TestValidTransitions:
    """Test valid event-driven workflow transitions."""

    def test_claim_validated_to_extraction(self) -> None:
        """CLAIM_VALIDATED triggers RECEIVED → EXTRACTION."""
        assert is_allowed(WorkflowState.RECEIVED, Trigger.CLAIM_VALIDATED)

    def test_extraction_succeeded_to_investigation(self) -> None:
        """EXTRACTION_SUCCEEDED triggers EXTRACTION → INVESTIGATION."""
        assert is_allowed(WorkflowState.EXTRACTION, Trigger.EXTRACTION_SUCCEEDED)

    def test_investigation_succeeded_to_review(self) -> None:
        """INVESTIGATION_SUCCEEDED triggers INVESTIGATION → REVIEW."""
        assert is_allowed(WorkflowState.INVESTIGATION, Trigger.INVESTIGATION_SUCCEEDED)

    def test_review_approved_to_human_approval(self) -> None:
        """REVIEW_APPROVED triggers REVIEW → HUMAN_APPROVAL."""
        assert is_allowed(WorkflowState.REVIEW, Trigger.REVIEW_APPROVED)

    def test_review_rejected_to_rejected(self) -> None:
        """REVIEW_REJECTED triggers REVIEW → REJECTED."""
        assert is_allowed(WorkflowState.REVIEW, Trigger.REVIEW_REJECTED)

    def test_review_rework_requested_to_rework_loop(self) -> None:
        """REWORK_REQUESTED triggers REVIEW → REWORK_LOOP."""
        assert is_allowed(WorkflowState.REVIEW, Trigger.REWORK_REQUESTED)

    def test_rework_dispatched_to_investigation(self) -> None:
        """REWORK_DISPATCHED triggers REWORK_LOOP → INVESTIGATION."""
        assert is_allowed(WorkflowState.REWORK_LOOP, Trigger.REWORK_DISPATCHED)


class TestInvalidTransitions:
    """Test that invalid transitions are rejected."""

    def test_received_cannot_jump_to_review(self) -> None:
        """RECEIVED cannot jump directly to REVIEW."""
        assert not is_allowed(WorkflowState.RECEIVED, Trigger.REVIEW_APPROVED)

    def test_terminal_irreversible(self) -> None:
        """Terminal states have no valid transitions."""
        assert not is_allowed(WorkflowState.APPROVED, Trigger.REVIEW_APPROVED)
        assert not is_allowed(WorkflowState.REJECTED, Trigger.INVESTIGATION_SUCCEEDED)

    def test_received_cannot_trigger_investigation(self) -> None:
        """RECEIVED cannot trigger INVESTIGATION_SUCCEEDED."""
        assert not is_allowed(WorkflowState.RECEIVED, Trigger.INVESTIGATION_SUCCEEDED)

    def test_extraction_cannot_trigger_review(self) -> None:
        """EXTRACTION cannot directly trigger REVIEW_APPROVED."""
        assert not is_allowed(WorkflowState.EXTRACTION, Trigger.REVIEW_APPROVED)


class TestTransitionMatrix:
    """Test the complete transition matrix is consistent."""

    def test_all_defined_transitions_work(self) -> None:
        """All documented transitions are valid."""
        defined_transitions = [
            (WorkflowState.RECEIVED, Trigger.CLAIM_VALIDATED),
            (WorkflowState.EXTRACTION, Trigger.EXTRACTION_SUCCEEDED),
            (WorkflowState.INVESTIGATION, Trigger.INVESTIGATION_SUCCEEDED),
            (WorkflowState.REVIEW, Trigger.REVIEW_APPROVED),
            (WorkflowState.REVIEW, Trigger.REVIEW_REJECTED),
            (WorkflowState.REVIEW, Trigger.REWORK_REQUESTED),
            (WorkflowState.REWORK_LOOP, Trigger.REWORK_DISPATCHED),
        ]

        for from_state, trigger in defined_transitions:
            assert is_allowed(from_state, trigger), f"Expected {from_state} + {trigger} → valid"

    def test_no_undefined_invalid_transitions(self) -> None:
        """Known-invalid combinations are indeed invalid."""
        invalid_combos = [
            (WorkflowState.RECEIVED, Trigger.REVIEW_APPROVED),
            (WorkflowState.EXTRACTION, Trigger.REVIEW_APPROVED),
            (WorkflowState.INVESTIGATION, Trigger.REVIEW_APPROVED),
            (WorkflowState.RECEIVED, Trigger.INVESTIGATION_SUCCEEDED),
            (WorkflowState.EXTRACTION, Trigger.INVESTIGATION_SUCCEEDED),
            (WorkflowState.REVIEW, Trigger.CLAIM_VALIDATED),
            (WorkflowState.REWORK_LOOP, Trigger.CLAIM_VALIDATED),
            (WorkflowState.APPROVED, Trigger.REVIEW_APPROVED),
            (WorkflowState.REJECTED, Trigger.INVESTIGATION_SUCCEEDED),
        ]

        for state, trigger in invalid_combos:
            assert not is_allowed(state, trigger), f"{state} + {trigger} should be invalid"


class TestTriggerSpecificity:
    """Test trigger specificity and ordering."""

    def test_trigger_ordering(self) -> None:
        """Test that triggers have the correct specificity."""
        # CLAIM_VALIDATED should only work from RECEIVED
        assert not is_allowed(WorkflowState.EXTRACTION, Trigger.CLAIM_VALIDATED)
        assert not is_allowed(WorkflowState.REVIEW, Trigger.CLAIM_VALIDATED)

        # REVIEW_APPROVED should only work from REVIEW
        assert not is_allowed(WorkflowState.INVESTIGATION, Trigger.REVIEW_APPROVED)
        assert not is_allowed(WorkflowState.REWORK_LOOP, Trigger.REVIEW_APPROVED)

    def test_rework_cycle(self) -> None:
        """Test full rework cycle: REVIEW → REWORK_LOOP → INVESTIGATION → REVIEW."""
        # REVIEW → REWORK_LOOP via REWORK_REQUESTED
        assert is_allowed(WorkflowState.REVIEW, Trigger.REWORK_REQUESTED)
        # REWORK_LOOP → INVESTIGATION via REWORK_DISPATCHED
        assert is_allowed(WorkflowState.REWORK_LOOP, Trigger.REWORK_DISPATCHED)
        # INVESTIGATION → REVIEW via INVESTIGATION_SUCCEEDED
        assert is_allowed(WorkflowState.INVESTIGATION, Trigger.INVESTIGATION_SUCCEEDED)
