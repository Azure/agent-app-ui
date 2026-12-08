"""Native Foundry source markers become numbered, authenticated citations."""

import datetime
import json
import os
import re
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import unquote

from agent_framework import Content, Message
from agent_framework_durabletask import (
    DurableAgentState, DurableAgentStateMessage, DurableAgentStateResponse, read_agent_state,
)

from gpt_rag_ui.api import native_chat
from gpt_rag_ui.clients.native_metadata import MemoryMetadata
from gpt_rag_ui.services import citations, download_security as security
from gpt_rag_ui.services.native import NativeService
from test_native_ui import settings, NativePrincipal, TENANT, OID

PUBLIC_URL = "https://ui.example.com"
DOWNLOAD_PREFIX = PUBLIC_URL + "/api/download/"
SEARCH_ROOT = "https://srch-synthetic.search.windows.net/"
TITLE = "2017   Attention Is All You Need"
SHOWN_TITLE = "2017 Attention Is All You Need"
FILEPATH = "2017 - Attention Is All You Need.pdf"
SOURCES = "\n\n### Sources\n"
LINK = re.compile(r"\]\((https://ui\.example\.com/api/download/[^)#]+)\)")


def span(text, marker, occurrence=0):
    start = -1
    for _ in range(occurrence + 1):
        start = text.index(marker, start + 1)
    return start, start + len(marker)


def citation(text, marker, *, title=TITLE, filepath=FILEPATH, url=SEARCH_ROOT, occurrence=0, region=None):
    start, end = region or span(text, marker, occurrence)
    properties = {"annotation_index": 0}
    if filepath is not None:
        properties["filepath"] = filepath
    return {
        "type": "citation", "title": title, "url": url, "additional_properties": properties,
        "annotated_regions": [{"type": "text_span", "start_index": start, "end_index": end}],
    }


def response(text, annotations):
    """AgentResponse.to_dict() shape returned by the container_apps orchestrator."""
    return {"type": "agent_response", "messages": [{
        "type": "message", "role": "assistant", "contents": [
            {"type": "text", "text": text, "additional_properties": {}, "annotations": annotations},
        ], "additional_properties": {},
    }], "additional_properties": {}}


def split(rendered):
    body, _, sources = rendered.partition(SOURCES)
    return body, sources.split("\n") if sources else []


class NativeCitationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.owner = NativePrincipal(TENANT, OID, "authenticated")
        self.manager = security.DownloadTokenManager(
            secret="synthetic-native-citation-secret", public_url=PUBLIC_URL, native=True,
        )
        auth = AsyncMock(return_value={
            "authorized": True, "tenant_id": TENANT, "object_id": OID,
            "access_token": "authenticated", "copilot_session_id": "",
        })
        self.service = NativeService(settings(), MemoryMetadata(), durable=SimpleNamespace())
        for manager in (
            patch.dict(os.environ, {}, clear=True),
            patch.object(native_chat, "_get_auth_info", auth),
            patch.object(native_chat, "get_service", return_value=self.service),
            patch.object(citations, "native_downloads_enabled", return_value=True),
            patch.object(citations, "get_download_tokens", return_value=self.manager),
            patch.object(citations, "STORAGE_ACCOUNT_NAME", "synthetic"),
            patch.object(citations, "DOCUMENTS_CONTAINER", "documents"),
            patch.object(citations, "IMAGES_CONTAINER", "images"),
            patch.object(citations, "CONVERSATION_DOCUMENTS_CONTAINER", "uploads"),
            patch.object(citations, "generate_blob_sas_url", side_effect=AssertionError("SAS must not be used")),
        ):
            manager.start()
            self.addCleanup(manager.stop)
        self.id = (await self.service.create(self.owner, "conversational"))["id"]

    async def render(self, value):
        return await native_chat.display_output(self.id, value)

    def assert_no_leaks(self, rendered):
        for forbidden in ("【", "†", "search.windows.net", "blob.core.windows.net", "sig="):
            self.assertNotIn(forbidden, rendered)

    def grant(self, line):
        match = LINK.search(line)
        self.assertIsNotNone(match, line)
        grant = self.manager.verify(unquote(match.group(1)[len(DOWNLOAD_PREFIX):]))
        self.assertIsNotNone(grant)
        return grant

    async def test_search_citation_with_filepath_links_authenticated_download_route(self):
        text = "Transformers rely on attention 【10:2†source】."
        rendered = await self.render(response(text, [citation(text, "【10:2†source】")]))
        self.assert_no_leaks(rendered)
        body, sources = split(rendered)
        self.assertEqual(body, "Transformers rely on attention [1].")
        self.assertEqual(len(sources), 1)
        self.assertTrue(sources[0].startswith(f"1. [{SHOWN_TITLE}]({DOWNLOAD_PREFIX}"), sources[0])
        grant = self.grant(sources[0])
        self.assertEqual((grant.container, grant.blob_name, grant.conversation_id),
                         ("documents", FILEPATH, self.id))

    async def test_search_root_url_without_filepath_is_title_only(self):
        text = "Answer 【3:0†source】."
        rendered = await self.render(response(text, [citation(text, "【3:0†source】", filepath=None)]))
        self.assert_no_leaks(rendered)
        self.assertEqual(split(rendered), ("Answer [1].", [f"1. {SHOWN_TITLE}"]))

    async def test_two_documents_across_three_markers_number_by_first_appearance(self):
        text = "A 【4:0†source】 B 【4:1†source】 C 【4:2†source】."
        annotations = [
            citation(text, "【4:0†source】"),
            citation(text, "【4:1†source】", title="Second", filepath="second.pdf"),
            citation(text, "【4:2†source】"),
        ]
        rendered = await self.render(response(text, annotations))
        self.assert_no_leaks(rendered)
        body, sources = split(rendered)
        self.assertEqual(body, "A [1] B [2] C [1].")
        self.assertEqual(len(sources), 2)
        self.assertTrue(sources[0].startswith(f"1. [{SHOWN_TITLE}]("))
        self.assertTrue(sources[1].startswith("2. [Second]("))
        self.assertEqual(self.grant(sources[1]).blob_name, "second.pdf")

    async def test_marker_without_annotation_is_stripped(self):
        rendered = await self.render(response("Answer 【3:0†source】 done 【7†doc】.", []))
        self.assertEqual(rendered, "Answer  done .")

    async def test_span_not_pointing_at_marker_keeps_text_unnumbered(self):
        # Design choice: an admitted annotation whose span does not cover a marker
        # never changes the text and gets no inline [N], but it is still listed in
        # Sources (preserving the previous url_citation Sources behavior).
        text = "Plain claim here."
        rendered = await self.render(response(text, [citation(text, "", region=(0, 5), filepath=None)]))
        self.assertEqual(split(rendered), ("Plain claim here.", [f"1. {SHOWN_TITLE}"]))
        shifted = "Claim 【1:0†source】."
        start, end = span(shifted, "【1:0†source】")
        rendered = await self.render(response(shifted, [
            citation(shifted, "", region=(start + 1, end), filepath=None),
        ]))
        self.assertEqual(split(rendered), ("Claim .", [f"1. {SHOWN_TITLE}"]))

    async def test_duplicate_spans_replaced_once_and_nested_spans_rejected(self):
        text = "X 【1:0†source】."
        duplicate = citation(text, "【1:0†source】")
        duplicate["annotated_regions"] *= 2
        rendered = await self.render(response(text, [duplicate, citation(text, "【1:0†source】", title="Other")]))
        body, sources = split(rendered)
        self.assertEqual(body, "X [1].")
        self.assertEqual(len(sources), 1)
        text = "Y 【1†a【2†b】 end 【3:0†source】."
        annotations = [
            citation(text, "【1†a【2†b】", title="Nested A", filepath=None),
            citation(text, "【2†b】", title="Nested B", filepath=None),
            citation(text, "【3:0†source】"),
        ]
        rendered = await self.render(response(text, annotations))
        self.assert_no_leaks(rendered)
        body, sources = split(rendered)
        self.assertEqual(body, "Y  end [1].")
        self.assertEqual(sources[1:], ["2. Nested A", "3. Nested B"])

    async def test_unsafe_filepaths_never_link(self):
        for filepath in ("../x", "a/%2e%2e/b", "a\\b", "/abs", "a?b", "a#b", "https://evil/x",
                         "", "a//b", "./x", "a/\x00b", "x" * 1025):
            with self.subTest(filepath=filepath):
                text = "Claim 【1:0†source】."
                rendered = await self.render(response(text, [citation(text, "【1:0†source】", filepath=filepath)]))
                self.assert_no_leaks(rendered)
                self.assertEqual(split(rendered), ("Claim [1].", [f"1. {SHOWN_TITLE}"]))
                self.assertNotIn("/api/download/", rendered)

    async def test_url_targets_link_only_same_account_blobs_or_external_https(self):
        text = "Claim 【1:0†source】."
        for url in (
            SEARCH_ROOT, "https://srch.search.windows.net/indexes/x/docs/1",
            "https://other.blob.core.windows.net/documents/x.pdf",
            "http://synthetic.blob.core.windows.net/documents/x.pdf",
            "https://synthetic.blob.core.windows.net/documents/x.pdf?sig=synthetic",
            "javascript:alert(1)", "documents/../x.pdf", "other/x.pdf",
        ):
            with self.subTest(url=url):
                rendered = await self.render(response(text, [citation(text, "【1:0†source】", filepath=None, url=url)]))
                self.assert_no_leaks(rendered)
                self.assertEqual(split(rendered), ("Claim [1].", [f"1. {SHOWN_TITLE}"]))
        for url in ("https://synthetic.blob.core.windows.net/documents/x.pdf", "documents/x.pdf"):
            with self.subTest(url=url):
                rendered = await self.render(response(text, [citation(text, "【1:0†source】", filepath=None, url=url)]))
                self.assert_no_leaks(rendered)
                self.assertEqual(self.grant(split(rendered)[1][0]).blob_name, "x.pdf")
        rendered = await self.render(response(text, [
            citation(text, "【1:0†source】", filepath=None, url="https://learn.example.com/page", title="Web"),
        ]))
        self.assertEqual(split(rendered), ("Claim [1].", ["1. [Web](https://learn.example.com/page)"]))

    async def test_markdown_in_title_creates_no_link_or_html(self):
        title = "[Click](https://evil.example/x) <img src=x onerror=alert(1)> **bold** www.evil.example"
        text = "Claim 【1:0†source】."
        for filepath in (None, FILEPATH):
            with self.subTest(filepath=filepath):
                rendered = await self.render(response(text, [
                    citation(text, "【1:0†source】", title=title, filepath=filepath),
                ]))
                _, sources = split(rendered)
                self.assertEqual(len(sources), 1)
                self.assertNotIn("](https://evil", rendered)
                self.assertNotRegex(rendered, r"(?<!\\)<img")
                self.assertNotIn("**bold**", rendered)
                self.assertNotIn("www.evil", rendered)
                self.assertEqual(sources[0].count("]("), 0 if filepath is None else 1)
                if filepath:
                    self.grant(sources[0])

    async def test_restored_durable_history_python_core_field_annotations(self):
        text = "Saved answer 【5:1†source】."
        annotation = citation(text, "【5:1†source】")
        state = DurableAgentState()
        state.data.conversation_history.append(DurableAgentStateResponse(
            correlation_id="turn-1", created_at=datetime.datetime.now(datetime.timezone.utc),
            messages=[
                DurableAgentStateMessage.from_chat_message(Message(
                    role="user", message_id="q1",
                    contents=[Content.from_dict({"type": "text", "text": "Question 【9:9†source】"})])),
                DurableAgentStateMessage.from_chat_message(Message(
                    role="assistant", message_id="a1",
                    contents=[Content.from_dict({"type": "text", "text": text, "annotations": [annotation]})])),
            ],
        ))
        # Same read path as NativeDurableClient.history().
        history = read_agent_state(json.loads(json.dumps(state.to_dict(), default=str))).to_dict()[
            "data"]["conversationHistory"]
        content = history[0]["messages"][1]["contents"][0]
        self.assertNotIn("annotations", content)
        self.assertEqual(content["pythonCoreFields"]["fields"]["annotations"], [annotation])
        rendered = await self.render(history)
        self.assert_no_leaks(rendered)
        body, sources = split(rendered)
        self.assertEqual(body, "Question \n\nSaved answer [1].")
        self.assertEqual(len(sources), 1)
        self.assertEqual(self.grant(sources[0]).blob_name, FILEPATH)

    async def test_top_level_url_citation_offsets_are_replaced(self):
        text = "Hosted answer 【2:0†source】 and web 【2:1†source】."
        first, second = span(text, "【2:0†source】"), span(text, "【2:1†source】")
        value = {"output": [{"id": "msg", "type": "message", "role": "assistant", "content": [{
            "type": "output_text", "text": text, "annotations": [
                {"type": "url_citation", "url": "https://synthetic.blob.core.windows.net/documents/report.pdf",
                 "title": "Report", "start_index": first[0], "end_index": first[1]},
                {"type": "url_citation", "url": "https://learn.example.com/page",
                 "title": "Web", "start_index": second[0], "end_index": second[1]},
            ],
        }]}]}
        rendered = await self.render(value)
        self.assert_no_leaks(rendered)
        body, sources = split(rendered)
        self.assertEqual(body, "Hosted answer [1] and web [2].")
        self.assertEqual(self.grant(sources[0]).blob_name, "report.pdf")
        self.assertEqual(sources[1], "2. [Web](https://learn.example.com/page)")

    async def test_sources_are_bounded(self):
        markers = [f"【{index}:0†source】" for index in range(60)]
        text = " ".join(markers)
        annotations = [
            citation(text, marker, title=f"Doc {index}", filepath=None)
            for index, marker in enumerate(markers)
        ]
        rendered = await self.render(response(text, annotations))
        self.assert_no_leaks(rendered)
        body, sources = split(rendered)
        self.assertEqual(len(sources), 50)
        self.assertIn("[50]", body)
        self.assertNotIn("[51]", body)


if __name__ == "__main__":
    unittest.main()
