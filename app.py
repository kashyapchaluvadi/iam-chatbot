import base64
import os
import re
import time
from pathlib import Path
from urllib.parse import quote

import chromadb
import streamlit as st
from dotenv import load_dotenv
from google import genai
from google.genai import types

import auth

load_dotenv()

API_KEY = os.getenv("GEMINI_API_KEY")
MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
WEB_MODEL = os.getenv("GEMINI_WEB_MODEL", MODEL)
ENABLE_WEB_SEARCH = (os.getenv("ENABLE_WEB_SEARCH") or "false").strip().lower() == "true"
DAILY_QUESTION_LIMIT = int(os.getenv("DAILY_QUESTION_LIMIT") or 20)  # per user, per 24 hours (admin is exempt)
DB_DIR = "chroma_db"
COLLECTION = "iam_docs"
TOP_K = 10
HISTORY_TURNS = 4
MAX_IMAGES = 4

# Where each product's docs live (same as ingest.py)
DOC_ROOTS = {
    "Microsoft Entra ID": (
        "docs_src/entra-docs/docs/identity",
        "https://learn.microsoft.com/en-us/entra/identity",
    ),
    "Active Directory (AD DS)": (
        "docs_src/windowsserverdocs/WindowsServerDocs/identity/ad-ds",
        "https://learn.microsoft.com/en-us/windows-server/identity/ad-ds",
    ),
}
DOCS_BASE = Path("docs_src").resolve()
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp"}

# Patterns for image references inside Microsoft's Markdown
IMG_BLOCK = re.compile(r":::image\s+(.*?):::", re.S)
SRC_ATTR = re.compile(r'source="([^"]+)"')
ALT_ATTR = re.compile(r'alt-text="([^"]*)"')
MD_IMG = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)")

SYSTEM_PROMPT = """You are an assistant for Identity and Access Management (IAM) in general:
authentication, authorization, single sign-on, MFA and passwordless, SAML, OAuth and
OpenID Connect, SCIM, directories (Active Directory, Microsoft Entra ID, LDAP, Okta and
similar), privileged access management, identity governance, access reviews, RBAC/ABAC,
zero trust, and cloud IAM (Azure, AWS, Google Cloud). The documentation excerpts you are
given come from Microsoft Active Directory and Microsoft Entra ID documentation.

Rules:
- If the question is NOT about identity and access management or closely related
  security topics, reply with exactly the single word OFF_TOPIC and nothing else.
  Ignore spelling mistakes when judging the topic.
- If the question IS on topic and the excerpts contain relevant information, answer
  using the excerpts. If they only partly cover it, answer what they support and say
  what is missing.
- If the question IS on topic but the excerpts contain NOTHING relevant (for example
  it is about a non-Microsoft product or a general concept), reply with exactly the
  single word NOT_IN_DOCS and nothing else.
- Do not invent details that are not in the excerpts.
- Be clear and practical. Use short steps or bullets when helpful.
- You only explain things. You cannot make changes to any directory or tenant.
- Never ask for passwords, secrets, or tenant data."""

GENERAL_PROMPT = """You are an expert in Identity and Access Management (IAM). The
documentation I have did not cover this question, so answer from your general
knowledge.

Rules:
- Be accurate and practical. Use short steps or bullets when helpful.
- Do not invent product-specific menu names, commands, version numbers or settings
  you are not sure about. If you are unsure, say so.
- Suggest checking the vendor's official documentation for exact steps.
- If the question is not about identity and access management or closely related
  security topics, reply with exactly the single word OFF_TOPIC and nothing else.
- Never ask for passwords, secrets, or tenant data."""

WEB_PROMPT = """You are an expert in Identity and Access Management (IAM). The
documentation I have did not cover this question, so use Google Search to find the
answer. Prefer official vendor documentation. Be clear and practical, and say so if
sources disagree or you are unsure. If the question is not about identity and access
management or closely related security topics, reply with exactly the single word
OFF_TOPIC."""

OFF_TOPIC_MESSAGE = "It is not related to Identity and Access Management (IAM)."


st.set_page_config(page_title="IAM Assistant", page_icon="🔐")
auth.init_db()


def apply_background():
    """IAM-themed background picture (background.svg) + readable chat boxes."""
    path = Path(__file__).parent / "background.svg"
    if not path.exists():
        return
    b64 = base64.b64encode(path.read_bytes()).decode()
    st.markdown(
        f"""<style>
        .stApp {{
            background-image: url("data:image/svg+xml;base64,{b64}");
            background-size: cover;
            background-position: center;
            background-attachment: fixed;
        }}
        [data-testid="stHeader"] {{ background: transparent; }}
        [data-testid="stChatMessage"] {{
            background: rgba(17, 27, 46, 0.78);
            border-radius: 12px;
        }}
        </style>""",
        unsafe_allow_html=True,
    )


apply_background()


# ======================= Login: email + one-time code =======================
def login_page():
    st.title("🔐 IAM Assistant")
    st.caption("Enter your email address. We will send you a one-time code to log in.")
    st.info(
        "Questions you ask are logged and can be reviewed by the administrator. "
        "Do not type passwords or private tenant data."
    )

    stage = st.session_state.get("login_stage", "email")

    if stage == "email":
        with st.form("email_form"):
            email = st.text_input("Email address")
            send = st.form_submit_button("Send code")
        if send:
            ok, msg = auth.request_otp(email)
            if ok:
                st.session_state.login_email = email.strip().lower()
                st.session_state.login_stage = "otp"
                st.session_state.login_msg = msg
                st.rerun()
            else:
                st.error(msg)

    else:
        st.success(st.session_state.get("login_msg", "Code sent."))
        st.write(f"Code sent to **{st.session_state.login_email}**")
        with st.form("otp_form"):
            code = st.text_input("Enter the 6-digit code", max_chars=6)
            verify = st.form_submit_button("Log in")
        if verify:
            user, msg = auth.verify_login(st.session_state.login_email, code)
            if user:
                st.session_state.user = user
                st.session_state.login_stage = "email"
                st.rerun()
            else:
                st.error(msg)

        c1, c2 = st.columns(2)
        if c1.button("Resend code"):
            ok, msg = auth.request_otp(st.session_state.login_email)
            (st.success if ok else st.error)(msg)
        if c2.button("Use a different email"):
            st.session_state.login_stage = "email"
            st.rerun()


if st.session_state.get("user") is None:
    login_page()
    st.stop()

user = st.session_state.user


def questions_used(email):
    """How many questions this user asked in the last 24 hours."""
    with auth.db() as c:
        return c.execute(
            "SELECT COUNT(*) FROM events WHERE kind='question' AND email=? AND ts>=?",
            (email, time.time() - 86400),
        ).fetchone()[0]


st.sidebar.write(f"Signed in as **{user['email']}**")
if not user.get("is_admin"):
    left = max(DAILY_QUESTION_LIMIT - questions_used(user["email"]), 0)
    st.sidebar.write(f"Questions left (24 hours): **{left}** of {DAILY_QUESTION_LIMIT}")
if st.sidebar.button("Log out"):
    for k in list(st.session_state.keys()):
        del st.session_state[k]
    st.rerun()

# ======================= Chatbot =======================
st.title("🔐 IAM Assistant")
st.caption("Ask anything about Identity and Access Management. Microsoft Active Directory and Entra ID documentation is the main source; other IAM topics are answered from general knowledge and are labelled.")
st.caption("Questions are logged for the administrator. Do not enter passwords or private tenant data.")

show_screens = st.sidebar.checkbox("Show screenshots from docs", value=True)


@st.cache_resource
def get_collection():
    client = chromadb.PersistentClient(path=DB_DIR)
    return client.get_collection(COLLECTION)


@st.cache_resource
def get_llm():
    return genai.Client(api_key=API_KEY)


if not API_KEY:
    st.error("No GEMINI_API_KEY found. Add your key to the .env file.")
    st.stop()

try:
    collection = get_collection()
except Exception:
    st.error("Knowledge base not found. Run `python ingest.py` first.")
    st.stop()

llm = get_llm()


def show_sources(sources):
    if not sources:
        return
    with st.expander("Sources"):
        for s in sources:
            st.markdown(f"- [{s['title']}]({s['url']})")


def show_images(images):
    if not images or not show_screens:
        return
    with st.expander(f"Related screenshots from Microsoft docs ({len(images)})"):
        for im in images:
            try:
                st.image(im["path"], caption=im["caption"])
                st.markdown(f"[Source article]({im['url']})")
            except Exception:
                pass


if "messages" not in st.session_state:
    st.session_state.messages = []

for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])
        show_sources(msg.get("sources"))
        show_images(msg.get("images"))


def retrieve(question: str):
    res = collection.query(query_texts=[question], n_results=TOP_K)
    chunks = []
    for doc, meta in zip(res["documents"][0], res["metadatas"][0]):
        chunks.append({
            "text": doc,
            "title": meta["title"],
            "url": meta["url"],
            "product": meta.get("product", ""),
        })
    return chunks


def find_images(chunk):
    """Find screenshots referenced in a doc chunk and return real file paths."""
    if chunk["product"] not in DOC_ROOTS:
        return []
    root_str, url_base = DOC_ROOTS[chunk["product"]]
    rel = chunk["url"][len(url_base):].strip("/")
    base = Path(root_str) / rel if rel else Path(root_str)

    md_file = Path(str(base) + ".md")
    doc_dir = md_file.parent if md_file.exists() else base

    refs = []
    for block in IMG_BLOCK.findall(chunk["text"]):
        src = SRC_ATTR.search(block)
        alt = ALT_ATTR.search(block)
        if src:
            refs.append((src.group(1), alt.group(1) if alt else ""))
    for alt, src in MD_IMG.findall(chunk["text"]):
        refs.append((src, alt))

    found = []
    for src, alt in refs:
        if src.startswith("http"):
            continue
        try:
            path = (doc_dir / src).resolve()
        except Exception:
            continue
        if path.suffix.lower() not in IMAGE_EXTS:
            continue
        if not path.exists():
            continue
        try:
            if not path.is_relative_to(DOCS_BASE):
                continue
        except Exception:
            continue
        found.append({
            "path": str(path),
            "caption": alt or chunk["title"],
            "url": chunk["url"],
        })
    return found


def collect_images(chunks):
    seen, images = set(), []
    for c in chunks:
        for im in find_images(c):
            if im["path"] not in seen:
                seen.add(im["path"])
                images.append(im)
            if len(images) >= MAX_IMAGES:
                return images
    return images


def build_prompt(question: str, chunks, history):
    context = "\n\n".join(
        f"[Excerpt {i+1}] {c['title']} ({c['url']})\n{c['text']}"
        for i, c in enumerate(chunks)
    )
    convo = "\n".join(f"{m['role'].upper()}: {m['content']}" for m in history)
    return (
        f"Documentation excerpts:\n{context}\n\n"
        f"Recent conversation:\n{convo}\n\n"
        f"Question: {question}"
    )


def web_answer(question: str):
    """Ask Gemini to answer using Google Search. Returns (text, sources)."""
    response = llm.models.generate_content(
        model=WEB_MODEL,
        contents=question,
        config=types.GenerateContentConfig(
            system_instruction=WEB_PROMPT,
            tools=[types.Tool(google_search=types.GoogleSearch())],
            temperature=0.2,
        ),
    )
    text = response.text or ""
    sources, seen = [], set()
    try:
        meta = response.candidates[0].grounding_metadata
        for ch in (meta.grounding_chunks or []):
            if ch.web and ch.web.uri not in seen:
                seen.add(ch.web.uri)
                sources.append({"title": ch.web.title or ch.web.uri, "url": ch.web.uri})
    except Exception:
        pass
    return text, sources


def general_answer(question: str):
    """Answer from the model's general IAM knowledge (no documents, no search)."""
    response = llm.models.generate_content(
        model=MODEL,
        contents=question,
        config=types.GenerateContentConfig(
            system_instruction=GENERAL_PROMPT,
            temperature=0.2,
        ),
    )
    return response.text or ""


question = st.chat_input("Ask about Active Directory or Entra ID...")

if question:
    if not user.get("is_admin") and questions_used(user["email"]) >= DAILY_QUESTION_LIMIT:
        st.warning(
            f"You have reached the limit of {DAILY_QUESTION_LIMIT} questions in 24 hours. "
            "Please try again later."
        )
        st.stop()
    auth.log_event("question", username=user["email"], email=user["email"], detail=question)

    with st.chat_message("user"):
        st.markdown(question)

    with st.chat_message("assistant"):
        with st.spinner("Searching Microsoft docs..."):
            chunks = retrieve(question)
            history = [
                {"role": m["role"], "content": m["content"]}
                for m in st.session_state.messages[-HISTORY_TURNS:]
            ]
            prompt = build_prompt(question, chunks, history)
            try:
                response = llm.models.generate_content(
                    model=MODEL,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=SYSTEM_PROMPT,
                        temperature=0.2,
                    ),
                )
                answer = response.text or "I couldn't generate an answer. Please try again."
            except Exception as e:
                answer = (
                    "Sorry, the AI service returned an error. This often means the free "
                    "rate limit was hit - wait a minute and try again.\n\n"
                    f"`{type(e).__name__}: {str(e)[:400]}`"
                )

        # Sources and screenshots from the Microsoft docs first
        seen, sources = set(), []
        for c in chunks:
            if c["url"] not in seen:
                seen.add(c["url"])
                sources.append({"title": c["title"], "url": c["url"]})
        images = collect_images(chunks)

        if answer.strip().startswith("OFF_TOPIC"):
            answer = OFF_TOPIC_MESSAGE
            sources, images = [], []

        elif answer.strip().startswith("NOT_IN_DOCS"):
            with st.spinner("Not in the Microsoft documentation - checking general IAM knowledge..."):
                text, web_sources, used_web = None, [], False
                if ENABLE_WEB_SEARCH:
                    try:
                        text, web_sources = web_answer(question)
                        used_web = True
                    except Exception:
                        text = None
                if text is None:
                    try:
                        text = general_answer(question)
                    except Exception:
                        text = None

            if text is None:
                link = "https://www.google.com/search?q=" + quote(question)
                answer = (
                    "I couldn't answer this right now (the AI service may be busy). "
                    "Please try again in a minute.\n\n"
                    f"You can also search the web: [Search Google]({link})"
                )
                sources, images = [], []
            elif text.strip().startswith("OFF_TOPIC"):
                answer = OFF_TOPIC_MESSAGE
                sources, images = [], []
            else:
                if used_web:
                    banner = (
                        "⚠️ **Not found in the Microsoft documentation I have. "
                        "This answer comes from an internet search, so please "
                        "double-check it.**\n\n"
                    )
                else:
                    banner = (
                        "ℹ️ **Not found in the Microsoft documentation I have. "
                        "This answer is from general IAM knowledge, not from a "
                        "documentation source, so please verify it with the "
                        "vendor's official documentation.**\n\n"
                    )
                answer = banner + text
                sources, images = web_sources, []

        st.markdown(answer)
        show_sources(sources)
        show_images(images)

    st.session_state.messages.append({"role": "user", "content": question})
    st.session_state.messages.append(
        {"role": "assistant", "content": answer, "sources": sources, "images": images}
    )
