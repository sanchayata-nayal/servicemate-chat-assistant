"""Small controls shared by the facilities desk cards."""

from html import escape
from time import sleep

import streamlit as st


def card_button(label, *, loading, **options):
    slot = st.empty()
    if not slot.button(label, **options):
        return False
    slot.html(f'<div class="desk-card-loading" role="status">{escape(loading)}</div>')
    sleep(0.25)
    return True
