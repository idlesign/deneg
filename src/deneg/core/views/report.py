from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils.functional import Promise
from django.utils.translation import gettext_lazy as _
from siteajax.toolbox import AjaxResponse

from ..forms.report import ReportFilterForm
from ..models import Category
from ..services.reports import CategorySummaryRow, CurrencySummary, LedgerReports, MonthlySeries
from .base import LedgerView

@dataclass(frozen=True, slots=True)
class _ReportGroup:
    label: Promise
    total_minor: int
    previous_total_minor: int | None
    rows: tuple[tuple[CategorySummaryRow, bool, int, range], ...]
    monthly: tuple[MonthlySeries, ...]
    user_id: int

    @property
    def chart_data(self) -> tuple[dict[str, str | int | None], ...]:
        """Describe the visible categories once, keeping the report's totals."""
        return tuple(
            {
                "id": str(row.category.pk),
                "parent": str(row.category.parent_id) if row.category.parent_id is not None else None,
                "name": row.category.get_display_name(self.user_id),
                "amount": row.amount_minor,
                "previous": row.previous_minor,
                "own": row.own_minor,
                "previous_own": row.previous_own_minor,
            }
            for row, own, _, _ in self.rows if not own
        )

    @property
    def monthly_chart_data(self) -> tuple[dict[str, int | tuple[int | None, ...]], ...]:
        """Describe the available years without substituting zero for missing months."""
        return tuple({"year": series.year, "amounts": series.amounts_minor} for series in self.monthly)

class ReportView(LedgerView):
    """Show a collapsible category report for the active book and requested dates."""

    varies_on_htmx = True
    _chart_cookie_name = "deneg_report_chart"

    def get(self, request: HttpRequest) -> HttpResponse:
        """Show the selected period and its optional comparison."""
        filter_form = ReportFilterForm(data=request.GET or None)
        chart = request.GET.get("chart")

        if chart not in {"categories", "months"}:
            chart = request.COOKIES.get(self._chart_cookie_name)

        chart_months = chart != "categories"
        summary = None

        if not filter_form.is_bound or filter_form.is_valid():
            filters = filter_form.cleaned_data if filter_form.is_bound else {}

            try:
                summary = LedgerReports.get_period_summary(book=self.book, include_monthly=chart_months, **filters)

            except ValidationError as error:
                filter_form.add_error(None, error)

            else:
                filter_form = ReportFilterForm(initial={
                    "start": summary.start,
                    "end": summary.end,
                    "comparison": filters.get("comparison", ""),
                    "category": filters.get("category", ""),
                    "amount_from": filter_form["amount_from"].value(),
                    "amount_to": filter_form["amount_to"].value(),
                })

        context = {
            "filter_form": filter_form,
            "chart_months": chart_months,
            "chart_cookie_name": self._chart_cookie_name,
            "summary": summary,
            "reports": tuple((report, self._get_report_groups(report)) for report in summary.currencies) if summary else (),
            "has_monthly_data": bool(summary and any(
                report.monthly_income or report.monthly_expense for report in summary.currencies
            )),
        }

        if self.is_partial():
            response = AjaxResponse(render(request, "deneg/partials/report_panel.html", context))
            response.url = request.get_full_path()
            return response

        return render(request, "deneg/report.html", context)

    @staticmethod
    def _get_report_rows(
        report: CurrencySummary, kind: Category.Kind,
    ) -> tuple[tuple[CategorySummaryRow, bool, int, range], ...]:
        pending = [(row, False) for row in reversed(report.tree) if row.category.kind == kind]
        rows = []

        while pending:
            row, own = pending.pop()
            rows.append((row, own, row.depth + int(own)))

            if not own and row.children:
                pending.extend((child, False) for child in reversed(row.children))

                if row.own_minor or row.previous_own_minor:
                    pending.append((row, True))

        # Close each branch as soon as the next row leaves it, without recursive template includes.
        return tuple(
            (row, own, depth, range(depth - (rows[index + 1][2] if index + 1 < len(rows) else 0)))
            for index, (row, own, depth) in enumerate(rows)
        )

    def _get_report_groups(self, report: CurrencySummary) -> tuple[_ReportGroup, ...]:
        totals = report.totals
        previous = report.previous_totals
        user_id = self.request.user.pk
        groups = (
            _ReportGroup(
                label=_("Expenses"),
                total_minor=totals.expense_minor,
                previous_total_minor=previous.expense_minor if previous is not None else None,
                rows=self._get_report_rows(report, Category.Kind.EXPENSE),
                monthly=report.monthly_expense,
                user_id=user_id,
            ),
            _ReportGroup(
                label=_("Income"),
                total_minor=totals.income_minor,
                previous_total_minor=previous.income_minor if previous is not None else None,
                rows=self._get_report_rows(report, Category.Kind.INCOME),
                monthly=report.monthly_income,
                user_id=user_id,
            ),
        )
        return tuple(sorted(groups, key=lambda group: group.total_minor, reverse=True))
