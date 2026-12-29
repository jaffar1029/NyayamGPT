"""Streamlit entry point. Run from the repository root."""
import time
from urllib.parse import urlsplit

import streamlit as st

from bridge import Backend, DemoError

st.set_page_config(page_title="NyayamGPT | Indian law", page_icon="⚖️", layout="centered")
state = st.session_state
MODES = {"normal": "Standard", "lawyer": "Lawyer", "qa": "Q&A",
         "web": "Web search", "deep": "Deep research"}


@st.cache_resource(show_spinner="Checking legal sources and loading MiniLM…")
def backend():
    return Backend(st.secrets)


def remember(tokens):
    state.access = tokens["access_token"]
    state.refresh = tokens["refresh_token"]
    state.expires = time.time() + tokens["expires_in"] - 30


def login(api):
    action = st.radio("Account", ["Sign in", "Create account"], horizontal=True)
    signup = action == "Create account"
    with st.form("account", clear_on_submit=True):
        name = st.text_input("Full name") if signup else ""
        email = st.text_input("Email", max_chars=254)
        if signup:
            st.caption("Use 8–128 characters with upper and lower case, a digit and a symbol.")
        password = st.text_input("Password", type="password", max_chars=128)
        data = dict(email=email.strip(), password=password)
        if signup:
            data.update(full_name=name, confirm_password=st.text_input(
                "Confirm password", type="password", max_chars=128))
        if st.form_submit_button(action, type="primary"):
            tokens = api.call("/auth/signup" if signup else "/auth/login", data)
            remember(tokens)
            state.name = tokens["user"]["full_name"]
            st.rerun()


def render(message, warning=None):
    with st.chat_message(message["role"]):
        if warning:
            st.warning(warning)
        # Avoid loading remote images or HTML from generated or user text.
        st.text(message["content"])
        for item in message.get("citations") or []:
            label = f"{item.get('law') or item.get('act')} · {item['section']}"
            if item.get("title"):
                label += " — " + item["title"]
            st.text(label)
            url = item.get("url", "")
            if urlsplit(url).scheme == "https" and urlsplit(url).hostname:
                st.link_button("Official source" if item.get("verified") else "Reference · unverified", url)


def chat(api):
    from app.utils.language import SUPPORTED_LANGUAGES
    if time.time() >= state.expires:
        remember(api.call("/auth/refresh", {"refresh_token": state.refresh}))

    def request(path, body=None):
        return api.call(path, body, state.access)

    languages = {"auto": "Auto-detect", **SUPPORTED_LANGUAGES}
    with st.sidebar:
        st.text(state.name)
        if st.button("Sign out"):
            try:
                request("/auth/logout", {"refresh_token": state.refresh})
            finally:
                state.clear()
                st.rerun()
        language = st.selectbox("Answer language", languages.keys(), format_func=languages.get)
        mode = st.selectbox("Response mode", MODES.keys(), format_func=MODES.get)
        if mode in ("web", "deep"):
            st.caption("Research may send search terms to external services.")
        st.divider()
        if st.button("＋ New conversation", type="primary", use_container_width=True):
            state.sid = None
        st.subheader("Recent conversations")
        for row in request("/chat/sessions"):
            if st.button(row["title"], key="open_" + row["id"], use_container_width=True):
                state.sid = row["id"]

    sid = state.get("sid")
    warnings = state.setdefault("warnings", {})
    if sid:
        for msg in request("/chat/sessions/" + sid)["messages"]:
            fallback = "Saved answer · validation status not retained. Verify before relying on it."
            render(msg, warnings.get(msg["id"], fallback) if msg["role"] == "assistant" else None)
    else:
        st.subheader("What would you like to understand?")
        st.caption("Try: What does Article 21 of the Indian Constitution protect?")
    prompt = st.chat_input("Ask about Indian law", max_chars=2000)
    if prompt and prompt.strip():
        with st.spinner("Checking sources and preparing an answer…"):
            result = request("/chat", dict(message=prompt.strip(), mode=mode,
                                           language=language, session_id=sid))
            state.sid = result["session_id"]
            warning = None
            if not result["success"]:
                warning = "The answer could not be completed. Please try again."
            elif result["validation_unavailable"]:
                warning = "Validation unavailable. Check the cited sources independently."
            elif not result["is_valid"] and not (result["needs_clarification"] or result["awaiting_search_approval"]):
                warning = "This response has not passed validation. Verify it independently."
            saved = request("/chat/sessions/" + state.sid)["messages"]
            if saved and saved[-1]["role"] == "assistant" and saved[-1]["content"] == result["answer"]:
                warnings[saved[-1]["id"]] = warning
                st.rerun()
            st.warning("Could not confirm that this answer was saved.")
            render(dict(result, role="assistant", content=result["answer"]), warning)


st.title("⚖️ NyayamGPT")
st.caption("Indian law · Portfolio demo")
st.info("Legal information only, not legal advice. Verify citations with a qualified advocate. "
        "Chats are saved and processed by external AI services. Do not enter confidential details.")
try:
    api = backend()
    if "access" in state:
        chat(api)
    else:
        login(api)
except DemoError as exc:
    code = exc.args[0]
    if code == 429:
        st.warning("Too many attempts. Please wait a minute.")
    elif code in (401, 403) and "access" in state:
        state.clear()
        st.rerun()
    elif code in (400, 401, 403, 409, 422):
        st.error("Check your account details and input, then try again.")
    else:
        st.error("Request failed. Please try again later.")
except Exception:
    st.error("Demo unavailable. Check deployment settings, database migrations and packaged assets.")
