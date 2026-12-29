import unittest
from unittest.mock import AsyncMock, patch, Mock

from app.agents import nodes, graph, validator
from app.agents.citation_resolver import CitationResolver
from app.rag.vectorstore import DocumentMetadata, SearchResult

GOOD = dict(is_valid=True, faithfulness_score=1, citation_accuracy=1,
            completeness_score=1, clarity_score=1)


class PipelineTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        guard = patch("app.agents.reasoning.llm_generate", side_effect=AssertionError("Unexpected API call"))
        self.api = guard.start()
        self.addCleanup(guard.stop)
        self.addCleanup(self.api.assert_not_called)
        self.meta = DocumentMetadata.from_dict(dict(law_code="NIA", section_number=138,
                                                   section_title="Dishonour", section_id="NIA_138"))
        self.doc = SearchResult("Dishonour of cheque", self.meta, .8, "a")

    def test_metadata(self):
        self.assertEqual(self.meta.to_dict(), dict(law="NIA", section="138", title="Dishonour",
                                                  source_url="", doc_id="NIA_138"))
        self.assertEqual(DocumentMetadata.from_dict(self.meta.to_dict()).section, "138")

    def test_retrieval(self):
        second = SearchResult("Second chunk", self.meta, .9, "b")
        other = SearchResult("Other", DocumentMetadata.from_dict({}), .7, "c")
        with patch.object(nodes, "search_vectorstore", return_value=[self.doc, second, other, self.doc]) as search:
            state = nodes.node_retrieve_docs(dict(query="Section 138 Negotiable Instruments Act"))
            self.assertEqual(len(state["retrieved_docs"]), 3)
            self.assertIn("NIA", str(search.call_args.kwargs["filter_metadata"]))
            self.assertIn("138", str(search.call_args.kwargs["filter_metadata"]))
        self.assertIn("article_number", str(nodes._provision_filter("Article 21")))

    async def test_empty(self):
        with patch.object(nodes, "search_vectorstore", return_value=[
            SearchResult("MVA Section 1\nTitle: \nTopics: general", self.meta, .9, "empty")]):
            state = nodes.node_retrieve_docs(dict(query="MVA Section 1"))
        result = await nodes.node_draft_answer(state)
        self.assertFalse(result["is_valid"])
        self.assertEqual(nodes.should_validate(result), "skip_validation")

    async def test_missing_exact_provision_cannot_use_web_snippets(self):
        for query, hits in [("BNS Section 106", []),
                            ("NIA Sections 138 and 81A", [self.doc]),
                            ("Article 370", [])]:
            with patch.object(nodes, "search_vectorstore", return_value=hits):
                state = nodes.node_retrieve_docs(dict(query=query, mode="web", language="Hindi"))
            self.assertEqual(nodes.should_search_web(state), "draft")
            state["related_cases"] = [{"snippet": "Unrelated web result"}]
            result = await nodes.node_draft_answer(state)
            self.assertTrue(result["awaiting_search_approval"])
            self.assertFalse(result["is_valid"])
            self.assertFalse(result["retrieved_docs"])
            self.assertIn("कानूनी", result["final_answer"])

    def test_divorce_act_exact_filter(self):
        self.assertIn("IDA", str(nodes._provision_filter("Section 10 of the Divorce Act")))

    async def test_validation(self):
        for result in [dict(error="parse"), dict(GOOD, hallucinated_citations=["Section 999"])]:
            with patch.object(validator, "validate_answer", return_value=result), patch.object(
                    validator, "refine_answer", return_value="Answer [1].") as refine:
                _, valid, history = await validator.validate_and_refine("q", "[Document 1]", "Answer [1].", 3)
                self.assertFalse(valid)
                self.assertEqual(len(history), 1)
                self.assertEqual(refine.await_count, int("error" not in result))

    async def test_citation(self):
        resolver = CitationResolver.__new__(CitationResolver)
        resolver.cache = {}
        resolver.kanoon_client = AsyncMock()
        resolver.kanoon_client.search_section.side_effect = [
            dict(url="https://indiankanoon.org/search/?q=x", doc_id=None),
            dict(url="https://indiankanoon.org/doc/1/", doc_id=1)]
        for expected in (False, True, True):
            self.assertEqual((await resolver.resolve_citation("NIA", "138"))["verified"], expected)
        self.assertEqual(resolver.kanoon_client.search_section.await_count, 2)

    async def test_numbered_evidence(self):
        context = "[Document 1] Dishonour of cheque"
        agent = validator.ValidatorAgent()
        self.assertEqual(agent._validate_mode_requirements("**Yes.** [1]", context), [])
        with patch.object(validator, "validate_answer", return_value=GOOD):
            self.assertFalse((await agent.validate("q", context, "Answer [2].")).is_valid)
        with patch.object(nodes, "extract_citations") as extract:
            result = await nodes.node_extract_citations(dict(
                final_answer="Answer [1].", retrieved_docs=[self.meta.to_dict()]))
            extract.assert_not_awaited()
            self.assertEqual(result["citations"][0]["section"], "138")

    async def test_threshold_and_mode(self):
        with patch.object(validator, "refine_answer", return_value="Supported answer [1]."), patch.object(validator, "validate_answer", return_value=dict(
                GOOD, faithfulness_score=.6)):
            state = dict(query="q", context="[Document 1]", draft_answer="Supported answer [1].")
            self.assertFalse((await nodes.node_validate_answer(dict(state, mode="deep")))["is_valid"])
            self.assertTrue((await nodes.node_validate_answer(dict(state, mode="normal")))["is_valid"])

    async def test_graph(self):
        cache = AsyncMock()
        cache.generate_key = Mock(side_effect=lambda prefix, key: key)
        cache.get.return_value = None
        with patch.object(graph, "get_cache_service", return_value=cache), patch.object(
                nodes, "translate_and_classify", return_value={}), patch.object(
                nodes, "rewrite_and_expand_query", return_value={}), patch.object(
                nodes, "search_vectorstore", return_value=[self.doc]), patch.object(
                nodes, "generate_draft_answer", return_value="**See Section 138 NIA.** [1]"), patch.object(
                nodes, "generate_constrained_answer", return_value="**See Section 138 NIA.** [1]"), patch.object(
                nodes, "extract_citations", return_value=[]), patch(
                "app.agents.citation_resolver.resolve_citations", return_value=[]), patch.object(
                validator, "validate_answer", return_value=GOOD), patch.object(
                nodes.WebSearchService, "search_legal_sources", return_value=[]):
            service = graph.LegalAssistantService()
            for session, content in [("a", "one"), ("b", "one"), ("a", "two")]:
                result = await service.process_query("NIA Section 138", session_id=session,
                    chat_history=[dict(role="user", content=content)])
                self.assertTrue(result.get("is_valid"), result)
            self.assertEqual(len({call.args[0] for call in cache.get.await_args_list}), 3)

    async def test_live_reference_formats(self):
        with patch.object(validator, "validate_answer", return_value=GOOD):
            answer, valid, _ = await validator.validate_and_refine(
                "q", "[Document 1] evidence", "Answer \u30101\u3011[Document\u202f1].")
            self.assertEqual(answer, "Answer [1].")
            self.assertTrue(valid)
            for bad in ("Answer \u30102\u3011.", "File an FIR [1]."):
                _, valid, _ = await validator.validate_and_refine(
                    "q", "[Document 1] evidence", bad, max_attempts=1)
                self.assertFalse(valid)

    async def test_followup_classification(self):
        state = dict(query="Under that same section, how many days?",
                     chat_history=[dict(role="user", content="NIA Section 138"),
                                   dict(role="assistant", content="Not evidence")])
        with patch.object(nodes, "translate_and_classify", return_value={}) as classify:
            await nodes.node_classify_intent(state)
            prompt = classify.await_args.args[0]
            self.assertIn("NIA Section 138", prompt)
            self.assertNotIn("Not evidence", prompt)

    async def test_unavailable_validator(self):
        with patch.object(validator, "validate_answer", side_effect=RuntimeError("unavailable")):
            state = await nodes.node_validate_answer(dict(query="q", context="text", draft_answer="draft"))
        self.assertFalse(state["is_valid"])
        self.assertTrue(state["validation_unavailable"])
        with patch.object(nodes, "extract_citations") as extract:
            await nodes.node_extract_citations(state)
            extract.assert_not_awaited()

    async def test_definition_lookup(self):
        from app.rag import vectorstore
        store = Mock(spec=vectorstore.ChromaVectorStore)
        store.collection = Mock()
        store.collection.get.return_value = dict(
            ids=["a", "b"], documents=["definition", "other offence"],
            metadatas=[dict(law_code="BNS", section_number="303", section_title="Theft\n("),
                       dict(law_code="BNS", section_number="307", section_title="Theft After Preparation")])
        with patch.object(vectorstore, "get_default_vector_store", return_value=store):
            state = await nodes.node_rewrite_query(dict(query="What is theft under Indian criminal law?", mode="qa"))
            result = nodes.node_retrieve_docs(state)
        self.assertEqual([d["section"] for d in result["retrieved_docs"]], ["303"])
        store.search.assert_not_called()

    async def test_readiness(self):
        from app.api.routes.health import _check_database, _check_vector_store
        for status in ("healthy", "unhealthy"):
            with patch("app.db.session.DatabaseManager.health_check", return_value={"status": status}):
                self.assertEqual((await _check_database()).status, status)
        with patch("app.rag.vectorstore.get_default_vector_store") as store:
            store.return_value.get_collection_stats.return_value = {"count": 0}
            self.assertEqual((await _check_vector_store()).status, "unhealthy")

    async def test_language_and_mode(self):
        with patch.object(nodes, "translate_and_classify", return_value={"original_language": "Hindi"}):
            state = await nodes.node_classify_intent(dict(query="q", language="English"))
        self.assertEqual(state["language"], "English")
        self.assertEqual(nodes.should_search_web(dict(mode="web", local_docs_sufficient=True)), "search")
        state = await nodes.node_draft_answer(dict(query="q", language="Hindi"))
        self.assertIn("\u0915", state["final_answer"])
        self.assertFalse(state["is_valid"])
