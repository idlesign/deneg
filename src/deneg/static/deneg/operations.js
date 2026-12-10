(() => {
    "use strict";

    class OperationTable {
        constructor(workspace) {
            this.workspace = workspace;
            this.dock = workspace.parentElement.querySelector(".operation-dock");
            this.gap = Number.parseFloat(getComputedStyle(this.dock).getPropertyValue("--operation-dock-gap"));
            const scheduleDock = () => {
                if (!this.dockFrame) {
                    this.dockFrame = requestAnimationFrame(() => {
                        this.dockFrame = 0;
                        this.placeEditor();
                    });
                }
            };
            window.addEventListener("scroll", scheduleDock, { passive: true });
            window.addEventListener("resize", scheduleDock);
            new ResizeObserver(scheduleDock).observe(this.dock);
            workspace.addEventListener("click", (event) => this.onClick(event));
            workspace.addEventListener("dblclick", (event) => this.onDoubleClick(event));
            workspace.addEventListener("keydown", (event) => {
                if (event.target.matches("[data-operation]") && event.key === "Enter") {
                    event.preventDefault();
                    this.loadEditor(event.target);
                }
            });
            document.addEventListener("htmx:afterSettle", () => {
                this.highlightRow();
                scheduleDock();
            });
            this.placeEditor();
        }

        placeEditor() {
            const height = this.dock.offsetHeight;
            const column = this.dock.parentElement.getBoundingClientRect();
            const row = this.selectedRow?.getBoundingClientRect();
            const pinnedTop = Math.min(this.gap, column.bottom - height);
            let top = this.gap;

            if (row && column.top < this.gap && row.bottom > Math.max(0, pinnedTop) && row.top < pinnedTop + height) {
                // Keep the edited row clear without moving the page or changing the table layout.
                const below = row.bottom + this.gap;
                const limit = Math.min(column.bottom, window.innerHeight - this.gap);
                top = below + height <= limit ? below : row.top - height - this.gap;
            }

            this.dock.style.setProperty("--operation-dock-top", `${top}px`);
            this.workspace.style.setProperty("--operation-dock-height", `${height}px`);
        }

        onClick(event) {
            if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;

            if (event.target.closest("[data-operation-category]") && event.detail > 0) {
                event.preventDefault();
                return;
            }

            const button = event.target.closest("[data-inline-description]");
            if (!button) return;

            window.clearTimeout(this.pendingClick);
            if (event.detail === 0) this.editDescription(button);
            else if (event.detail === 1) {
                this.pendingClick = window.setTimeout(() => this.editDescription(button), 280);
            }
        }

        onDoubleClick(event) {
            const row = event.target.closest("[data-operation]");
            if (!row || event.target.closest("form")) return;

            window.clearTimeout(this.pendingClick);
            event.preventDefault();
            const category = event.target.closest("[data-operation-category]");
            if (category) window.location.assign(category.href);
            else this.loadEditor(row);
        }

        loadEditor(row) {
            const panel = document.querySelector("#operation-panel");
            if (!panel.querySelector(".htmx-request")) {
                htmx.ajax("GET", row.dataset.editUrl, { target: panel, swap: "outerHTML" });
            }
        }

        highlightRow() {
            const current = document.querySelector("#operation-panel")?.dataset.editOperation;
            this.selectedRow = null;
            for (const row of this.workspace.querySelectorAll("[data-operation]")) {
                const active = row.dataset.operation === current;
                row.toggleAttribute("data-active", active);
                if (active) {
                    row.setAttribute("aria-current", "true");
                    this.selectedRow = row;
                } else {
                    row.removeAttribute("aria-current");
                }
            }
        }

        editDescription(button) {
            if (!button.isConnected || button.hidden || this.inline?.saving) return;
            this.closeDescription();

            const form = document.createElement("form");
            const input = document.createElement("input");
            input.type = "text";
            input.className = "input input-sm w-full";
            input.setAttribute("aria-label", button.title);
            input.value = button.textContent;
            const state = { button, form, input, original: input.value, row: button.closest("[data-operation]") };
            this.inline = state;
            form.append(input);
            button.hidden = true;
            button.after(form);
            input.focus({ preventScroll: true });
            input.select();
            input.addEventListener("input", () => input.setCustomValidity(""));
            input.addEventListener("blur", () => {
                if (!state.saving && this.inline === state) this.closeDescription();
            });
            input.addEventListener("keydown", (event) => {
                if (event.key === "Escape" && !state.saving) {
                    event.preventDefault();
                    this.closeDescription(true);
                }
            });
            form.addEventListener("submit", (event) => {
                event.preventDefault();
                if (!state.saving) this.saveDescription(state);
            });
        }

        closeDescription(focus = false) {
            const state = this.inline;
            if (!state) return;
            this.inline = null;
            state.form.remove();
            state.button.hidden = false;
            if (focus) state.button.focus({ preventScroll: true });
        }

        async saveDescription(state) {
            const description = state.input.value;
            if (description === state.original) {
                this.closeDescription(true);
                return;
            }

            const panel = document.querySelector("#operation-panel");
            const csrfmiddlewaretoken = panel.querySelector("[name=csrfmiddlewaretoken]").value;
            state.saving = true;
            state.input.readOnly = true;

            try {
                const response = await fetch(state.row.dataset.descriptionUrl, {
                    method: "POST",
                    body: new URLSearchParams({ description, csrfmiddlewaretoken }),
                });
                if (response.status !== 204) throw new Error(response.statusText);

                if (panel.dataset.editOperation === state.row.dataset.operation) {
                    const field = panel.querySelector("[name=description]");
                    if (field.value === state.original) field.value = description;
                }
                state.button.firstElementChild.textContent = description;
                this.closeDescription(true);
            } catch {
                state.saving = false;
                state.input.readOnly = false;
                state.input.setCustomValidity(state.row.closest("#category-results").dataset.descriptionError);
                state.input.reportValidity();
                return;
            }

            htmx.ajax("GET", window.location.pathname + window.location.search, {
                target: "#category-results", swap: "outerHTML",
            });
        }
    }

    const workspace = document.querySelector("#branch-operations");
    if (workspace) new OperationTable(workspace);
})();
