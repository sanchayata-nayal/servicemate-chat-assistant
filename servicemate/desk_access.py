"""Sign-in for the facilities workspace and its fictional demo profiles."""

from collections.abc import Mapping
from time import time

import streamlit as st
from streamlit.errors import StreamlitSecretNotFoundError
from servicemate.desk_widgets import card_button


def employee_for_identity(claims, accounts, employees, now):
    """Resolve a trusted OIDC issuer and subject to an active employee."""
    issuer, subject, expiry = (claims.get(field) for field in ("iss", "sub", "exp"))
    if not all(isinstance(value, str) and value for value in (issuer, subject)):
        return None
    if not isinstance(accounts, Mapping) or not isinstance(expiry, (int, float)) or not expiry > now:
        return None
    employee = accounts.get(f"{issuer}|{subject}")
    if isinstance(employee, str) and employees.get(employee, {}).get("status") == "ACTIVE":
        return employee
    return None


def sign_out(sso):
    """Clear the previous user's workspace before showing the sign-in screen."""
    for key in list(st.session_state):
        del st.session_state[key]
    if sso:
        st.logout()


def _demo_accounts(employees):
    @st.dialog("Choose an account", width="small")
    def choose():
        with st.container(key="demo_account_picker", gap="small"):
            st.caption("Demo sign-in · Fictional Tower B accounts")
            query = st.text_input("Find your account", key="profile_search", icon=":material/search:",
                                  placeholder="Search by name or team", label_visibility="collapsed").strip().casefold()
            matches = [
                (key, row) for key, row in employees.items()
                if row["status"] == "ACTIVE"
                and query in f"{row['full_name']} {row['department']} {key}".casefold()
            ]
            with st.container(key="demo_account_results", height=340, border=False):
                if not matches:
                    st.caption("No accounts match your search.")
                for key, row in matches[:5]:
                    label = f"**{row['full_name']}**  \n{row['department']}"
                    if card_button(label, loading="Opening your workspace…", key=f"sign_in_{key}",
                                   width="stretch", icon=":material/person:"):
                        st.session_state["demo_employee"] = key
                        st.rerun()
                if len(matches) > 5 and query:
                    st.caption("Narrow your search to see more specific matches.")

    choose()


@st.fragment
def _demo_sign_in(employees):
    if st.button("Continue with SSO", key="demo_sso", icon=":material/login:", type="primary", width="stretch"):
        _demo_accounts(employees)


def _login_screen(employees, sso, denied=False):
    with st.container(key="desk_signin"):
        st.html('<div class="signin-wordmark">ServiceMate <span>·</span> NandiTech Tower B</div>')
        with st.container(key="sign_in_panel"):
            st.markdown("# Your facilities desk")
            st.write("Book rooms, manage your reservations, and get help with your workspace.")
            if sso:
                if denied:
                    st.error("This sign-in has expired or isn’t linked to an active workspace.")
                    st.button("Sign out", key="denied_sign_out", on_click=sign_out, args=(True,))
                else:
                    st.button("Continue with company SSO", icon=":material/lock:", type="primary",
                              width="stretch", on_click=st.login)
            else:
                _demo_sign_in(employees)


def require_employee(employees):
    """Return the signed-in employee or render the sign-in screen and stop."""
    try:
        auth = st.secrets.get("auth")
    except StreamlitSecretNotFoundError:
        auth = None

    if auth is not None:
        if not isinstance(auth, Mapping) or not all(
            auth.get(key) for key in ("client_id", "client_secret", "cookie_secret", "redirect_uri", "server_metadata_url")
        ):
            st.error("Company sign-in is configured but incomplete. Check the workspace settings.")
            st.stop()
        logged_in = st.user.get("is_logged_in") is True
        if logged_in:
            identity = employee_for_identity(
                st.user, st.secrets.get("employee_identities", {}), employees, time(),
            )
            if identity:
                return identity, True
        _login_screen(employees, sso=True, denied=logged_in)
        st.stop()

    employee = st.session_state.get("demo_employee")
    if employees.get(employee, {}).get("status") == "ACTIVE":
        return employee, False
    _login_screen(employees, sso=False)
    st.stop()
