"""Offline provider regression tests; requests never leave MockTransport."""
import json
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from app.agents import graph, nodes, reasoning
from app.rag.vectorstore import DocumentMetadata, SearchResult
from app.core.config import Settings
from app.services.llm_client import LLMClient, LLMError


def completion(content, finish="stop"):
    return httpx.Response(200, json={"choices": [
        {"message": {"content": content}, "finish_reason": finish}
    ]})


class ProviderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.config = Settings(_env_file=None, groq_api_key="test-primary",
                               GEMINI_API_KEY="test-secondary", llm_provider="groq",
                               llm_fallback_provider="none", groq_model="openai/gpt-oss-120b")
        self.requests = []
        self.responses = []

        def respond(request):
            self.requests.append(request)
            result = self.responses.pop(0)
            if isinstance(result, Exception):
                raise result
            return result

        self.client = LLMClient(self.config, httpx.MockTransport(respond))
        guard = patch.object(reasoning.get_llm_service(), "client", self.client)
        guard.start()
        self.addCleanup(guard.stop)

    async def test_groq_and_cache(self):
        self.responses = [completion('{"intent":"LEGAL_QUERY"}')]
        for _ in range(2):
            result = await reasoning.translate_and_classify("test")
            self.assertEqual(result["intent"], "LEGAL_QUERY")
        request, = self.requests
        body = json.loads(request.content)
        self.assertEqual(request.url.host, "api.groq.com")
        self.assertEqual(body["model"], self.config.groq_model)
        self.assertEqual(body["response_format"]["type"], "json_object")
        self.assertEqual(request.headers["authorization"], "Bearer test-primary")

    async def test_configured_fallback(self):
        self.config.llm_fallback_provider = "gemini"
        self.responses = [httpx.Response(404), completion("ok")]
        self.assertEqual(await self.client.generate("system", "query"), "ok")
        self.assertEqual(self.requests[1].url.host, "generativelanguage.googleapis.com")
        self.assertEqual(self.requests[1].headers["authorization"], "Bearer test-secondary")
        self.assertEqual(json.loads(self.requests[1].content)["model"], self.config.gemini_model)

    async def test_gemini_primary(self):
        self.config.llm_provider = "gemini"
        self.config.groq_api_key = ""
        self.responses = [completion("answer")]
        await reasoning.generate_draft_answer("q", "context")
        self.assertEqual(self.requests[0].url.host, "generativelanguage.googleapis.com")

    async def test_rate_limit(self):
        self.responses = [httpx.Response(429, headers={"Retry-After": "30"})]
        for prompt in ("one", "two"):
            with self.assertRaisesRegex(LLMError, "rate limited"):
                await self.client.generate("system", prompt)
        self.assertEqual(len(self.requests), 1)

    async def test_timeout_and_fail_closed(self):
        self.responses = [httpx.ReadTimeout("private"), httpx.Response(401, text="private"),
                          completion("{}", "length"), completion("not json")]
        for _ in range(4):
            with self.assertRaises(LLMError) as exc:
                await self.client.generate("system", "query", structured=True)
            self.assertNotIn("private", str(exc.exception))
        self.assertEqual(len(self.requests), 4)
        self.config.groq_api_key = ""
        with self.assertRaisesRegex(LLMError, "key missing"):
            await self.client.generate("system", "query")

    async def test_transient_retry(self):
        self.responses = [httpx.Response(503), completion("ok")]
        with patch("app.services.llm_client.asyncio.sleep", new_callable=AsyncMock) as sleep:
            self.assertEqual(await self.client.generate("system", "query"), "ok")
            sleep.assert_awaited_once()

    async def test_validation_not_cached(self):
        self.responses = [completion('{"is_valid":true}'), completion('{"is_valid":true}')]
        for _ in range(2):
            result = await reasoning.validate_answer("q", "context", "answer")
            self.assertIn("error", result)
        self.assertEqual(len(self.requests), 2)

    async def test_skip_redundant_calls(self):
        state = await nodes.node_rewrite_query({"query": "Section 138 NI Act"})
        self.assertEqual(state["expanded_queries"], ["Section 138 NI Act"])
        await nodes.node_collect_missing_details({"query": "q", "clarification_question": "Where?"})
        self.assertFalse(self.requests)

    async def test_citations_and_context(self):
        self.responses = [completion('{"citations":[]}')]
        self.assertEqual(await reasoning.extract_citations("An uncited answer."), [])
        context = "".join(f"[Document {i}] " + "a"*6000 + "\n" for i in range(4))
        clipped = reasoning.truncate_context(context, 3000)
        self.assertLessEqual(len(clipped), 3000)
        self.assertEqual(clipped.count("[Document "), 4)

    async def test_complete_graph_over_mock_http(self):
        self.responses = [
            completion(json.dumps(dict(intent="LEGAL_QUERY", translated_query="NIA Section 138",
                                       original_language="English", confidence=.99))),
            completion("**See Section 138 NIA.** [1]"),
            completion(json.dumps(dict(is_valid=True, faithfulness_score=1, clarity_score=1,
                                       citation_accuracy=1, completeness_score=1, problems=[],
                                       required_fixes=[], hallucinated_citations=[]))),
        ]
        doc = SearchResult("Dishonour of cheque", DocumentMetadata.from_dict(
            dict(law_code="NIA", section_number="138", section_title="Dishonour")), .93, "one")
        cache = AsyncMock()
        cache.generate_key = lambda *args: "test"
        with patch.object(graph, "get_cache_service", return_value=cache), patch.object(
                nodes, "search_vectorstore", return_value=[doc]), patch.object(
                nodes.WebSearchService, "search_legal_sources", return_value=[]), patch(
                "app.agents.citation_resolver.resolve_citations", return_value=[]):
            result = await graph.LegalAssistantService().process_query("NIA Section 138")
        self.assertTrue(result["is_valid"], result)
        self.assertEqual(result["validation_attempts"], 1)
        self.assertEqual(len(self.requests), 3)
        self.assertTrue(all(r.url.host == "api.groq.com" for r in self.requests))
        self.assertNotIn("response_format", json.loads(self.requests[1].content))
        self.assertIn("response_format", json.loads(self.requests[2].content))

    async def test_draft_failure_skips_validation_and_extraction(self):
        self.responses = [httpx.Response(404)]
        state = await nodes.node_draft_answer(dict(query="q", context="[Document 1] evidence"))
        self.assertEqual(nodes.should_validate(state), "skip_validation")
        result = await nodes.node_extract_citations(state)
        self.assertFalse(result["is_valid"])
        self.assertEqual(len(self.requests), 1)
