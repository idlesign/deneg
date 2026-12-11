(() => {
    "use strict";

    const Chart = window["frappe-charts"]?.Chart;
    if (!Chart) return;

    const charts = new WeakMap();
    const axisLabelSelector = ".x.axis text";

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
            this.formatAmount = new Intl.NumberFormat(document.documentElement.lang, {
                maximumFractionDigits: minorDigits,
            }).format;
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
                if (changes.some(({ addedNodes }) => Array.from(addedNodes).some((node) => node instanceof SVGElement))) {
                    this.fitLabels();
                }
            });
            this.labelObserver.observe(this.plot, { childList: true, subtree: true });

            this.render();
        }

        fitLabels() {
            for (const label of this.plot.querySelectorAll(".dataset-bars .data-point-value")) {
                const bar = label.previousElementSibling;
                if (bar && label.getComputedTextLength() + 2 > bar.getBBox().width) {
                    label.setAttribute("visibility", "hidden");
                }
            }
        }

        destroy() {
            this.labelObserver.disconnect();
            this.chart.destroy();
        }

        getPoint(target) {
            const bar = target.closest(".dataset-units [data-point-index]");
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

            const data = {
                labels: this.points.map((point) => this.hasChildren(point) ? `${point.name} ›` : point.name),
                datasets: this.periods.map(({ name, field }) => ({
                    name,
                    values: this.points.map((point) => point[field] / this.divisor),
                })),
            };

            if (this.chart) {
                this.chart.update(data);
            } else {
                this.chart = new Chart(this.plot, {
                    type: "bar",
                    height: 190,
                    data,
                    colors: this.periods.map(({ color }) => color),
                    axisOptions: { yAxisMode: "span", numberFormatter: this.formatAmount },
                    barOptions: { radius: 2, maxWidth: 64, gap: 8 },
                    tooltipOptions: {
                        formatTooltipX: (label, index) => this.points[index]?.name ?? label,
                        formatTooltipY: this.formatAmount,
                    },
                    valuesOverPoints: true,
                    showLegend: false,
                    animate: false,
                    disableEntryAnimation: true,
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

    function mountCharts(root) {
        for (const card of root.querySelectorAll("[data-report-chart][hidden]")) {
            card.hidden = false;
            charts.set(card, new CategoryChart(card));
        }
    }

    mountCharts(document);
    document.addEventListener("htmx:afterSettle", ({ target }) => mountCharts(target));
    document.addEventListener("htmx:beforeCleanupElement", ({ target }) => {
        charts.get(target)?.destroy();
        charts.delete(target);
    });
})();
