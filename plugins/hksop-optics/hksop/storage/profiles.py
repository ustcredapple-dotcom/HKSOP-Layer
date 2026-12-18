"""One private profile per host-configured account. JSON is canonical, Markdown is a view."""

from hksop.language.core import dumps, loads
from hksop.preferences import interview, policy
from hksop.storage import local


def load():
    path = local.home() / "preferences.json"
    if not path.exists():
        return interview.empty()
    state = loads(path.read_text(encoding="utf-8"))
    interview.validate(state)
    return state


def save(**answers):
    with local.exclusive() as root:
        previous = load()
        current = interview.submit(previous, **answers)
        view = root / "PREFERENCES.md"
        text = policy.render(current["profile"])
        if current != previous:
            local.replace(root / "preferences.json", dumps(current) + "\n")
        # Replaying an acknowledged form can repair a missing or stale materialized view.
        if not view.exists() or view.read_text(encoding="utf-8") != text:
            local.replace(view, text)
        return interview.plan(current, answers["conversation_id"])
