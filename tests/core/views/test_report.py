from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING
from urllib.parse import urlencode

import pytest
from django.test.html import Element, parse_html
from django.urls import reverse

from deneg.core.models import Currency
from deneg.core.services.ledger import ChartOfAccounts, Journal

from .support import Markup

if TYPE_CHECKING:
    from collections.abc import Callable

    from django.test import Client
    from time_machine import TimeMachineFixture

    from deneg.core.models import Account, Book, Category, Operation, User

def _report_panel(root: Element) -> Element:
    return next(node for node in Markup.iter_elements(root, "div") if dict(node.attributes).get("id") == "report-panel")

def _report_inputs(panel: Element) -> dict[str, dict[str, str | None]]:
    return {dict(node.attributes)["name"]: dict(node.attributes) for node in Markup.iter_elements(panel, "input")}

def _report_amounts(row: Element) -> tuple[str, ...]:
    return tuple(
        text for cell in row.children if isinstance(cell, Element) and cell.name == "span"
        for text in cell.children if isinstance(text, str)
    )

def _report_charts(panel: Element) -> list[list[dict[str, str | int | list[int | None] | None]]]:
    return [
        json.loads(Markup.get_text(script))
        for script in Markup.iter_elements(panel, "script")
        if dict(script.attributes).get("type") == "application/json"
    ]

@pytest.fixture
def url_report() -> str:
    return reverse("deneg:report")

@pytest.fixture
def turnover_recorder(book: Book, user: User, bank: Account) -> Callable[[Category, date, int], Operation]:

    def record(category: Category, posted_on: date, amount_minor: int) -> Operation:
        return Journal.create_operation(
            book=book, actor=user, account=bank, category=category, kind=category.kind,
            posted_on=posted_on, amount_minor=amount_minor, description="Report example",
        )

    return record

@pytest.mark.parametrize(("language", "label"), (("en", "Summary"), ("ru", "Сводка")))
def test_summary_section_uses_the_same_name_in_navigation_and_title(
    ledger_client: Client, url_report: str, language: str, label: str,
) -> None:
    response = ledger_client.get(url_report, headers={"Accept-Language": language})

    assert response.status_code == 200
    page = parse_html(response.content.decode())
    title, = Markup.iter_elements(page, "title")
    heading, = Markup.iter_elements(page, "h1")
    link, = (node for node in Markup.iter_elements(page, "a") if dict(node.attributes).get("href") == url_report)
    assert Markup.get_text(title).strip() == f"{label} · deneg"
    assert Markup.get_text(heading).strip() == Markup.get_text(link).strip() == label

def test_report_defaults_to_thirty_days_inclusive(
    ledger_client: Client, url_report: str, turnover_recorder: Callable[[Category, date, int], Operation],
    expense_category: Category, time_machine: TimeMachineFixture,
) -> None:
    time_machine.move_to(datetime(2025, 5, 30, 18, tzinfo=UTC), tick=False)
    turnover_recorder(expense_category, date(2025, 5, 1), 890)
    turnover_recorder(expense_category, date(2025, 5, 2), 130)
    turnover_recorder(expense_category, date(2025, 5, 31), 250)
    turnover_recorder(expense_category, date(2025, 6, 1), 910)

    response = ledger_client.get(url_report)

    assert response.status_code == 200
    panel = _report_panel(parse_html(response.content.decode()))
    filters = _report_inputs(panel)
    assert (filters["start"]["value"], filters["end"]["value"]) == ("2025-05-02", "2025-05-31")
    assert [dict(label.attributes)["for"] for label in Markup.iter_elements(panel, "label")] == [
        "report_start", "report_end", "report_category", "report_amount_from", "report_amount_to", "report_comparison",
    ]
    assert "3.80" in panel
    assert "Comparison period" not in panel
    assert "Same period last month" in panel
    assert "Same period last year" in panel
    assert "checked" in dict(Markup.get_by_id(panel, "input", "report-chart-months").attributes)
    chart, = _report_charts(panel)
    assert chart == [{"year": 2025, "amounts": [None] * 4 + [1270, 910] + [None] * 6}]

def test_report_shows_currency_only_in_each_block_heading(
    ledger_client: Client, url_report: str, book: Book, user: User, bank: Account, expense_category: Category,
) -> None:
    euros = Currency.objects.create(code="EUR", minor_digits=2)
    euro_account = ChartOfAccounts.save_account(book=book, name="Euro account", currency=euros, users=[user])
    day = date(2025, 6, 2)

    for account in (bank, euro_account):
        Journal.create_operation(
            book=book, actor=user, account=account, category=expense_category, kind=expense_category.kind,
            posted_on=day, amount_minor=12050, description="Report example",
        )

    response = ledger_client.get(url_report, {"start": day.isoformat(), "end": day.isoformat()})

    assert response.status_code == 200
    panel = _report_panel(parse_html(response.content.decode()))
    assert [Markup.get_text(heading) for heading in Markup.iter_elements(panel, "h2")] == ["EUR", "RUB"]
    assert panel.count("EUR") == panel.count("RUB") == 1

def test_summary_marks_only_categories_linked_to_the_current_user(
    ledger_client: Client, url_report: str, book: Book, expense_category: Category, user: User,
    user_create: Callable[..., User], turnover_recorder: Callable[[Category, date, int], Operation],
) -> None:
    own = ChartOfAccounts.save_category(book=book, name="Travel", kind=expense_category.kind, user=user)
    other = ChartOfAccounts.save_category(
        book=book, name="Tickets", kind=expense_category.kind, parent=own, user=user_create(),
    )
    day = date(2025, 6, 2)

    for category in (own, other, expense_category):
        turnover_recorder(category, day, 400)

    filters = {"start": day.isoformat(), "end": day.isoformat(), "chart": "categories"}
    response = ledger_client.get(url_report, filters, headers={"HX-Request": "true"})

    assert response.status_code == 200
    panel = _report_panel(parse_html(response.content.decode()))
    assert "Travel ★" in panel and "Tickets" in panel and "Food" in panel
    assert "Tickets ★" not in panel and "Food ★" not in panel
    chart, = _report_charts(panel)
    assert {point["id"]: point["name"] for point in chart} == {
        f"{own.pk}": "Travel ★", f"{other.pk}": "Tickets", f"{expense_category.pk}": "Food",
    }

@pytest.mark.parametrize(("comparison", "previous"), [
    pytest.param("year", date(2024, 6, 2), id="year"),
    pytest.param("month", date(2025, 5, 2), id="month"),
])
def test_report_compares_the_chosen_period_with_a_collapsible_tree(
    ledger_client: Client, url_report: str, book: Book, expense_category: Category, income_category: Category,
    turnover_recorder: Callable[[Category, date, int], Operation], comparison: str, previous: date,
) -> None:
    market = ChartOfAccounts.save_category(
        book=book, name="Market <local> & café", kind=expense_category.kind, parent=expense_category,
    )
    transport = ChartOfAccounts.save_category(book=book, name="Transport", kind=expense_category.kind)
    turnover_recorder(expense_category, date(2025, 6, 2), 400)
    turnover_recorder(market, date(2025, 6, 3), 2200)
    turnover_recorder(market, previous + timedelta(days=1), 900)
    turnover_recorder(transport, previous, 1300)
    turnover_recorder(transport, previous + timedelta(days=2), 9900)
    turnover_recorder(income_category, date(2025, 6, 3), 5000)
    filters = {"start": "2025-06-02", "end": "2025-06-03", "comparison": comparison, "chart": "categories"}

    complete = ledger_client.get(url_report, filters)
    fragment = ledger_client.get(url_report, filters, headers={"HX-Request": "true"})

    assert complete.status_code == fragment.status_code == 200
    assert b"<footer" in complete.content and b"<footer" not in fragment.content
    assert b"frappe-charts.min.css?v=" in complete.content and b"frappe-charts.min.css" not in fragment.content
    assert b"report_charts.js?v=" in complete.content
    assert fragment.headers["HX-Replace-Url"] == f"{url_report}?{urlencode(filters)}"
    panel = _report_panel(parse_html(complete.content.decode()))
    assert parse_html(fragment.content.decode()) == panel
    tree = next(Markup.iter_elements(panel, "section"))
    assert tree.count("RUB") == 1
    group_list = next(Markup.iter_elements(tree, "ul"))
    income_group, expense_group, _ = [node for node in group_list.children if isinstance(node, Element)]

    for group, label in ((income_group, "Income"), (expense_group, "Expenses")):
        chart, table = [node for node in group.children if isinstance(node, Element)]
        assert chart.name == "article" and "data-report-chart" in dict(chart.attributes)
        assert Markup.get_text(next(Markup.iter_elements(chart, "h3"))) == label
        legend = [
            Markup.get_text(item).strip() for item in Markup.iter_elements(chart, "span")
            if "inline-flex" in dict(item.attributes).get("class", "").split()
        ]
        assert legend == ["Comparison period", "Selected period"]
        assert table.name == "details" and label in next(Markup.iter_elements(table, "summary"))

    buttons = [node for node in Markup.iter_elements(tree, "button") if "data-report-open" in dict(node.attributes)]
    assert all(not Markup.get_text(button).strip() and list(Markup.iter_elements(button, "svg")) for button in buttons)
    assert {
        (attrs["title"], attrs["aria-label"], attrs["data-report-open"])
        for attrs in (dict(button.attributes) for button in buttons)
    } == {("Collapse all", "Collapse all", "false"), ("Expand all", "Expand all", "true")}
    assert [dict(node.attributes)["datetime"] for node in Markup.iter_elements(panel, "time")] == [
        previous.isoformat(), (previous + timedelta(days=1)).isoformat(), "2025-06-02", "2025-06-03",
    ]
    income_points, expense_points = _report_charts(panel)
    assert [(point["id"], point["amount"], point["previous"]) for point in income_points] == [
        (str(income_category.pk), 5000, 0),
    ]
    assert [(point["id"], point["parent"], point["amount"], point["previous"]) for point in expense_points] == [
        (str(expense_category.pk), None, 2600, 900),
        (str(market.pk), str(expense_category.pk), 2200, 900),
        (str(transport.pk), None, 0, 1300),
    ]
    parent, child, _ = expense_points
    assert (parent["own"], parent["previous_own"], child["name"]) == (400, 0, market.name)
    branches = list(Markup.iter_elements(panel, "details"))
    assert len(branches) == 3 and all("open" in dict(node.attributes) for node in branches)
    food_branch, = [
        node for node in branches if expense_category.name in next(Markup.iter_elements(node, "summary"))
    ]
    food_summary = next(Markup.iter_elements(food_branch, "summary"))
    assert expense_category.name in food_summary and _report_amounts(food_summary) == ("9", "26")
    assert "+17 (+188.9%)" in food_summary
    assert market.name in food_branch and transport.name not in food_branch
    own_label = "<in category>"
    own_row, = [row for row in Markup.iter_elements(food_branch, "li") if own_label in row]
    assert _report_amounts(own_row) == ("0", "4")
    assert Markup.get_text(next(Markup.iter_elements(own_row, "small"))).strip() == "+4"
    assert next(Markup.iter_elements(food_branch, "li")) is own_row
    transport_row, = [
        row for row in Markup.iter_elements(tree, "li")
        if dict(row.attributes).get("data-report-category") == f"{transport.pk}"
    ]
    transport_delta, = Markup.iter_elements(transport_row, "small")
    assert Markup.get_text(transport_delta).strip() == "-13 (-100%)"
    profit, = [row for row in Markup.iter_elements(tree, "li") if "Profit" in row]
    assert _report_amounts(profit) == ("-22", "24")

def test_summary_filters_both_periods_without_losing_category_ancestry(
    ledger_client: Client, url_report: str, book: Book, expense_category: Category, income_category: Category,
    turnover_recorder: Callable[[Category, date, int], Operation],
) -> None:
    branch = ChartOfAccounts.save_category(book=book, name="Ремонт", kind=expense_category.kind, parent=expense_category)
    child = ChartOfAccounts.save_category(book=book, name="Запчасти", kind=expense_category.kind, parent=branch)
    nested_match = ChartOfAccounts.save_category(book=book, name="Ремонт двигателя", kind=expense_category.kind, parent=child)
    other_parent = ChartOfAccounts.save_category(book=book, name="Дом", kind=expense_category.kind)
    other_match = ChartOfAccounts.save_category(book=book, name="Ремонт", kind=expense_category.kind, parent=other_parent)
    sibling = ChartOfAccounts.save_category(book=book, name="Мебель", kind=expense_category.kind, parent=other_parent)
    current = date(2025, 6, 2)
    previous = date(2025, 5, 2)
    turnover_recorder(expense_category, current, 25_000)
    turnover_recorder(income_category, previous, 65_000)
    turnover_recorder(branch, current, 400)
    turnover_recorder(child, current, 1_000)
    turnover_recorder(child, previous, 900)
    turnover_recorder(nested_match, previous, 100)
    turnover_recorder(other_match, previous, 200)
    turnover_recorder(sibling, previous, 800)

    search = "еМоН "
    response = ledger_client.get(url_report, {
        "start": current.isoformat(), "end": current.isoformat(), "comparison": "month", "category": search,
    }, headers={"HX-Request": "true", "Accept-Language": "ru"})

    assert response.status_code == 200
    panel = _report_panel(parse_html(response.content.decode()))
    field = _report_inputs(panel)["category"]
    assert (field["type"], field["value"]) == ("search", search)
    tree = next(Markup.iter_elements(panel, "section"))
    assert "<в категории>" in tree
    category_rows = [
        (int(attrs["data-report-category"]), row) for row in Markup.iter_elements(tree, "li")
        if "data-report-category" in (attrs := dict(row.attributes))
    ]
    assert [category_id for category_id, _ in category_rows] == [
        category.pk for category in (expense_category, branch, child, nested_match, other_parent, other_match)
    ]
    rows_by_category = dict(category_rows)
    assert rows_by_category[branch.pk] in Markup.iter_elements(rows_by_category[expense_category.pk], "li")
    assert rows_by_category[other_match.pk] in Markup.iter_elements(rows_by_category[other_parent.pk], "li")
    profit, = [row for row in Markup.iter_elements(tree, "li") if "Прибыль" in row]
    assert _report_amounts(profit) == ("-12", "-14")
    assert "-2 (-16,7%)" in profit

@pytest.mark.parametrize(("chart", "message"), [
    pytest.param("months", "No monthly data for these years.", id="months"),
    pytest.param("categories", "No income or expenses to show.", id="categories"),
])
def test_summary_shows_no_results_for_an_unmatched_name(
    ledger_client: Client, url_report: str, expense_category: Category,
    turnover_recorder: Callable[[Category, date, int], Operation], chart: str, message: str,
) -> None:
    posted_on = date(2025, 6, 2)
    turnover_recorder(expense_category, posted_on, 400)

    filters = {"start": posted_on.isoformat(), "end": posted_on.isoformat(), "category": "zzzz", "chart": chart}
    response = ledger_client.get(url_report, filters)

    assert response.status_code == 200
    panel = _report_panel(parse_html(response.content.decode()))
    assert message in panel
    assert "Profit" not in panel

def test_report_uses_the_saved_chart_unless_the_url_selects_another(ledger_client: Client, url_report: str) -> None:
    ledger_client.cookies["deneg_report_chart"] = "categories"

    saved = ledger_client.get(url_report)
    explicit = ledger_client.get(url_report, {"chart": "months"})

    assert saved.status_code == explicit.status_code == 200
    saved_panel = _report_panel(parse_html(saved.content.decode()))
    explicit_panel = _report_panel(parse_html(explicit.content.decode()))
    assert "checked" in dict(Markup.get_by_id(saved_panel, "input", "report-chart-categories").attributes)
    assert "checked" in dict(Markup.get_by_id(explicit_panel, "input", "report-chart-months").attributes)
    assert "deneg_report_chart" not in explicit.cookies

def test_monthly_tab_replaces_charts_without_changing_the_category_tables(
    ledger_client: Client, url_report: str, expense_category: Category, income_category: Category,
    turnover_recorder: Callable[[Category, date, int], Operation],
) -> None:
    selected_day = date(2024, 6, 2)
    turnover_recorder(expense_category, selected_day, 3900)
    turnover_recorder(income_category, selected_day, 7200)
    turnover_recorder(expense_category, date(2022, 6, 30), 2700)
    turnover_recorder(income_category, date(2026, 6, 30), 8100)
    filters = {"start": selected_day.isoformat(), "end": selected_day.isoformat(), "amount_from": "20"}

    categories = ledger_client.get(url_report, {**filters, "chart": "categories"})
    monthly = ledger_client.get(url_report, filters)
    monthly_filters = {**filters, "chart": "months"}
    fragment = ledger_client.get(url_report, monthly_filters, headers={"HX-Request": "true"})

    assert categories.status_code == monthly.status_code == fragment.status_code == 200
    assert fragment.headers["HX-Replace-Url"] == f"{url_report}?{urlencode(monthly_filters)}"
    category_panel = _report_panel(parse_html(categories.content.decode()))
    month_panel = _report_panel(parse_html(monthly.content.decode()))
    assert month_panel == parse_html(fragment.content.decode())
    assert list(Markup.iter_elements(category_panel, "details")) == list(Markup.iter_elements(month_panel, "details"))
    assert "checked" in dict(Markup.get_by_id(category_panel, "input", "report-chart-categories").attributes)
    assert "checked" in dict(Markup.get_by_id(month_panel, "input", "report-chart-months").attributes)
    assert all("id" in point for chart in _report_charts(category_panel) for point in chart)
    charts = list(Markup.iter_elements(month_panel, "article"))
    assert [Markup.get_text(next(Markup.iter_elements(chart, "h3"))) for chart in charts] == ["Income", "Expenses"]
    assert all(dict(chart.attributes)["data-anchor-year"] == "2024" for chart in charts)
    assert _report_charts(month_panel) == [
        [{"year": 2024, "amounts": [None] * 5 + [7200] + [None] * 6},
         {"year": 2026, "amounts": [None] * 5 + [8100] + [None] * 6}],
        [{"year": 2022, "amounts": [None] * 5 + [2700] + [None] * 6},
         {"year": 2024, "amounts": [None] * 5 + [3900] + [None] * 6}],
    ]

def test_summary_filters_rows_by_current_category_totals_and_keeps_paths(
    ledger_client: Client, url_report: str, book: Book, expense_category: Category,
    turnover_recorder: Callable[[Category, date, int], Operation],
) -> None:
    lower, upper, below, above = [
        ChartOfAccounts.save_category(book=book, name=name, kind=expense_category.kind, parent=expense_category)
        for name in ("Lower bound", "Upper bound", "Below", "Above")
    ]
    other = ChartOfAccounts.save_category(book=book, name="Unrelated", kind=expense_category.kind)
    current = date(2025, 6, 2)
    previous = date(2025, 5, 2)

    for category, amount_minor in ((lower, 700), (lower, 1300), (upper, 3050), (below, 1999), (above, 3051), (other, 2500)):
        turnover_recorder(category, current, amount_minor)

    for category, amount_minor in ((lower, 400), (upper, 9000), (below, 2500)):
        turnover_recorder(category, previous, amount_minor)

    filters = {
        "start": current.isoformat(), "end": current.isoformat(), "category": expense_category.name,
        "comparison": "month", "amount_from": "20", "amount_to": "30,50", "chart": "categories",
    }
    response = ledger_client.get(url_report, filters, headers={"HX-Request": "true"})

    assert response.status_code == 200
    assert response.headers["HX-Replace-Url"] == f"{url_report}?{urlencode(filters)}"
    panel = _report_panel(parse_html(response.content.decode()))
    inputs = _report_inputs(panel)
    assert (inputs["amount_from"]["value"], inputs["amount_to"]["value"]) == ("20", "30,50")
    category_rows = [
        (int(attrs["data-report-category"]), row) for row in Markup.iter_elements(panel, "li")
        if "data-report-category" in (attrs := dict(row.attributes))
    ]
    assert [category_id for category_id, _ in category_rows] == [expense_category.pk, upper.pk, lower.pk]
    parent_row, upper_row, lower_row = (row for _, row in category_rows)
    assert lower_row in Markup.iter_elements(parent_row, "li")
    assert _report_amounts(next(Markup.iter_elements(upper_row, "div"))) == ("90", "30.50")
    assert _report_amounts(next(Markup.iter_elements(lower_row, "div"))) == ("4", "20")
    chart, = _report_charts(panel)
    assert [(point["id"], point["amount"], point["previous"]) for point in chart] == [
        (str(expense_category.pk), 10100, 11900),
        (str(upper.pk), 3050, 9000),
        (str(lower.pk), 2000, 400),
    ]
    profit, = [row for row in Markup.iter_elements(panel, "li") if "Profit" in row]
    assert _report_amounts(profit) == ("-119", "-101")

@pytest.mark.parametrize(
    ("bounds", "visible_amount"),
    [
        pytest.param({"amount_from": "120.51"}, "12,050", id="minimum"),
        pytest.param({"amount_to": "120.50"}, "120.50", id="maximum"),
    ],
)
def test_summary_amount_bounds_follow_currency_precision(
    ledger_client: Client, url_report: str, book: Book, user: User, bank: Account, expense_category: Category,
    bounds: dict[str, str], visible_amount: str,
) -> None:
    yen = Currency.objects.create(code="JPY", minor_digits=0)
    yen_account = ChartOfAccounts.save_account(book=book, name="Yen account", currency=yen, users=[user])
    day = date(2025, 6, 2)

    for account in (bank, yen_account):
        Journal.create_operation(
            book=book, actor=user, account=account, category=expense_category, kind=expense_category.kind,
            posted_on=day, amount_minor=12050, description="Report example",
        )

    response = ledger_client.get(url_report, {"start": day.isoformat(), "end": day.isoformat(), **bounds})

    assert response.status_code == 200
    panel = _report_panel(parse_html(response.content.decode()))
    row, = [node for node in Markup.iter_elements(panel, "li") if "data-report-category" in dict(node.attributes)]
    assert _report_amounts(next(Markup.iter_elements(row, "div"))) == (visible_amount,)
    assert "No categories in this amount range." in panel

@pytest.mark.parametrize(
    "filters,error",
    [
        pytest.param({"start": "not a date"}, "Enter a valid date.", id="invalid-date"),
        pytest.param(
            {"start": "2025-06-03", "end": "2025-06-02"},
            "The start date must not be after the end date.", id="inverted-period",
        ),
        pytest.param(
            {"amount_from": "100", "amount_to": "99.99"},
            "The upper amount must be at least the lower amount.", id="inverted-amount",
        ),
    ],
)
def test_report_shows_invalid_filters_without_rendering_totals(
    ledger_client: Client, url_report: str, filters: dict[str, str], error: str,
) -> None:
    response = ledger_client.get(url_report, filters)

    assert response.status_code == 200
    panel = _report_panel(parse_html(response.content.decode()))
    assert error in panel
    assert "Profit" not in panel
