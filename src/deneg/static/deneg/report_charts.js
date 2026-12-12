(() => {
    "use strict";

    const Chart = window["frappe-charts"]?.Chart;
    if (!Chart) return;

    const charts = new WeakMap();
    const axisSelector = ".x.axis";
    const axisLabelSelector = `${axisSelector} text`;
    const axisLabelGap = 4;
    const barSelector = ".dataset-units .bar[data-point-index]";
    const yearColors = [
        "var(--report-chart-year-minus-2)", "var(--report-chart-year-minus-1)", "var(--report-chart-current)",
        "var(--report-chart-year-plus-1)", "var(--report-chart-year-plus-2)",
    ];

    function getInitials(name) {
        const letters = Array.from(name.matchAll(/([\p{L}\p{N}]\p{M}*)[\p{L}\p{M}\p{N}]*/gu), ([, letter]) => letter);
        return letters.length ? letters : [name.match(/\S/u)?.[0] ?? ""];
    }

    function getAmountFormatter(minorDigits) {
        return new Intl.NumberFormat(document.documentElement.lang, { maximumFractionDigits: minorDigits }).format;
    }

    function calculateLinearTrend(values) {
        const points = values.flatMap((amount, month) => amount === null ? [] : [{ amount, month }]);
        if (points.length < 2) return null;

        const meanMonth = points.reduce((total, { month }) => total + month, 0) / points.length;
        const meanAmount = points.reduce((total, { amount }) => total + amount, 0) / points.length;
        let covariance = 0;
        let variance = 0;

        for (const { amount, month } of points) {
            const offset = month - meanMonth;
            covariance += offset * (amount - meanAmount);
            variance += offset ** 2;
        }

        const slope = covariance / variance;
        const firstMonth = points[0].month;
        const lastMonth = points.at(-1).month;

        // Draw the least-squares fit over the observed span, without extrapolating.
        return values.map((_, month) =>
            month < firstMonth || month > lastMonth ? null : meanAmount + slope * (month - meanMonth)
        );
    }

    function createBarChart(plot, {
        data, colors, barOptions, formatAmount, formatLabel, formatValue = formatAmount, labelSpaceRatio, type = "bar",
    }) {
        const chart = new Chart(plot, {
            type,
            height: 190,
            data,
            colors,
            axisOptions: { yAxisMode: "span", numberFormatter: formatAmount, seriesLabelSpaceRatio: labelSpaceRatio },
            barOptions: { radius: 2, ...barOptions },
            tooltipOptions: { formatTooltipX: formatLabel, formatTooltipY: formatValue },
            valuesOverPoints: false,
            showLegend: false,
            animate: false,
            disableEntryAnimation: true,
        });
        plot.addEventListener("mousemove", ({ target }) => {
            if (!target.closest(barSelector)) chart.hideTooltip();
        });
        return chart;
    }

    class CategoryChart {
        constructor(card) {
            this.plot = card.querySelector("[data-chart-plot]");
            this.back = card.querySelector("[data-chart-back]");
            this.level = card.querySelector("[data-chart-level]");
            this.choices = card.querySelector("[data-chart-choices]");
            this.choiceTemplate = card.querySelector("[data-chart-choice]");
            this.periods = [
                { name: card.dataset.previousLabel, field: "previous", color: "var(--report-chart-previous)" },
                { name: card.dataset.currentLabel, field: "amount", color: "var(--report-chart-current)" },
            ].filter(({ name }) => name);
            this.ownLabel = card.dataset.ownLabel;
            const minorDigits = Number(card.dataset.minorDigits);
            this.divisor = 10 ** minorDigits;
            this.formatAmount = getAmountFormatter(minorDigits);
            this.path = [];
            this.children = new Map();
            const categories = JSON.parse(card.querySelector("script[type='application/json']").textContent);

            for (const category of categories) {
                if (!this.children.has(category.parent)) this.children.set(category.parent, []);
                this.children.get(category.parent).push(category);
            }

            this.back.addEventListener("click", () => {
                const previous = this.path.pop();
                this.render();
                this.choices.querySelector(`[data-chart-branch="${CSS.escape(previous.id)}"]`)
                    ?.focus({ preventScroll: true });
            });
            this.plot.addEventListener("click", ({ target }) => this.open(this.getPoint(target)));
            this.plot.addEventListener("pointerover", ({ target }) => {
                target.classList.toggle("report-chart-link", this.hasChildren(this.getPoint(target)));
            });

            this.labelObserver = new MutationObserver((changes) => {
                if (changes.some(({ target, addedNodes }) => Array.from(addedNodes).some((node) =>
                    node instanceof SVGElement &&
                    (target.matches(axisSelector) || node.matches(axisSelector) || node.querySelector(axisSelector))
                ))) {
                    this.fitLabels();
                }
            });
            this.labelObserver.observe(this.plot, { childList: true, subtree: true });

            this.render();
        }

        fitLabels() {
            const labels = Array.from(this.plot.querySelectorAll(axisLabelSelector));
            const { unitWidth, xAxis: { positions } } = this.chart.state;
            const language = document.documentElement.lang;

            // Frappe shortens ticks by character count; use the rendered text width instead.
            for (const [index, label] of labels.entries()) {
                label.textContent = this.labels[index];
            }

            const abbreviated = labels.flatMap((label, index) => {
                if (label.getComputedTextLength() + axisLabelGap <= unitWidth) return [];

                return [{ label, initials: getInitials(this.points[index].name) }];
            });

            for (const { label, initials } of abbreviated) {
                label.textContent = initials.join("").toLocaleUpperCase(language);
            }

            const dense = abbreviated.filter(({ label, initials }) =>
                initials.length > 1 && label.getComputedTextLength() + axisLabelGap > unitWidth
            );

            for (const { label, initials } of dense) {
                label.textContent = initials[0].toLocaleUpperCase(language);
            }

            // Space out the remaining ticks if there is less room than a single initial needs.
            let rightEdge = -Infinity;
            const visible = labels.map((label, index) => {
                const halfWidth = label.getComputedTextLength() / 2;
                const center = positions[index];
                if (center - halfWidth < rightEdge + axisLabelGap) return false;

                rightEdge = center + halfWidth;
                return true;
            });

            for (const [index, label] of labels.entries()) {
                label.setAttribute("visibility", visible[index] ? "visible" : "hidden");
            }
        }

        destroy() {
            this.labelObserver.disconnect();
            this.chart.destroy();
        }

        getPoint(target) {
            const bar = target.closest(barSelector);
            if (bar) return this.points[Number(bar.dataset.pointIndex)];

            if (target.matches(axisLabelSelector)) {
                return this.points[Array.from(this.plot.querySelectorAll(axisLabelSelector)).indexOf(target)];
            }

            return undefined;
        }

        hasChildren(point) {
            return point !== undefined && this.children.has(point.id);
        }

        open(point) {
            if (!this.hasChildren(point)) return;

            this.path.push(point);
            this.render();
            this.back.focus({ preventScroll: true });
        }

        render() {
            const branch = this.path.at(-1);
            this.points = [...this.children.get(branch?.id ?? null)];

            if (branch && (branch.own || branch.previous_own)) {
                this.points.push({ name: this.ownLabel, amount: branch.own, previous: branch.previous_own });
            }

            this.labels = this.points.map((point) => this.hasChildren(point) ? `${point.name} ›` : point.name);
            const data = {
                labels: this.labels,
                datasets: this.periods.map(({ name, field }) => ({
                    name,
                    values: this.points.map((point) => point[field] / this.divisor),
                })),
            };

            if (this.chart) {
                this.chart.hideTooltip();
                this.chart.update(data);
            } else {
                this.chart = createBarChart(this.plot, {
                    data,
                    colors: this.periods.map(({ color }) => color),
                    barOptions: { maxWidth: 64, gap: 8 },
                    formatAmount: this.formatAmount,
                    formatLabel: (label, index) => this.points[index]?.name ?? label,
                });
            }

            this.back.hidden = this.path.length === 0;
            this.level.textContent = this.path.map(({ name }) => name).join(" / ");
            this.choices.replaceChildren();

            for (const point of this.points) {
                if (!this.hasChildren(point)) continue;

                const choice = this.choiceTemplate.content.firstElementChild.cloneNode(true);
                choice.querySelector("[data-chart-choice-name]").textContent = point.name;
                choice.dataset.chartBranch = point.id;
                choice.addEventListener("click", () => this.open(point));
                this.choices.append(choice);
            }
        }
    }

    function mountMonthlyChart(card) {
        const plot = card.querySelector("[data-chart-plot]");
        const series = JSON.parse(card.querySelector("script[type='application/json']").textContent);
        const minorDigits = Number(card.dataset.minorDigits);
        const divisor = 10 ** minorDigits;
        const anchorYear = Number(card.dataset.anchorYear);
        const colors = series.map(({ year }) => yearColors[year - anchorYear + 2]);
        const formatAmount = getAmountFormatter(minorDigits);
        const language = document.documentElement.lang;
        const formatShortMonth = new Intl.DateTimeFormat(language, { month: "short", timeZone: "UTC" }).format;
        const formatMonth = new Intl.DateTimeFormat(language, { month: "long", timeZone: "UTC" }).format;
        const months = Array.from({ length: 12 }, (_, month) => new Date(Date.UTC(2000, month, 1)));
        const datasets = series.map(({ year, amounts }) => ({
            name: `${year}`,
            chartType: "bar",
            values: amounts.map((amount) => amount === null ? null : amount / divisor),
        }));

        const anchor = datasets.find(({ name }) => name === `${anchorYear}`);
        const trend = anchor && calculateLinearTrend(anchor.values);

        if (trend) {
            const legend = card.querySelector("[data-chart-trend-legend]");
            legend.hidden = false;
            datasets.push({
                name: legend.textContent.trim(),
                chartType: "line",
                lineOptions: { dashed: true, showGaps: true, showDots: false },
                values: trend,
            });
            colors.push("var(--report-chart-trend)");
        }

        for (const [index, swatch] of card.querySelectorAll("[data-chart-year-swatch]").entries()) {
            swatch.style.backgroundColor = colors[index];
        }

        const description = card.querySelector("[data-chart-description]");

        for (const [index, month] of months.entries()) {
            const values = datasets.flatMap(({ name, values }) =>
                values[index] === null ? [] : [`${name} — ${formatAmount(values[index])}`]
            );
            if (!values.length) continue;

            const item = document.createElement("li");
            item.textContent = `${formatMonth(month)}: ${values.join("; ")}`;
            description.append(item);
        }

        return createBarChart(plot, {
            type: trend ? "axis-mixed" : "bar",
            data: { labels: months.map(formatShortMonth), datasets },
            colors,
            barOptions: { maxWidth: 32, gap: 2, spaceRatio: 0.22 },
            labelSpaceRatio: 1,
            formatAmount,
            formatLabel: (_, index) => formatMonth(months[index]),
            formatValue: (value) => value === null ? "—" : formatAmount(value),
        });
    }

    function mountCharts(root) {
        for (const card of root.querySelectorAll("[data-report-chart][hidden]")) {
            card.hidden = false;
            charts.set(card, card.hasAttribute("data-monthly-chart") ? mountMonthlyChart(card) : new CategoryChart(card));
        }
    }

    function saveChartPreference({ target }) {
        if (!target.matches("[data-chart-cookie] input[type='radio'][name='chart']:checked")) return;
        if (target.value !== "months" && target.value !== "categories") return;

        const { chartCookie } = target.closest("[data-chart-cookie]").dataset;
        const path = new URL(target.form.action).pathname;
        const secure = window.location.protocol === "https:" ? "; Secure" : "";

        try {
            document.cookie = `${chartCookie}=${target.value}; Path=${path}; Max-Age=31536000; SameSite=Lax${secure}`;
        } catch {
            // The chosen mode still applies to the current address.
        }
    }

    mountCharts(document);
    document.addEventListener("change", saveChartPreference, true);
    document.addEventListener("htmx:afterSettle", ({ target }) => mountCharts(target));
    document.addEventListener("htmx:beforeCleanupElement", ({ target }) => {
        charts.get(target)?.destroy();
        charts.delete(target);
    });
})();
