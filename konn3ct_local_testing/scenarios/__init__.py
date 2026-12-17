"""Scenario registry for CLI and Local Web Dashboard."""

from __future__ import annotations

from typing import Dict, List, Optional

from scenarios.base import BaseScenario
from scenarios.hf001_two_party_audio import HF001TwoPartyAudioScenario
from scenarios.local_bot_load import LocalBotLoadScenario
from scenarios.network_resilience import NetworkResilienceScenario
from scenarios.signaling_interactions import SignalingInteractionsScenario
from scenarios.video_and_screenshare import VideoAndScreenShareScenario

# Add new developer scenarios here (see scenarios/template_scenario.py)
SCENARIO_LIST: List[BaseScenario] = [
    HF001TwoPartyAudioScenario(),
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
