"""CodeForge AI — Redesigned Interactive Streamlit Frontend.

Implements:
1. Live 5-stage pipeline stepper with pulsing running state & captions
2. Coder <-> Sandbox self-correction timeline & colorized terminal output
3. Two-column HITL review screen with file tree, Mermaid diagram, and Approve/Revise/Reject
4. Polished input screen with example cards, character counter, Refine Prompt, and Guardrail banner
5. 5-tab Result page (Code | Tests | Docs | Architecture | Logs) + 4 metric cards + ZIP download
6. Sidebar with Light/Dark toggle, search filter, and saved project cards
7. Unified Indigo-Cyan accent theme
"""

import html
import json
import os
import re
import requests
import streamlit as st
import streamlit.components.v1 as components

BACKEND_URL = os.getenv("BACKEND_URL", "http://localhost:8000")

EXAMPLE_CARDS = [
    {
        "title": "LRU Cache",
        "difficulty": "Intermediate",
        "desc": "O(1) get/put cache with capacity eviction and ValueError checks.",
        "prompt": (
            "Build an LRU cache class with get(key) and put(key, value) in O(1) time, "
            "capacity eviction, and ValueError on non-positive capacity."
        ),
    },
    {
        "title": "Token Bucket",
        "difficulty": "Medium",
        "desc": "Rate limiter with configurable capacity and time-based token refill.",
        "prompt": (
            "Implement a token bucket rate limiter class with capacity, refill_rate, "
            "and allow_request(tokens=1) returning bool."
        ),
    },
    {
        "title": "Password Validator",
        "difficulty": "Beginner",
        "desc": "Score passwords (0-100) and report missing complexity rules.",
        "prompt": (
            "Create a password strength validator returning a score (0-100) and a list "
            "of missing rules (length >= 8, upper, lower, digit, special char)."
        ),
    },
    {
        "title": "CSV Parser",
        "difficulty": "Medium",
        "desc": "Parse quoted fields, escaped quotes, and custom delimiters into dicts.",
        "prompt": (
            "Write a lightweight CSV parser supporting quoted fields, escaped quotes, "
            "custom delimiters, and returning a list of dicts."
        ),
    },
]

st.set_page_config(
    page_title="CodeForge AI",
    page_icon="🛠️",
    layout="wide",
)


# ---------------------------------------------------------------------------
# Session State & Theme Setup
# ---------------------------------------------------------------------------

DEFAULT_STATE = {
    "token": None,
    "username": None,
    "light_mode": False,
    "thread_id": None,
    "status": None,
    "guardrail_msg": None,
    "requirement_input": "",
    "plan": None,
    "result": None,
    "zip_bytes": None,
    "projects": [],
}
for key, default in DEFAULT_STATE.items():
    if key not in st.session_state:
        st.session_state[key] = default


def inject_theme_css(light_mode: bool) -> None:
    """Inject unified Indigo-Cyan theme + Light/Dark variables & animations."""
    if light_mode:
        bg_app = "#f8fafc"
        bg_sidebar = "#f1f5f9"
        bg_card = "#ffffff"
        text_main = "#0f172a"
        text_muted = "#475569"
        border_col = "rgba(15, 23, 42, 0.12)"
    else:
        bg_app = "#0b1120"
        bg_sidebar = "#0f172a"
        bg_card = "rgba(30, 41, 59, 0.65)"
        text_main = "#f8fafc"
        text_muted = "#94a3b8"
        border_col = "rgba(148, 163, 184, 0.18)"

    st.markdown(
        f"""
        <style>
        .stApp {{
            background-color: {bg_app};
            color: {text_main};
        }}
        section[data-testid="stSidebar"] {{
            background-color: {bg_sidebar};
        }}
        /* Unify primary buttons to match Indigo -> Cyan brand accent */
        .stButton > button[kind="primary"],
        .stDownloadButton > button[kind="primary"],
        .stFormSubmitButton > button[kind="primary"] {{
            background: linear-gradient(135deg, #4f46e5 0%, #0ea5e9 100%) !important;
            border: none !important;
            color: #ffffff !important;
            font-weight: 600 !important;
            border-radius: 10px !important;
            transition: transform 0.15s ease, box-shadow 0.15s ease !important;
        }}
        .stButton > button[kind="primary"]:hover,
        .stDownloadButton > button[kind="primary"]:hover {{
            transform: translateY(-1px);
            box-shadow: 0 6px 18px rgba(14, 165, 233, 0.35) !important;
        }}
        .stButton > button {{
            border-radius: 10px !important;
        }}

        /* Hero Banner */
        .hero-banner {{
            background: linear-gradient(135deg, #4f46e5 0%, #0ea5e9 55%, #06b6d4 100%);
            padding: 1.35rem 1.75rem;
            border-radius: 16px;
            color: #ffffff;
            margin-bottom: 1rem;
            box-shadow: 0 10px 26px rgba(79, 70, 229, 0.28);
        }}
        .hero-banner h1 {{
            margin: 0;
            font-size: 1.85rem;
            font-weight: 800;
        }}
        .hero-banner p {{
            margin: 0.35rem 0 0 0;
            opacity: 0.93;
            font-size: 0.96rem;
        }}

        /* Live 5-Stage Stepper */
        @keyframes pulseGlow {{
            0% {{ box-shadow: 0 0 0 0 rgba(14, 165, 233, 0.55); }}
            70% {{ box-shadow: 0 0 0 10px rgba(14, 165, 233, 0); }}
            100% {{ box-shadow: 0 0 0 0 rgba(14, 165, 233, 0); }}
        }}
        .stepper-grid {{
            display: grid;
            grid-template-columns: repeat(5, 1fr);
            gap: 10px;
            margin: 0.5rem 0 1.25rem 0;
        }}
        .step-card {{
            background: {bg_card};
            border: 1px solid {border_col};
            border-radius: 12px;
            padding: 0.7rem 0.85rem;
        }}
        .step-done {{
            border-color: #10b981;
            background: rgba(16, 185, 129, 0.12);
        }}
        .step-running {{
            border-color: #0ea5e9;
            background: rgba(14, 165, 233, 0.14);
            animation: pulseGlow 1.6s infinite;
        }}
        .step-fail {{
            border-color: #ef4444;
            background: rgba(239, 68, 68, 0.14);
        }}
        .step-title {{
            font-weight: 700;
            font-size: 0.86rem;
            margin-bottom: 3px;
        }}
        .step-caption {{
            font-size: 0.75rem;
            color: {text_muted};
            line-height: 1.25;
        }}

        /* Example & Sidebar Project Cards */
        .example-card {{
            background: {bg_card};
            border: 1px solid {border_col};
            border-radius: 12px;
            padding: 0.8rem 0.9rem;
            margin-bottom: 0.45rem;
            min-height: 98px;
        }}
        .diff-badge {{
            display: inline-block;
            font-size: 0.7rem;
            font-weight: 700;
            padding: 2px 8px;
            border-radius: 999px;
            background: rgba(14, 165, 233, 0.18);
            color: #38bdf8;
            margin-bottom: 6px;
        }}
        .proj-card {{
            background: {bg_card};
            border: 1px solid {border_col};
            border-radius: 12px;
            padding: 0.65rem 0.75rem;
            margin-bottom: 0.4rem;
        }}

        /* Terminal Sandbox Output */
        .terminal-box {{
            background: #070b14;
            border: 1px solid #1e293b;
            border-radius: 12px;
            padding: 0.9rem 1rem;
            font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
            font-size: 0.82rem;
            line-height: 1.45;
            max-height: 430px;
            overflow-y: auto;
            white-space: pre-wrap;
        }}
        .term-pass {{ color: #34d399; }}
        .term-fail {{ color: #f87171; }}
        .term-info {{ color: #cbd5e1; }}

        /* Timeline Pills */
        .timeline-row {{
            display: flex;
            align-items: center;
            gap: 8px;
            flex-wrap: wrap;
            margin: 0.4rem 0 0.8rem 0;
        }}
        .tl-chip {{
            padding: 5px 12px;
            border-radius: 999px;
            font-size: 0.8rem;
            font-weight: 600;
            border: 1px solid {border_col};
            background: {bg_card};
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )


inject_theme_css(st.session_state.light_mode)


# ---------------------------------------------------------------------------
# API & Rendering Helpers
# ---------------------------------------------------------------------------

def auth_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {st.session_state.token}"} if st.session_state.token else {}


def extract_error(resp: requests.Response) -> str:
    """Turn FastAPI JSON/422 validation errors into clean, human-readable text."""
    try:
        detail = resp.json().get("detail")
        if isinstance(detail, list):
            parts = []
            for err in detail:
                loc = err.get("loc", [])
                field = str(loc[-1]).capitalize() if loc else "Field"
                parts.append(f"{field}: {err.get('msg', 'Invalid value')}")
            return " | ".join(parts)
        if detail:
            return str(detail)
    except ValueError:
        pass
    return f"{resp.status_code} {resp.reason}: {resp.text[:300]}"


def refresh_projects() -> None:
    if not st.session_state.token:
        st.session_state.projects = []
        return
    try:
        resp = requests.get(f"{BACKEND_URL}/projects", headers=auth_headers(), timeout=15)
        if resp.status_code == 401:
            logout_local()
            return
        if resp.ok:
            st.session_state.projects = resp.json()
    except requests.RequestException:
        pass


def logout_local() -> None:
    for k, v in DEFAULT_STATE.items():
        if k != "light_mode":
            st.session_state[k] = v


def start_new_task() -> None:
    st.session_state.thread_id = None
    st.session_state.status = None
    st.session_state.guardrail_msg = None
    st.session_state.requirement_input = ""
    st.session_state.plan = None
    st.session_state.result = None
    st.session_state.zip_bytes = None


def load_project(proj: dict) -> None:
    st.session_state.thread_id = proj["thread_id"]
    st.session_state.requirement_input = proj["requirement"]
    st.session_state.status = proj["status"]
    st.session_state.guardrail_msg = None
    st.session_state.plan = proj.get("plan")

    if proj["status"] == "completed":
        st.session_state.result = proj
        try:
            z_resp = requests.get(
                f"{BACKEND_URL}/download/{proj['thread_id']}",
                headers=auth_headers(),
                timeout=20,
            )
            st.session_state.zip_bytes = z_resp.content if z_resp.ok else None
        except requests.RequestException:
            st.session_state.zip_bytes = None
    else:
        st.session_state.result = None
        st.session_state.zip_bytes = None


def render_live_stepper(placeholder, step_states: list[tuple[str, str, str]]) -> None:
    """Render the 5-stage live stepper into `placeholder`.

    `step_states` is a list of `(title, state, caption)` where `state` is
    one of `"pending" | "running" | "done" | "fail"`.
    """
    cards = []
    for title, state, caption in step_states:
        icon = {"pending": "○", "running": "◉", "done": "✓", "fail": "✕"}.get(state, "○")
        cls = f"step-card step-{state}" if state != "pending" else "step-card"
        cards.append(
            f'<div class="{cls}">'
            f'<div class="step-title">{icon} {html.escape(title)}</div>'
            f'<div class="step-caption">{html.escape(caption)}</div>'
            f"</div>"
        )
    placeholder.markdown(f'<div class="stepper-grid">{"".join(cards)}</div>', unsafe_allow_html=True)


def default_stepper_states(status: str | None) -> list[tuple[str, str, str]]:
    if status == "guardrail_failed":
        return [
            ("1. Guardrail", "fail", "Blocked unsafe or invalid input"),
            ("2. Architect", "pending", "Waiting for safe input"),
            ("3. HITL Review", "pending", "Pause for plan approval"),
            ("4. Coder ↔ Sandbox", "pending", "Up to 3 pytest attempts"),
            ("5. Documenter", "pending", "Generate README.md"),
        ]
    if status == "awaiting_approval":
        return [
            ("1. Guardrail", "done", "Safe request verified"),
            ("2. Architect", "done", "Architecture plan ready"),
            ("3. HITL Review", "running", "Awaiting your decision…"),
            ("4. Coder ↔ Sandbox", "pending", "Up to 3 pytest attempts"),
            ("5. Documenter", "pending", "Generate README.md"),
        ]
    if status == "completed":
        res = st.session_state.result or {}
        iters = res.get("iterations", 0)
        passed = res.get("tests_passed", False)
        return [
            ("1. Guardrail", "done", "Safe request verified"),
            ("2. Architect", "done", "Plan approved"),
            ("3. HITL Review", "done", "Approved by user"),
            ("4. Coder ↔ Sandbox", "done" if passed else "fail", f"Attempt {iters}/3 {'passed' if passed else 'failed'}"),
            ("5. Documenter", "done", "README.md generated"),
        ]
    if status == "rejected":
        return [
            ("1. Guardrail", "done", "Safe request verified"),
            ("2. Architect", "done", "Plan drafted"),
            ("3. HITL Review", "fail", "Plan rejected by user"),
            ("4. Coder ↔ Sandbox", "pending", "Skipped"),
            ("5. Documenter", "pending", "Skipped"),
        ]
    return [
        ("1. Guardrail", "pending", "Checks length & safety"),
        ("2. Architect", "pending", "Designs signatures & edge cases"),
        ("3. HITL Review", "pending", "Pause for your approval"),
        ("4. Coder ↔ Sandbox", "pending", "Writes code & runs pytest"),
        ("5. Documenter", "pending", "Generates README.md"),
    ]


def build_mermaid_diagram(plan: dict) -> str:
    """Create a clean Mermaid flowchart from an ArchitecturePlan."""
    sigs = plan.get("function_signatures", [])
    deps = plan.get("dependencies", [])

    lines = ["flowchart LR", '    REQ["Feature Requirement"] --> SOL["solution.py"]']
    for idx, sig in enumerate(sigs[:6]):
        short = re.sub(r"\s+", " ", sig).strip()[:42].replace('"', "'")
        lines.append(f'    SOL --> F{idx}["{short}"]')
    for idx, dep in enumerate(deps[:4]):
        clean_dep = re.sub(r"[^a-zA-Z0-9_.-]", "", dep) or f"dep_{idx}"
        lines.append(f'    D{idx}["{clean_dep}"] -.-> SOL')
    lines.append('    SOL --> TEST["test_solution.py (pytest)"]')
    return "\n".join(lines)


def render_mermaid(code: str, height: int = 270) -> None:
    """Render a Mermaid diagram using Mermaid.js in a lightweight HTML iframe."""
    safe_code = html.escape(code)
    components.html(
        f"""
        <div style="background:#0f172a;border-radius:12px;padding:12px;border:1px solid #1e293b;">
          <pre class="mermaid">{safe_code}</pre>
        </div>
        <script type="module">
          import mermaid from 'https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs';
          mermaid.initialize({{ startOnLoad: true, theme: 'dark' }});
        </script>
        """,
        height=height,
        scrolling=True,
    )


def render_terminal_output(output: str) -> None:
    """Render pytest output in a black terminal box with green/red line highlighting."""
    lines_html = []
    for line in (output or "No output.").splitlines():
        esc = html.escape(line)
        upper = line.upper()
        if any(tok in upper for tok in ("PASSED", " OK", "=== 1 PASSED", "PASSED ")):
            lines_html.append(f'<div class="term-pass">{esc}</div>')
        elif any(tok in upper for tok in ("FAILED", "ERROR", "SYNTAXERROR", "ASSERTIONERROR", "BLOCKED")) or line.startswith("E "):
            lines_html.append(f'<div class="term-fail">{esc}</div>')
        else:
            lines_html.append(f'<div class="term-info">{esc}</div>')
    st.markdown(f'<div class="terminal-box">{"".join(lines_html)}</div>', unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# Sign In / Create Account Gate
# ---------------------------------------------------------------------------

if not st.session_state.token:
    st.markdown(
        """
        <div class="hero-banner">
            <h1>🛠️ CodeForge AI</h1>
            <p>Your Autonomous Software Engineering Team — Sign in to design, test, and save your Python projects.</p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    _, center_col, _ = st.columns([1, 1.5, 1])
    with center_col:
        tab_login, tab_register = st.tabs(["🔐 Sign In", "✨ Create Account"])

        with tab_login:
            with st.form("login_form"):
                u_login = st.text_input("Username", placeholder="Enter your username")
                p_login = st.text_input("Password", type="password", placeholder="Enter your password")
                if st.form_submit_button("Sign In", type="primary", use_container_width=True):
                    try:
                        resp = requests.post(
                            f"{BACKEND_URL}/auth/login",
                            json={"username": u_login, "password": p_login},
                            timeout=15,
                        )
                        if not resp.ok:
                            st.error(extract_error(resp))
                        else:
                            data = resp.json()
                            st.session_state.token = data["token"]
                            st.session_state.username = data["username"]
                            refresh_projects()
                            st.rerun()
                    except requests.RequestException as exc:
                        st.error(f"Could not reach backend: {exc}")

        with tab_register:
            with st.form("register_form"):
                u_reg = st.text_input("Choose Username", placeholder="At least 3 characters")
                p_reg = st.text_input("Choose Password", type="password", placeholder="At least 6 characters")
                p_reg2 = st.text_input("Confirm Password", type="password", placeholder="Re-enter password")
                if st.form_submit_button("Create Account", type="primary", use_container_width=True):
                    if len(u_reg.strip()) < 3:
                        st.error("Username must be at least 3 characters.")
                    elif len(p_reg) < 6:
                        st.error("Password must be at least 6 characters.")
                    elif p_reg != p_reg2:
                        st.error("Passwords do not match.")
                    else:
                        try:
                            resp = requests.post(
                                f"{BACKEND_URL}/auth/register",
                                json={"username": u_reg, "password": p_reg},
                                timeout=15,
                            )
                            if not resp.ok:
                                st.error(extract_error(resp))
                            else:
                                data = resp.json()
                                st.session_state.token = data["token"]
                                st.session_state.username = data["username"]
                                refresh_projects()
                                st.rerun()
                        except requests.RequestException as exc:
                            st.error(f"Could not reach backend: {exc}")
    st.stop()


# ---------------------------------------------------------------------------
# Sidebar: Theme Toggle, Search & Saved Project Cards
# ---------------------------------------------------------------------------

if not st.session_state.projects:
    refresh_projects()

with st.sidebar:
    st.markdown(f"**👤 {st.session_state.username}**")
    c_new, c_out = st.columns(2)
    with c_new:
        if st.button("➕ New Task", type="primary", use_container_width=True):
            start_new_task()
            st.rerun()
    with c_out:
        if st.button("🚪 Sign Out", use_container_width=True):
            try:
                requests.post(f"{BACKEND_URL}/auth/logout", headers=auth_headers(), timeout=10)
            except requests.RequestException:
                pass
            logout_local()
            st.rerun()

    light_toggle = st.toggle("☀️ Light Mode", value=st.session_state.light_mode)
    if light_toggle != st.session_state.light_mode:
        st.session_state.light_mode = light_toggle
        st.rerun()

    st.divider()
    st.subheader(f"💾 Saved Projects ({len(st.session_state.projects)})")
    search_q = st.text_input("🔍 Search history", placeholder="Filter by keyword...", label_visibility="collapsed")

    filtered_projects = [
        p for p in st.session_state.projects
        if not search_q.strip() or search_q.strip().lower() in p["requirement"].lower()
    ]

    if not filtered_projects:
        st.caption("No matching saved projects yet.")
    else:
        for proj in filtered_projects:
            if proj["status"] == "completed":
                badge = "✅ Passed" if proj.get("tests_passed") else "⚠️ Failed"
            elif proj["status"] == "awaiting_approval":
                badge = "⏸️ Review"
            else:
                badge = "❌ Blocked"

            short_req = proj["requirement"][:46] + ("..." if len(proj["requirement"]) > 46 else "")
            is_active = proj["thread_id"] == st.session_state.thread_id

            st.markdown(
                f'<div class="proj-card">'
                f'<div style="font-weight:600;font-size:0.84rem;">{html.escape(short_req)}</div>'
                f'<div style="font-size:0.73rem;opacity:0.75;margin-top:3px;">{badge} · {proj["updated_at"]}</div>'
                f"</div>",
                unsafe_allow_html=True,
            )
            b_open, b_del = st.columns([3, 1])
            with b_open:
                if st.button("Reopen", key=f"open_{proj['thread_id']}", use_container_width=True, disabled=is_active):
                    load_project(proj)
                    st.rerun()
            with b_del:
                if st.button("🗑️", key=f"del_{proj['thread_id']}", use_container_width=True, help="Delete project"):
                    try:
                        requests.delete(
                            f"{BACKEND_URL}/projects/{proj['thread_id']}",
                            headers=auth_headers(),
                            timeout=10,
                        )
                        if is_active:
                            start_new_task()
                        refresh_projects()
                        st.rerun()
                    except requests.RequestException as exc:
                        st.error(f"Delete failed: {exc}")


# ---------------------------------------------------------------------------
# Main Header & Live Pipeline Stepper
# ---------------------------------------------------------------------------

st.markdown(
    """
    <div class="hero-banner">
        <h1>🛠️ CodeForge AI — Autonomous Software Engineering Team</h1>
        <p>Guardrail → Architect → HITL Review → Coder ↔ Sandbox Pytest (3x Self-Correction) → Documenter</p>
    </div>
    """,
    unsafe_allow_html=True,
)
stepper_placeholder = st.empty()
render_live_stepper(stepper_placeholder, default_stepper_states(st.session_state.status))


# ---------------------------------------------------------------------------
# Step 1: Polished Input Screen + Example Cards + Refine + Guardrail Banner
# ---------------------------------------------------------------------------

st.subheader("1. Describe Your Feature")
ex_cols = st.columns(len(EXAMPLE_CARDS))
for col, card in zip(ex_cols, EXAMPLE_CARDS):
    with col:
        st.markdown(
            f'<div class="example-card">'
            f'<span class="diff-badge">{card["difficulty"]}</span>'
            f'<div style="font-weight:700;font-size:0.92rem;">{card["title"]}</div>'
            f'<div style="font-size:0.78rem;opacity:0.8;margin-top:3px;">{card["desc"]}</div>'
            f"</div>",
            unsafe_allow_html=True,
        )
        if st.button(f"Use {card['title']}", key=f"ex_{card['title']}", use_container_width=True):
            st.session_state.requirement_input = card["prompt"]
            st.rerun()

if st.session_state.get("pending_requirement") is not None:
    st.session_state.requirement_input = st.session_state.pending_requirement
    st.session_state.pending_requirement = None

requirement = st.text_area(
    "Plain-English Requirement",
    key="requirement_input",
    placeholder="Describe the Python module or class you want CodeForge AI to architect, build, and test...",
    height=105,
)

char_count = len(requirement)
c_meta, c_ref, c_go = st.columns([2, 1, 1.3])
with c_meta:
    st.caption(f"Characters: **{char_count} / 4000** (minimum 10)")
with c_ref:
    if st.button("✨ Refine my prompt", use_container_width=True):
        if len(requirement.strip()) < 3:
            st.warning("Type a rough idea first so we can refine it.")
        else:
            with st.spinner("Refining prompt..."):
                try:
                    r_resp = requests.post(
                        f"{BACKEND_URL}/refine",
                        headers=auth_headers(),
                        json={"requirement": requirement},
                        timeout=30,
                    )
                    if r_resp.ok:
                        st.session_state.pending_requirement = r_resp.json()["refined_requirement"]
                        st.rerun()
                    else:
                        st.error(extract_error(r_resp))
                except requests.RequestException as exc:
                    st.error(f"Refine failed: {exc}")
with c_go:
    generate_clicked = st.button("🚀 Generate Architecture Plan", type="primary", use_container_width=True)

if generate_clicked:
    if not requirement.strip():
        st.warning("Please enter a feature requirement first.")
    else:
        st.session_state.plan = None
        st.session_state.result = None
        st.session_state.zip_bytes = None
        st.session_state.guardrail_msg = None

        render_live_stepper(
            stepper_placeholder,
            [
                ("1. Guardrail", "running", "Validating length & safety…"),
                ("2. Architect", "running", "Designing signatures & edge cases…"),
                ("3. HITL Review", "pending", "Pause for your approval"),
                ("4. Coder ↔ Sandbox", "pending", "Writes code & runs pytest"),
                ("5. Documenter", "pending", "Generates README.md"),
            ],
        )

        try:
            resp = requests.post(
                f"{BACKEND_URL}/generate",
                headers=auth_headers(),
                json={"requirement": requirement},
                timeout=60,
            )
            if not resp.ok:
                st.error(f"Backend error: {extract_error(resp)}")
                st.stop()
            data = resp.json()
        except requests.RequestException as exc:
            st.error(f"Could not reach backend: {exc}")
            st.stop()

        st.session_state.thread_id = data["thread_id"]
        st.session_state.status = data["status"]

        if data["status"] == "guardrail_failed":
            st.session_state.guardrail_msg = data.get("error_message", "Blocked by guardrail.")
            render_live_stepper(stepper_placeholder, default_stepper_states("guardrail_failed"))
        else:
            st.session_state.guardrail_msg = "Safe request — passed length & safety checks."
            st.session_state.plan = data.get("plan")
            refresh_projects()
            st.rerun()

# Show Guardrail banner immediately when available
if st.session_state.status == "guardrail_failed" and st.session_state.guardrail_msg:
    st.error(f"🚫 Blocked: {st.session_state.guardrail_msg}")
elif st.session_state.status in ("awaiting_approval", "completed") and st.session_state.guardrail_msg:
    st.success(f"✅ {st.session_state.guardrail_msg}")


# ---------------------------------------------------------------------------
# Step 2: Two-Column HITL Review Screen (File Tree + Mermaid + Actions)
# ---------------------------------------------------------------------------

if st.session_state.status == "awaiting_approval" and st.session_state.plan:
    st.divider()
    st.subheader("2. Architecture Review (Human-in-the-Loop)")
    plan = st.session_state.plan

    left_col, right_col = st.columns([1.45, 1])
    with left_col:
        st.markdown(f"**Design Summary:** {plan.get('summary', '')}")
        st.markdown("**Planned File Tree**")
        st.code(
            "bundle/\n"
            "├── solution.py        # Core implementation\n"
            "├── test_solution.py   # Pytest unit test suite\n"
            "└── README.md          # Generated documentation",
            language="text",
        )
        st.markdown("**Architecture Diagram**")
        render_mermaid(build_mermaid_diagram(plan))

        with st.expander("View Signatures & Edge Cases", expanded=False):
            for sig in plan.get("function_signatures", []):
                st.code(sig, language="python")
            for edge in plan.get("edge_cases", []):
                st.markdown(f"- {edge}")

    with right_col:
        st.info("Review the plan on the left. Approve to start coding & sandbox testing, request changes, or reject.")
        feedback = st.text_area(
            "Review Comments / Revision Notes",
            placeholder="e.g., Add a clear() method, or handle None inputs gracefully...",
            height=130,
        )

        if st.button("✅ Approve & Build Code", type="primary", use_container_width=True):
            render_live_stepper(
                stepper_placeholder,
                [
                    ("1. Guardrail", "done", "Safe request verified"),
                    ("2. Architect", "done", "Plan approved"),
                    ("3. HITL Review", "done", "Approved by user"),
                    ("4. Coder ↔ Sandbox", "running", "Starting Coder agent…"),
                    ("5. Documenter", "pending", "Waiting for tests"),
                ],
            )
            data = None
            try:
                with requests.post(
                    f"{BACKEND_URL}/approve/stream",
                    headers=auth_headers(),
                    json={
                        "thread_id": st.session_state.thread_id,
                        "approved": True,
                        "feedback": feedback or None,
                    },
                    stream=True,
                    timeout=180,
                ) as resp:
                    if not resp.ok:
                        st.error(f"Execution error: {extract_error(resp)}")
                        st.stop()

                    cur_iter = 1
                    for raw_line in resp.iter_lines(decode_unicode=True):
                        if not raw_line or not raw_line.startswith("data: "):
                            continue
                        msg = json.loads(raw_line[6:])
                        evt = msg.get("event")

                        if evt == "node":
                            node = msg.get("node")
                            timings = msg.get("stage_timings") or {}
                            if msg.get("iterations"):
                                cur_iter = msg["iterations"]
                            if node == "test_writer":
                                tw_s = timings.get("test_writer")
                                tw_txt = f"Test suite ready ({tw_s}s)" if tw_s else "Independent Test Writer finished"
                                render_live_stepper(
                                    stepper_placeholder,
                                    [
                                        ("1. Guardrail", "done", "Safe request verified"),
                                        ("2. Architect", "done", "Plan approved"),
                                        ("3. HITL Review", "done", "Approved by user"),
                                        ("4. Coder ↔ Sandbox", "running", f"{tw_txt} — coding…"),
                                        ("5. Documenter", "pending", "Waiting for tests"),
                                    ],
                                )
                            elif node == "coder":
                                c_s = timings.get(f"coder_attempt_{cur_iter}")
                                c_txt = f"coded in {c_s}s, " if c_s else ""
                                render_live_stepper(
                                    stepper_placeholder,
                                    [
                                        ("1. Guardrail", "done", "Safe request verified"),
                                        ("2. Architect", "done", "Plan approved"),
                                        ("3. HITL Review", "done", "Approved by user"),
                                        ("4. Coder ↔ Sandbox", "running", f"Attempt {cur_iter}/3: {c_txt}running pytest…"),
                                        ("5. Documenter", "pending", "Waiting for tests"),
                                    ],
                                )
                            elif node == "tester":
                                passed_now = bool(msg.get("tests_passed"))
                                t_s = timings.get(f"tester_attempt_{cur_iter}")
                                t_txt = f" ({t_s}s)" if t_s else ""
                                render_live_stepper(
                                    stepper_placeholder,
                                    [
                                        ("1. Guardrail", "done", "Safe request verified"),
                                        ("2. Architect", "done", "Plan approved"),
                                        ("3. HITL Review", "done", "Approved by user"),
                                        (
                                            "4. Coder ↔ Sandbox",
                                            "done" if passed_now else "running",
                                            f"Attempt {cur_iter}/3 {'passed' if passed_now else 'failed — retrying'}{t_txt}",
                                        ),
                                        ("5. Documenter", "running" if passed_now or cur_iter >= 3 else "pending", "Generating README.md…" if passed_now or cur_iter >= 3 else "Waiting for retry"),
                                    ],
                                )
                            elif node == "documenter":
                                d_s = timings.get("documenter")
                                d_txt = f"README.md generated ({d_s}s)" if d_s else "README.md generated"
                                render_live_stepper(
                                    stepper_placeholder,
                                    [
                                        ("1. Guardrail", "done", "Safe request verified"),
                                        ("2. Architect", "done", "Plan approved"),
                                        ("3. HITL Review", "done", "Approved by user"),
                                        ("4. Coder ↔ Sandbox", "done", f"Finished in {cur_iter}/3 attempt(s)"),
                                        ("5. Documenter", "done", d_txt),
                                    ],
                                )
                        elif evt == "complete":
                            data = msg["payload"]
                        elif evt == "error":
                            st.error(f"Execution error: {msg.get('detail')}")
                            st.stop()

                if not data:
                    st.error("Stream ended without a completion payload.")
                    st.stop()

                zip_resp = requests.get(
                    f"{BACKEND_URL}/download/{st.session_state.thread_id}",
                    headers=auth_headers(),
                    timeout=30,
                )
                zip_bytes = zip_resp.content if zip_resp.ok else None
            except requests.RequestException as exc:
                st.error(f"Backend request failed: {exc}")
                st.stop()

            st.session_state.status = data["status"]
            st.session_state.result = data
            st.session_state.zip_bytes = zip_bytes
            refresh_projects()
            st.rerun()

        if st.button("🔄 Request Changes", use_container_width=True):
            render_live_stepper(
                stepper_placeholder,
                [
                    ("1. Guardrail", "done", "Safe request verified"),
                    ("2. Architect", "running", "Revising plan with your feedback…"),
                    ("3. HITL Review", "pending", "Awaiting updated plan"),
                    ("4. Coder ↔ Sandbox", "pending", "Waiting"),
                    ("5. Documenter", "pending", "Waiting"),
                ],
            )
            try:
                resp = requests.post(
                    f"{BACKEND_URL}/approve",
                    headers=auth_headers(),
                    json={
                        "thread_id": st.session_state.thread_id,
                        "approved": False,
                        "feedback": feedback or "Please refine the plan.",
                    },
                    timeout=60,
                )
                if not resp.ok:
                    st.error(f"Revision error: {extract_error(resp)}")
                    st.stop()
                data = resp.json()
            except requests.RequestException as exc:
                st.error(f"Backend request failed: {exc}")
                st.stop()

            st.session_state.plan = data.get("plan")
            refresh_projects()
            st.rerun()

        if st.button("🛑 Reject Plan", use_container_width=True):
            st.session_state.status = "rejected"
            st.session_state.plan = None
            st.rerun()

if st.session_state.status == "rejected":
    st.warning("Plan rejected. Edit your requirement above or start a new task.")


# ---------------------------------------------------------------------------
# Step 3: Result Page (Metrics + Coder↔Sandbox Loop + 5 Tabs + ZIP)
# ---------------------------------------------------------------------------

if st.session_state.status == "completed" and st.session_state.result:
    st.divider()
    st.subheader("3. Results & Self-Correction Loop")

    res = st.session_state.result
    plan = res.get("plan") or st.session_state.plan or {}
    sol_code = res.get("solution_code") or ""
    test_code = res.get("test_code") or ""
    iterations = res.get("iterations", 0)
    passed = res.get("tests_passed", False)
    elapsed = res.get("elapsed_seconds")
    total_tokens = res.get("total_tokens", 0)
    sandbox_mode = res.get("sandbox_mode") or "Subprocess"
    attempt_history = res.get("attempt_history") or []
    loc = len(sol_code.splitlines()) + len(test_code.splitlines())

    # 5 Metric Cards
    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Tests Passed", "PASSED ✅" if passed else "FAILED ❌")
    m2.metric("Attempts Used", f"Attempt {iterations} of 3")
    m3.metric("Executed In", sandbox_mode)
    m4.metric("Tokens Used", f"{total_tokens:,}" if total_tokens else "—")
    m5.metric("Time Taken", f"{elapsed:.1f}s" if isinstance(elapsed, (int, float)) else "Saved")

    # Self-correction timeline
    tl_items = []
    for idx in range(1, max(iterations, 1) + 1):
        if idx < iterations:
            tl_items.append(f'<span class="tl-chip">❌ Attempt {idx} failed</span>')
            tl_items.append('<span class="tl-chip">🔧 Fix applied</span>')
        else:
            badge = "✅ Tests passed" if passed else "❌ Max retries reached"
            tl_items.append(f'<span class="tl-chip">{badge} (Attempt {idx})</span>')
    st.markdown(f'<div class="timeline-row">{"".join(tl_items)}</div>', unsafe_allow_html=True)

    dl_col, gh_col = st.columns([1.3, 1])
    with dl_col:
        if st.session_state.zip_bytes:
            st.download_button(
                label="📦 Download Complete Project ZIP",
                data=st.session_state.zip_bytes,
                file_name=f"codeforge_{st.session_state.thread_id[:8]}.zip",
                mime="application/zip",
                type="primary",
                use_container_width=True,
            )
    with gh_col:
        with st.expander("🚀 Push directly to GitHub"):
            st.caption(
                "Your token is used only for this request (minimum `public_repo` or `repo` scope) "
                "and is **never stored or logged**. Only `solution.py`, `test_solution.py`, and `README.md` are pushed."
            )
            gh_repo = st.text_input("New Repo Name", value=f"codeforge-{st.session_state.thread_id[:6]}")
            gh_token = st.text_input("GitHub Token (repo scope)", type="password")
            gh_priv = st.checkbox("Private repository", value=False)
            if st.button("Push to GitHub", use_container_width=True):
                if not gh_token.strip() or not gh_repo.strip():
                    st.warning("Provide both a repo name and a GitHub token.")
                else:
                    try:
                        p_resp = requests.post(
                            f"{BACKEND_URL}/push-github",
                            headers=auth_headers(),
                            json={
                                "thread_id": st.session_state.thread_id,
                                "github_token": gh_token,
                                "repo_name": gh_repo,
                                "private": gh_priv,
                            },
                            timeout=30,
                        )
                        if p_resp.ok:
                            st.success(f"Pushed! Repo: {p_resp.json()['repo_url']}")
                        else:
                            st.error(extract_error(p_resp))
                    except requests.RequestException as exc:
                        st.error(f"GitHub push failed: {exc}")

    tab_code, tab_tests, tab_docs, tab_arch, tab_diffs, tab_logs = st.tabs(
        ["📄 Code", "🧪 Tests", "📘 Docs", "📐 Architecture", "🔍 Retry Diffs", "🖥️ Logs"]
    )

    with tab_code:
        c_left, c_right = st.columns([1.15, 1])
        with c_left:
            st.markdown("**`solution.py`**")
            st.code(sol_code, language="python")
        with c_right:
            st.markdown("**Sandbox Terminal Output**")
            render_terminal_output(res.get("test_output", ""))

    with tab_tests:
        st.markdown("**`test_solution.py`**")
        st.code(test_code, language="python")

    with tab_docs:
        st.markdown(res.get("readme_md", ""))

    with tab_arch:
        if plan:
            st.markdown(f"**Summary:** {plan.get('summary', '')}")
            render_mermaid(build_mermaid_diagram(plan))
            st.markdown("**Function Signatures**")
            for sig in plan.get("function_signatures", []):
                st.code(sig, language="python")
            st.markdown("**Edge Cases**")
            for edge in plan.get("edge_cases", []):
                st.markdown(f"- {edge}")
        else:
            st.caption("No architecture plan recorded.")

    with tab_diffs:
        diffs = [h for h in attempt_history if h.get("diff")]
        if not diffs:
            st.info("No retry diffs recorded (passed on first attempt or loaded from history).")
        else:
            for item in diffs:
                st.markdown(f"**Attempt {item['attempt']} — Changes Applied**")
                st.code(item["diff"], language="diff")

    with tab_logs:
        st.markdown(f"**Attempt {iterations} of 3 — Sandbox Pytest Output**")
        stage_timings = res.get("stage_timings") or {}
        if stage_timings:
            st.markdown("**Stage Timings (seconds)**")
            t_cols = st.columns(min(len(stage_timings), 5))
            for idx, (stage_name, sec) in enumerate(stage_timings.items()):
                t_cols[idx % len(t_cols)].metric(stage_name, f"{sec}s")
        render_terminal_output(res.get("test_output", ""))
