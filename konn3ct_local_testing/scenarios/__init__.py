"""Scenario registry for CLI and Local/QA Web Dashboard."""

from __future__ import annotations

from typing import Dict, List, Optional

from scenarios.advanced_netem_recovery import AdvancedNetEmRecoveryScenario
from scenarios.anp_network_profiles import ANPNetworkProfilesScenario
from scenarios.base import BaseScenario
from scenarios.customer_journeys import CustomerJourneysScenario
from scenarios.cx_notifications_a11y import CXNotificationsA11yScenario
from scenarios.harness_self_test import HarnessSelfTestScenario
from scenarios.hf001_two_party_audio import HF001TwoPartyAudioScenario
from scenarios.hf0025_escaped_defects import HF0025EscapedDefectsScenario
from scenarios.hf002_video_recovery import HF002VideoRecoveryScenario
from scenarios.hf003_verification import HF003VerificationScenario
from scenarios.local_bot_load import LocalBotLoadScenario
from scenarios.multi_participant_recovery import MultiParticipantRecoveryScenario
from scenarios.network_resilience import NetworkResilienceScenario
from scenarios.physical_device_tracker import PhysicalDeviceTrackerScenario
from scenarios.signaling_interactions import SignalingInteractionsScenario
from scenarios.soak_test import SoakTestScenario
from scenarios.video_and_screenshare import VideoAndScreenShareScenario

SCENARIO_LIST: List[BaseScenario] = [
    HarnessSelfTestScenario(),
    HF0025EscapedDefectsScenario(),
    HF003VerificationScenario(),
    HF001TwoPartyAudioScenario(),
    HF002VideoRecoveryScenario(),
    ANPNetworkProfilesScenario(),
    AdvancedNetEmRecoveryScenario(),
    CXNotificationsA11yScenario(),
    MultiParticipantRecoveryScenario(),
    CustomerJourneysScenario(),
    SoakTestScenario(),
    VideoAndScreenShareScenario(),
    SignalingInteractionsScenario(),
    NetworkResilienceScenario(),
    PhysicalDeviceTrackerScenario(),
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
