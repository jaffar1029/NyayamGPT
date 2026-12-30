"""Run standalone from repository root; never use real credentials."""
import ctypes
import os
from pathlib import Path
import secrets
import socket
import time
from unittest.mock import patch

import bridge
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy import text
from streamlit.testing.v1 import AppTest

original = bridge.prepare
DEMO = Path(__file__).resolve().parent


def sqlite_setup(root, config):
    # Never let real environment credentials override the offline fixtures.
    os.environ.update(config)
    original(root, config)
    from app.main import app
    from app.db.session import DatabaseManager
    from app.db.models import Base
    engine = DatabaseManager._engine = create_async_engine("sqlite+aiosqlite://")

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.execute(text((DEMO / "limits.sql").read_text()))
            await conn.execute(text("CREATE TABLE alembic_version (version_num TEXT)"))
            await conn.execute(text("INSERT INTO alembic_version VALUES ('0001')"))
    import asyncio
    asyncio.run(setup())


def peak():
    if os.name == "nt":
        counters = (ctypes.c_size_t * 9)()
        if not ctypes.windll.psapi.GetProcessMemoryInfo(
                ctypes.c_void_p(-1), ctypes.byref(counters), ctypes.sizeof(counters)):
            raise ctypes.WinError()
        return counters[1] / 2**20
    import resource
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


def test():
    config = dict(DATABASE_URL="postgresql://offline:offline@localhost/test?sslmode=verify-full",
                  GROQ_API_KEY="offline", JWT_SECRET_KEY=secrets.token_hex(32))
    started = time.perf_counter()
    api = bridge.Backend(config)
    try:
        print("Ready", peak(), "MiB after", round(time.perf_counter()-started, 2), "seconds", flush=True)
        exercise(api)
    finally:
        api.close()


def exercise(api):
    password = secrets.token_hex(10) + "Az!1"

    def signup(name):
        return api.call("/auth/signup", dict(email=name + "@example.org", full_name=name,
                                             password=password, confirm_password=password))

    alice = signup("Alice")
    bob = signup("Robert")
    token = alice["access_token"]
    assert api.call("/chat/sessions", token=token) == []
    question = dict(message="Explain Article 21", language="hi", mode="lawyer")
    with patch("app.api.routes.chat.process_legal_query", return_value=dict(
            answer="Offline answer", is_valid=False, validation_unavailable=True,
            citations=[dict(law="Constitution", section="21")])) as graph:
        reply = api.call("/chat", question, token)
        assert graph.await_args.kwargs["language"] == "Hindi"
        assert reply["validation_unavailable"] and reply["citations"]
        sid = reply["session_id"]
        path = "/chat/sessions/" + sid
        messages = api.call(path, token=token)["messages"]
        assert len(messages) == 2 and messages[-1]["citations"]
        assert not api.call("/chat/sessions", token=bob["access_token"])
        for route, body, bearer, code in [
            (path, None, bob["access_token"], 403),
            ("/chat", dict(question, session_id=sid), bob["access_token"], 403),
            ("/chat", question, "", 401)]:
            try:
                api.call(route, body, bearer)
            except bridge.DemoError as e:
                assert e.args == (code,), e.args
            else:
                raise AssertionError("Access not denied")
        graph.assert_awaited_once()
    from app.agents import nodes
    answer = "Article 21 protects life and personal liberty. [1]"
    with patch.object(nodes, "translate_and_classify", return_value={}), \
         patch.object(nodes, "rewrite_and_expand_query", return_value={}), \
         patch.object(nodes, "generate_draft_answer", return_value=answer), \
         patch.object(nodes, "generate_constrained_answer", return_value=answer), \
         patch.object(nodes, "validate_and_refine", return_value=(answer, True, [])) as validate, \
         patch("app.agents.citation_resolver.resolve_citations", side_effect=lambda refs: refs), \
         patch("app.agents.reasoning.llm_generate", side_effect=AssertionError("Unexpected LLM")) as llm:
        result = api.call("/chat", dict(message="What does Article 21 protect?"), token)
        llm.assert_not_called()
        validate.assert_awaited_once()
        assert result["is_valid"] and result["citations"], result["answer"][:80]
    for _ in range(2):
        api.portal.call(bridge.charge, "test", 2)
    try:
        api.portal.call(bridge.charge, "test", 2)
    except bridge.DemoError as e:
        assert e.args == (429,)
    else:
        raise AssertionError("Quota bypass")
    rotated = api.call("/auth/refresh", {"refresh_token": alice["refresh_token"]})
    api.call("/auth/logout", {"refresh_token": rotated["refresh_token"]}, rotated["access_token"])
    try:
        api.call("/auth/refresh", {"refresh_token": rotated["refresh_token"]})
    except bridge.DemoError as e:
        assert e.args == (401,)
    else:
        raise AssertionError("Logged-out token was accepted")
    logged = api.call("/auth/login", dict(email="alice@example.org", password=password))
    assert sid in {row["id"] for row in api.call("/chat/sessions", token=logged["access_token"])}
    with patch.object(bridge, "Backend", return_value=api):
        ui = AppTest.from_file(str(DEMO / "streamlit_app.py"), default_timeout=15).run()
        assert not ui.exception and not ui.error, ui.error
        ui.text_input[0].input("alice@example.org")
        ui.text_input[1].input(password)
        ui.button[0].click().run()
        assert len(ui.selectbox) == 2 and not ui.error, ui.error
        with patch("app.api.routes.chat.process_legal_query", return_value=dict(
                answer="Offline UI", is_valid=False, validation_unavailable=True,
                citations=[dict(law="Constitution", section="21")])):
            ui.chat_input[0].set_value("What is Article 21?").run()
        assert len(ui.chat_message) == 2 and ui.warning and not ui.error
        assert len(ui.get("link_button")) == 1
        ui.sidebar.button[0].click().run()
        assert not ui.chat_message and len(ui.text_input) == 2
    print("Offline checks passed. Peak MiB:", peak())


if __name__ == "__main__":
    connect = socket.socket.connect
    def local_only(sock, address):
        if not isinstance(address, tuple) or address[0] in ("127.0.0.1", "::1"):
            return connect(sock, address)
        raise AssertionError("Network blocked")

    with patch.object(bridge, "prepare", sqlite_setup), patch.object(
            socket.socket, "connect", local_only):
        test()
