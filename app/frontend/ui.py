import os

import httpx
import streamlit as st

API = os.getenv("AGENT_API_URL", "http://127.0.0.1:9999").rstrip("/")
st.set_page_config(page_title="Multi AI Agent", layout="centered")
st.title("Multi AI Agent")

with st.sidebar:
    token = st.text_input(
        "API token", type="password", help="Required on protected servers."
    )
    if token != st.session_state.get("current_token"):
        st.session_state.current_token = token
        st.session_state.turns = []
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        response = httpx.get(f"{API}/capabilities", headers=headers, timeout=5)
        if response.status_code == 401:
            st.info("Enter your API token to continue.")
            st.stop()
        response.raise_for_status()
        options = response.json()
    except httpx.HTTPError:
        st.error("Cannot reach the chat service.")
        st.stop()
    model = st.selectbox("Model", options["models"])
    style = st.text_area("Response instructions", max_chars=1000)
    knowledge = st.checkbox("Search documents", disabled=not options["knowledge"])
    search = st.checkbox("Search the web", disabled=not options["search"])
    if knowledge:
        st.caption("Relevant excerpts are sent to the model provider.")
    if search:
        st.caption("A generated search query is sent to Tavily.")
    if st.button("Clear conversation"):
        st.session_state.turns = []


def display(turn):
    with st.chat_message(turn["role"]):
        st.text(turn["content"])
        if "result" in turn:
            result = turn["result"]
            for source in result["sources"]:
                name = (
                    source.get("url")
                    or f"{source['document']} · passage {source['passage']}"
                )
                with st.expander(f"[{source['id']}] {name}"):
                    st.text(source["excerpt"])
            with st.expander("Run details"):
                if result["cache_hit"]:
                    st.text("Cached answer · no model calls")
                else:
                    st.text(" → ".join(result["stages"]))
                st.text(f"{result['tokens']} tokens · {result['run_id']}")


for turn in st.session_state.turns:
    display(turn)

question = st.chat_input("Ask a question", max_chars=4000)
if question and question.strip():
    user = {"role": "user", "content": question.strip()}
    display(user)
    history = []
    remaining = 12000 - len(question)
    for turn in reversed(st.session_state.turns[-6:]):
        if len(turn["content"]) > min(remaining, 4000):
            break
        history.insert(0, {"role": turn["role"], "content": turn["content"]})
        remaining -= len(turn["content"])
    try:
        with st.spinner("Working on your question…"):
            response = httpx.post(
                f"{API}/chat",
                headers=headers,
                timeout=190,
                json={
                    "model_name": model,
                    "system_prompt": style,
                    "messages": [question],
                    "allow_search": search,
                    "use_knowledge": knowledge,
                    "history": history,
                },
            )
        result = response.json()
        if response.is_success:
            assistant = {
                "role": "assistant",
                "content": result["response"],
                "result": result,
            }
            st.session_state.turns = (st.session_state.turns + [user, assistant])[-20:]
            display(assistant)
        else:
            st.error(result.get("detail", "Request failed."))
            if result.get("run_id"):
                st.caption(result["run_id"])
    except (httpx.HTTPError, ValueError):
        st.error("The chat service is unavailable. Try again.")
