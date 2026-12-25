"""Seven standalone time-locked falsification tests."""

from __future__ import annotations

from hindsight.tests_stat.falsification.dechallenge_rechallenge import (
    run as dechallenge_rechallenge,
)
from hindsight.tests_stat.falsification.duplicate_robust import run as duplicate_robust
from hindsight.tests_stat.falsification.exclude_cosuspect import run as exclude_cosuspect
from hindsight.tests_stat.falsification.indication_matched_prr import (
    run as indication_matched_prr,
)
from hindsight.tests_stat.falsification.reporter_stratified import run as reporter_stratified
from hindsight.tests_stat.falsification.stimulated_reporting import run as stimulated_reporting
from hindsight.tests_stat.falsification.time_to_onset import run as time_to_onset

__all__ = [
    "dechallenge_rechallenge",
    "duplicate_robust",
    "exclude_cosuspect",
    "indication_matched_prr",
    "reporter_stratified",
    "stimulated_reporting",
    "time_to_onset",
]
