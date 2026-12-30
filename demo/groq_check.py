"""One synthetic Streamlit query. Offline by default; --live uses Groq and Neon."""
import argparse
import json
import os
from pathlib import Path
import secrets
import time
import tomllib
from unittest.mock import patch

import httpx
from streamlit.testing.v1 import AppTest

import bridge
from neon_check import validate_url
from runtime_assets import PROJECT, SetupError

QUERY = "What does Article 21 of the Constitution of India protect? Cite only Article 21 and its document number."
EVIDENCE = "deprived of his life or personal liberty"
MODEL = "openai/gpt-oss-120b"


def require(ok, message):
    if not ok:
        raise SetupError(message)


def configuration():
    path = PROJECT / ".streamlit/secrets.toml"
    values = tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    config = bridge.credentials(values)
    validate_url(config["DATABASE_URL"], neon_only=True)
    require((os.getenv("GROQ_MODEL") or values.get("GROQ_MODEL", MODEL)) == MODEL,
            "Unexpected Groq model. Review the model before testing.")
    return config


class Meter:
    """Bound live calls to one classification, draft and validation; no retries."""
    def __init__(self, live):
        self.live = live
        self.calls = 0
        self.draft = ""
        self.failed = False

    async def send(self, request):
        body = json.loads(request.content)
        stage = self.calls
        if (self.failed or stage >= 3 or request.url.host != "api.groq.com"
                or body["model"] != MODEL or ("response_format" in body) != (stage != 1)):
            self.failed = True
            return httpx.Response(400)
        prompt = body["messages"][-1]["content"]
        if stage and (EVIDENCE not in " ".join(prompt.lower().split()) or "[Document 1]" not in prompt):
            self.failed = True
            return httpx.Response(400)
        if stage == 2 and (not self.draft or self.draft not in prompt):
            self.failed = True
            return httpx.Response(400)
        self.calls += 1
        start = time.perf_counter()
        if self.live:
            # An inner client sends the original request, never gateway retries.
            self.failed = True
            async with httpx.AsyncClient(follow_redirects=False) as client:
                response = await client.send(request)
            self.failed = not response.is_success
            if self.failed:
                response.headers.setdefault("retry-after", "60")
        else:
            fixture = [
                json.dumps(dict(intent="LEGAL_QUERY", translated_query=QUERY,
                                original_language="English", confidence=.99)),
                "Article 21 protects life and personal liberty. [1]",
                json.dumps(dict(is_valid=True, faithfulness_score=1, citation_accuracy=1,
                                completeness_score=1, clarity_score=1, problems=[],
                                required_fixes=[], hallucinated_citations=[])),
            ][stage]
            response = httpx.Response(200, json={"choices": [
                {"message": {"content": fixture}, "finish_reason": "stop"}]})
        print("Probe:", ("analysis", "draft", "validation")[stage], response.status_code,
              round(time.perf_counter() - start, 2), "seconds", flush=True)
        if response.is_success:
            payload = response.json()
            usage = payload.get("usage") or {}
            print("Probe: tokens", {k: usage[k] for k in
                  ("prompt_tokens", "completion_tokens", "total_tokens") if isinstance(usage.get(k), int)})
            if stage == 1:
                self.draft = payload["choices"][0]["message"]["content"].strip()
        return response


def check(live):
    if live:
        config = configuration()
        api = bridge.Backend(config)
    else:
        from offline import sqlite_setup
        config = dict(DATABASE_URL="postgresql://localhost/offline", GROQ_API_KEY="offline",
                      JWT_SECRET_KEY=secrets.token_hex(32))
        with patch.object(bridge, "prepare", sqlite_setup):
            api = bridge.Backend(config)
    try:
        exercise(api, live)
    finally:
        api.close()


def exercise(api, live):
    from app.agents import nodes, reasoning
    from app.core.config import settings
    from app.db.session import DatabaseManager
    from app.services.kanoon_client import IndianKanoonClient
    require(settings.llm_models == {"groq": MODEL}, "Unexpected provider configuration.")
    meter = Meter(live)
    client = reasoning.get_llm_service().client
    client.transport = httpx.MockTransport(meter.send)
    password = secrets.token_hex(20) + "Aa1!"
    tokens = api.call("/auth/signup", dict(email=secrets.token_hex(16) + "@example.org",
                      full_name="Synthetic Verification", password=password, confirm_password=password))
    docs = []
    replies = []
    call = api.call

    def observe(path, *args, **kwargs):
        result = call(path, *args, **kwargs)
        if path == "/chat":
            replies.append(result)
        return result

    convert = nodes._docs_to_dict_list

    def capture(hits):
        rows = convert(hits)
        docs.extend(rows)
        return rows

    with patch.object(bridge, "Backend", return_value=api), \
         patch.object(nodes, "_docs_to_dict_list", capture), \
         patch.object(nodes.WebSearchService, "search_legal_sources", return_value=[]), \
         patch.object(IndianKanoonClient, "search_section", return_value=None), \
         patch.object(api, "call", side_effect=observe):
        ui = AppTest.from_file(str(Path(__file__).resolve().with_name("streamlit_app.py")), default_timeout=150)
        ui.session_state["access"] = tokens["access_token"]
        ui.session_state["refresh"] = tokens["refresh_token"]
        ui.session_state["expires"] = time.time() + tokens["expires_in"]
        ui.session_state["name"] = "Synthetic Verification"
        ui.run()
        require(ui.chat_input and not ui.error, "Streamlit startup failed.")
        started = time.perf_counter()
        try:
            ui.chat_input[0].set_value(QUERY).run()
        finally:
            print("Probe: requests", meter.calls, "query seconds", round(time.perf_counter()-started, 2))
        require(len(replies) == 1, "Unexpected query count.")
        require(not client.cache, "Private LLM response retained in shared cache.")
        require(meter.calls == 3 and not meter.failed, "Provider or context check failed.")
        require(replies[0]["is_valid"] and replies[0]["validation_attempts"] == 1
                and not replies[0]["validation_unavailable"], "Validation did not pass.")
        require(not ui.exception and not ui.error and not ui.warning, "Check UI or validation warning.")
        require(any(t.value == meter.draft for t in ui.text), "Draft was not rendered.")
        sid = ui.session_state["sid"]
        if live:
            api.portal.call(DatabaseManager._engine.dispose)
        saved = api.call("/chat/sessions/" + sid, token=tokens["access_token"])["messages"]
        require([m["content"] for m in saved] == [QUERY, meter.draft], "History mismatch.")
        refs = saved[-1]["citations"] or []
        links = [link.proto.url for link in ui.get("link_button")]
        require(refs and links == [ref["url"] for ref in refs], "Citation persistence mismatch.")
        for ref in refs:
            require((ref.get("law") or ref.get("act")) in ("CONSTITUTION", "COI", "Constitution of India")
                    and str(ref["section"]) == "21" and any(
                        d["law"] in ("CONSTITUTION", "COI") and str(d["section"]) == "21"
                        and EVIDENCE in " ".join(d["text"].lower().split())
                        and (not d["source_url"] or ref["url"] == d["source_url"]) for d in docs),
                    "Citation does not match retrieved Article 21.")
        print("Probe: PASS", "LIVE" if live else "OFFLINE", len(docs), "documents,", len(refs),
              "citations; validation, rendering and history passed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="Use Neon and up to three Groq requests")
    args = parser.parse_args()
    try:
        check(args.live)
    except SetupError as exc:
        parser.exit(1, f"Probe: {exc}\n")
    except Exception as exc:
        parser.exit(1, f"Probe: stopped ({type(exc).__name__}); no automatic retry.\n")
