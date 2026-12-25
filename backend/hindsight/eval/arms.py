"""Evaluation arms: B0, B1, B2, B3, B3F, B3F_ALL, B3F_RAND, B3FM, A1, A2, P, M."""

from __future__ import annotations

ARM_B0 = "B0"  # Evans PRR
ARM_B1 = "B1"  # IC025 > 0
ARM_B2 = "B2"  # single LLM triage of B1 list
ARM_B3 = "B3"  # full Hindsight
ARM_B3F = "B3F"  # B3 + agent-selected Falsification Loop
ARM_B3F_ALL = "B3F_ALL"  # B3 + all 7 falsification tests
ARM_B3F_RAND = "B3F_RAND"  # B3 + k seeded random falsification tests
ARM_B3F_ABSTAIN = "B3F_ABSTAIN"  # B3F + dual pinned Judge abstention (NEEDS_HUMAN)
ARM_B3FM = "B3FM"  # B3F + Time-Locked Experiential Memory
ARM_A1 = "A1"  # no Skeptic
ARM_A2 = "A2"  # no Literature
ARM_P = "P"  # placebo
ARM_M = "M"  # masked names
ARM_NAMES_ONLY = "NAMES_ONLY"  # memorization probe: drug + event names only, zero evidence

ALL_ARMS = [
    ARM_B0,
    ARM_B1,
    ARM_B2,
    ARM_B3,
    ARM_B3F,
    ARM_B3F_ALL,
    ARM_B3F_RAND,
    ARM_B3F_ABSTAIN,
    ARM_B3FM,
    ARM_A1,
    ARM_A2,
    ARM_P,
    ARM_M,
    ARM_NAMES_ONLY,
]


def is_statistical_arm(arm: str) -> bool:
    return arm in (ARM_B0, ARM_B1)


__all__ = [
    "ARM_B0",
    "ARM_B1",
    "ARM_B2",
    "ARM_B3",
    "ARM_B3F",
    "ARM_B3F_ALL",
    "ARM_B3F_RAND",
    "ARM_B3F_ABSTAIN",
    "ARM_B3FM",
    "ARM_A1",
    "ARM_A2",
    "ARM_P",
    "ARM_M",
    "ARM_NAMES_ONLY",
    "ALL_ARMS",
    "is_statistical_arm",
]
