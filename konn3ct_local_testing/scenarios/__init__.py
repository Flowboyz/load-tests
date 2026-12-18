"""Scenario registry for CLI and Local/QA Web Dashboard."""

from __future__ import annotations

from typing import Dict, List, Optional

from scenarios.anp_network_profiles import ANPNetworkProfilesScenario
from scenarios.base import BaseScenario
from scenarios.hf001_two_party_audio import HF001TwoPartyAudioScenario
from scenarios.hf002_video_recovery import HF002VideoRecoveryScenario
from scenarios.local_bot_load import LocalBotLoadScenario
from scenarios.network_resilience import NetworkResilienceScenario
from scenarios.signaling_interactions import SignalingInteractionsScenario
from scenarios.soak_test import SoakTestScenario
from scenarios.video_and_screenshare import VideoAndScreenShareScenario

# Add new developer/QA scenarios here (see scenarios/template_scenario.py)
SCENARIO_LIST: List[BaseScenario] = [
    HF001TwoPartyAudioScenario(),
    ANPNetworkProfilesScenario(),
    HF002VideoRecoveryScenario(),
    SoakTestScenario(),
    VideoAndScreenShareScenario(),
    SignalingInteractionsScenario(),
    NetworkResilienceScenario(),
    LocalBotLoadScenario(),
]

SCENARIOS: Dict[str, BaseScenario] = {s.id: s for s in SCENARIO_LIST}


def list_scenarios() -> List[Dict]:
    return [
        {
            "id": s.id,
            "name": s.name,
            "category": s.category,
            "description": s.description,
            "default_options": s.default_options,
        }
        for s in SCENARIO_LIST
    ]


def get_scenario(suite_id: str) -> Optional[BaseScenario]:
    return SCENARIOS.get(suite_id)
