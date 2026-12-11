from django.contrib import messages
from django.contrib.messages.storage.base import Message
from django.template.loader import render_to_string
from django.test.html import parse_html

from .support import Markup

def test_base_renders_status_toasts_with_message_level_colors() -> None:
    notices = (
        (messages.SUCCESS, "Saved.", "bg-success"),
        (messages.ERROR, "Could not save.", "bg-error"),
        (messages.WARNING, "Please check the entry.", "bg-warning"),
        (messages.INFO, "Nothing to update.", "bg-info"),
    )
    markup = render_to_string("deneg/base.html", {"messages": [Message(level, text) for level, text, _ in notices]})

    region = Markup.get_by_id(parse_html(markup), "div", "status-toasts")
    assert dict(region.attributes)["aria-live"] == "polite"

    for toast, (_, text, color) in zip(Markup.iter_elements(region, "p"), notices, strict=True):
        assert Markup.get_text(toast).strip() == text
        assert color in dict(toast.attributes)["class"].split()
