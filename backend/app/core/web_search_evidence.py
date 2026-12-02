"""Shared grounding policy for answers based on live web-search results."""
from datetime import date


def build_web_search_evidence_header() -> str:
    """Return a date-aware rule that prevents stale-memory answers after search."""
    current_date = date.today().isoformat()
    return (
        f"WEB SEARCH EVIDENCE POLICY — current date {current_date}. "
        "For time-sensitive questions, retrieved search evidence outranks pretraining and remembered dates. "
        "Read result titles, snippets, URLs, and publication/release dates before forming the answer. "
        "An official stable release page proves that version is released; an explicit superseded notice identifies an older release, not the newest one. "
        "If a question asks for an exact release date and current snippets omit it, do not guess or stop after a generic search: run a targeted follow-up web_search using the exact version, the phrase 'release date', and the official domain. "
        "If an official result URL is available and a web/page-reading tool is available, read the official page before concluding a date cannot be verified. "
        "Use only dates supported by returned evidence and include the exact official source URL next to each dated claim. "
        "If targeted follow-up results remain insufficient or contradictory, explicitly say which detail could not be verified and why."
    )
