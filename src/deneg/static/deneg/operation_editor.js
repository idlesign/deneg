(() => {
    "use strict";

    const editors = new WeakMap();

    class OperationEditor {
        constructor(panel) {
            this.panel = panel;
            this.form = panel.querySelector("[data-operation-form]");
            const fields = this.form.elements;
            this.amount = fields.namedItem("amount");
            this.account = fields.namedItem("account");
            this.category = fields.namedItem("category");
            this.target = fields.namedItem("target_account");
            this.description = fields.namedItem("description");
            this.suggestions = panel.querySelector("[data-operation-suggestions]");
            this.manualAccount = panel.hasAttribute("data-operation-invalid") || panel.hasAttribute("data-edit-operation");

            this.category?.addEventListener("change", () => {
                this.updateFields();
                this.scheduleSuggestions();
            });
            this.account?.addEventListener("change", () => {
                this.manualAccount = true;
                this.updateFields();
                this.scheduleSuggestions();
            });
            this.updateFields();

            if (this.description?.dataset.operationSuggestionsUrl) {
                this.descriptionArea = this.description.closest("[data-operation-description]");
                this.description.addEventListener("input", () => this.scheduleSuggestions());
                this.description.addEventListener("focus", () => this.showSuggestions());
                this.descriptionArea.addEventListener("focusout", (event) => {
                    if (!this.descriptionArea.contains(event.relatedTarget)) this.suggestions.hidden = true;
                });
                this.descriptionArea.addEventListener("keydown", (event) => this.chooseWithKeyboard(event));
                this.suggestions.addEventListener("mousedown", (event) => {
                    if (event.target.closest("[data-operation-suggestion]")) event.preventDefault();
                });
                this.suggestions.addEventListener("click", (event) => {
                    const choice = event.target.closest("[data-operation-suggestion]");
                    if (choice) this.acceptSuggestion(choice);
                });
            }
        }

        updateFields() {
            if (!this.category) return;

            const transfer = this.category.value === "transfer";
            const currency = this.account.selectedOptions[0]?.dataset.currency;
            this.target.disabled = !transfer;

            for (const option of this.target.options) {
                const excluded = Boolean(option.value && (
                    option.value === this.account.value || (currency && option.dataset.currency !== currency)
                ));
                option.hidden = option.disabled = excluded;
            }

            if (this.target.selectedOptions[0]?.disabled) this.target.value = "";

            for (const field of [this.account, this.category, this.target]) {
                field.dispatchEvent(new Event("deneg:choices-changed"));
            }
        }

        clearSuggestions() {
            window.clearTimeout(this.timer);
            this.request?.abort();
            this.suggestions?.replaceChildren();
            if (this.suggestions) this.suggestions.hidden = true;
        }

        scheduleSuggestions() {
            if (!this.descriptionArea) return;

            this.clearSuggestions();
            if (this.description.value.trim()) {
                this.timer = window.setTimeout(() => this.requestSuggestions(), 500);
            }
        }

        async requestSuggestions() {
            if (!this.panel.isConnected) return;

            const request = new AbortController();
            this.request = request;
            const body = new URLSearchParams({
                description: this.description.value,
                category: this.category.value,
                account: this.account.value,
                manual_account: this.manualAccount ? "yes" : "no",
                csrfmiddlewaretoken: this.form.elements.namedItem("csrfmiddlewaretoken").value,
            });

            try {
                const response = await fetch(this.description.dataset.operationSuggestionsUrl, {
                    method: "POST", body, signal: request.signal,
                });

                if (response.ok && !response.redirected) {
                    const markup = await response.text();
                    if (!request.signal.aborted && this.panel.isConnected) {
                        this.suggestions.innerHTML = markup;
                        this.showSuggestions();
                    }
                }
            } catch (error) {
                if (error.name !== "AbortError") console.warn("Could not load description history.");
            }
        }

        showSuggestions() {
            this.suggestions.hidden = !this.suggestions.childElementCount
                || !this.descriptionArea.contains(document.activeElement);
        }

        acceptSuggestion(choice) {
            const { account, category, description, amount, currency } = choice.dataset;

            if (account && !this.manualAccount) this.account.value = account;
            if (category) this.category.value = category;
            this.description.value = description;
            if (currency === this.account.selectedOptions[0]?.dataset.currency) {
                this.amount.value = amount;
            }

            this.updateFields();
            this.clearSuggestions();
            this.amount.focus({ preventScroll: true });
            this.amount.select();
        }

        chooseWithKeyboard(event) {
            if (this.suggestions.hidden || event.defaultPrevented || event.isComposing
                || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) {
                return;
            }

            const choices = Array.from(this.suggestions.querySelectorAll("[data-operation-suggestion]"));
            const position = choices.indexOf(event.target);
            const onInput = event.target === this.description;

            if (event.key === "Escape") {
                event.preventDefault();
                this.clearSuggestions();
                this.description.focus({ preventScroll: true });
            } else if (event.key === "Enter" && onInput) {
                event.preventDefault();
                this.acceptSuggestion(choices[0]);
            } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
                event.preventDefault();
                const offset = event.key === "ArrowDown" ? 1 : -1;
                const next = onInput && offset < 0 ? choices.at(-1) : choices.at((position + offset) % choices.length);
                next?.focus();
            }
        }

        focusOperation(preventScroll = false) {
            const invalid = Array.from(this.form.querySelectorAll("[aria-invalid='true']"))
                .find((field) => !field.disabled && !field.closest("[hidden]"));
            const amount = this.form.elements.namedItem("amount");
            const preferred = invalid || (amount?.disabled ? this.description : amount);
            preferred?.focus({ preventScroll });
        }
    }

    function initialize(root) {
        const panel = root.matches?.("[data-operation-mode]") ? root : root.querySelector("[data-operation-mode]");
        const form = panel?.querySelector("[data-operation-form]");
        if (!form || editors.has(form)) return null;

        const editor = new OperationEditor(panel);
        editors.set(form, editor);
        return editor;
    }

    document.addEventListener("htmx:configRequest", ({ detail }) => {
        if (detail.elt.matches("[data-category-operation]")) {
            detail.path = detail.path.split("?")[0] + window.location.search;
        }
    });

    document.addEventListener("submit", (event) => {
        const form = event.target;
        const button = event.submitter;
        const sameDate = button?.hasAttribute("data-confirm-same-date")
            && form.elements.namedItem("posted_on")?.value === button.dataset.originalDate;
        if (form.closest("[data-operation-mode].htmx-settling")
            || (sameDate && !window.confirm(button.dataset.confirmSameDate))) {
            event.preventDefault();
            event.stopImmediatePropagation();
        }
    }, true);

    document.addEventListener("htmx:beforeSend", ({ detail }) => {
        editors.get(detail.elt)?.clearSuggestions();
    });

    document.addEventListener("htmx:afterSettle", ({ detail }) => {
        const editor = initialize(detail.elt);
        if (editor && (editor.panel.dataset.editOperation || editor.form.matches("[data-category-operation]"))) {
            editor.focusOperation(true);
        }
    });

    const editor = initialize(document);
    if (editor?.form.matches("[data-category-operation]") && document.activeElement === document.body
        && window.matchMedia("(min-width: 48rem) and (hover: hover) and (pointer: fine)").matches) {
        editor.focusOperation(true);
    }
})();
