from collections.abc import Iterator

from django.test import Client
from django.test.html import Element

class Markup:
    """Inspect the rendered HTML shared by the web tests."""

    @classmethod
    def iter_elements(cls, root: Element, tag: str) -> Iterator[Element]:

        if root.name == tag:
            yield root

        for child in root.children:

            if isinstance(child, Element):
                yield from cls.iter_elements(child, tag)

    @classmethod
    def get_by_id(cls, root: Element, tag: str, element_id: str) -> Element:
        return next(node for node in cls.iter_elements(root, tag) if dict(node.attributes).get("id") == element_id)

    @classmethod
    def get_text(cls, root: Element) -> str:
        return "".join(child if isinstance(child, str) else cls.get_text(child) for child in root.children)

    @classmethod
    def get_operation_date_link(cls, row: Element) -> Element:
        date_cell = next(cls.iter_elements(row, "td"))
        return next(cls.iter_elements(date_cell, "a"))

    @classmethod
    def get_operation_description(cls, row: Element) -> str:
        """Read the description control rather than decorative text in its row."""
        button = next(node for node in cls.iter_elements(row, "button") if "data-inline-description" in dict(node.attributes))
        return cls.get_text(button)

def get_csrf_fields(client: Client) -> dict[str, str]:
    """Provide the CSRF form field from the test client's cookie."""
    return {"csrfmiddlewaretoken": client.cookies["csrftoken"].value}
