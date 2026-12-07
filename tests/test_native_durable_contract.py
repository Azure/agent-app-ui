"""The UI must address the durable names the Container Apps orchestrator registers.

The orchestrator hosts its agent with DurableAIAgentWorker(deployment_mode="isolated_v2").
These tests build that real worker and compare its registrations with the names the UI
client actually sends, so a generation mismatch (``dafx-`` vs ``dafx-v2-``) fails here
instead of hanging every chat turn in a deployed environment.
"""

import asyncio
import unittest
from unittest.mock import Mock, patch

from agent_framework import Agent, AgentResponse, Content, Message
from agent_framework_durabletask import DurableAIAgentWorker, workflow_orchestrator_name
from durabletask.client import TaskHubGrpcClient
from durabletask.worker import TaskHubGrpcWorker

from gpt_rag_ui.clients.native_durable import NativeDurableClient
from test_native_ui import settings


def isolated_v2_entities(agent_name: str) -> set[str]:
    worker = TaskHubGrpcWorker(host_address="localhost:1")
    runtime = DurableAIAgentWorker(worker, deployment_mode="isolated_v2", process_legacy_entities=False)
    runtime.add_agent(Agent(client=Mock(), name=agent_name, instructions="test"), entity_id=agent_name)
    return set(worker._registry.entities)


class NativeDurableContractTests(unittest.TestCase):
    def setUp(self):
        self.settings = settings()
        self.backend = Mock(spec=TaskHubGrpcClient)
        self.client = NativeDurableClient(self.settings, client=self.backend)
        self.registered = isolated_v2_entities(self.settings.agent_name)

    def test_conversation_turn_targets_entity_registered_by_isolated_v2_worker(self):
        agent = Mock()
        agent.run.return_value = AgentResponse(messages=[Message("assistant", [Content.from_text("ok")])])
        with patch.object(self.client.agents, "get_agent", return_value=agent):
            asyncio.run(self.client.converse("session-1", "hello", options={}))
        address = agent.run.call_args.kwargs["session"].durable_session_id
        self.assertIn(address.entity_name, self.registered)

    def test_history_reads_entity_registered_by_isolated_v2_worker(self):
        self.backend.get_entity.return_value = None
        asyncio.run(self.client.history("session-1"))
        entity = self.backend.get_entity.call_args.args[0]
        self.assertIn(entity.entity, self.registered)

    def test_workflow_start_targets_isolated_v2_orchestrator_name(self):
        self.backend.schedule_new_orchestration.return_value = "instance-1"
        asyncio.run(self.client.start({"topic": "test"}, "instance-1"))
        scheduled = self.backend.schedule_new_orchestration.call_args.args[0]
        self.assertEqual(scheduled, workflow_orchestrator_name(self.settings.workflow_name))


if __name__ == "__main__":
    unittest.main()
