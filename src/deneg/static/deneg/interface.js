(() => {
    "use strict";

    function normalizeSearch(text) {
        return text.trim().toLocaleLowerCase().replaceAll("ё", "е");
    }

    class ActionDialog {
        constructor(dialog) {
            this.dialog = dialog;
            this.content = dialog.querySelector("#action-dialog-content");
            dialog.addEventListener("click", (event) => {
                if (event.target === dialog || event.target.closest("[data-close-dialog]")) {
                    dialog.close();
                }
            });
            dialog.addEventListener("close", () => this.content.replaceChildren());
            document.addEventListener("deneg:close-action-dialog", () => dialog.close());
        }

        show() {
            if (this.content.childElementCount && !this.dialog.open) {
                this.dialog.showModal();
                const field = this.content.querySelector("input[name='amount']:not(:disabled)")
                    ?? this.content.querySelector("input:not([type='hidden']):not(:disabled), select:not([hidden]):not(:disabled)");
                field?.focus();
            }
        }
    }

    class CategoryTree {
        static storageKey = "deneg.categoryTree";

        static loadPreferences() {
            try {
                return JSON.parse(localStorage.getItem(this.storageKey)) ?? {};
            } catch {
                // Storage may be unavailable in the current browser.
                return undefined;
            }
        }

        constructor(tree) {
            this.tree = tree;
            this.toggle = tree.querySelector("[data-toggle-category-tree]");
            this.heading = tree.querySelector("[data-category-heading]");
            this.content = tree.querySelector("#category-tree-content");
            this.list = tree.querySelector("#category-tree-items");
            this.search = tree.querySelector("[data-category-search] input");
            this.ownedToggle = tree.querySelector("[data-toggle-owned-categories]");
            const preferences = CategoryTree.loadPreferences();
            this.branches = preferences?.branches ?? {};
            this.collapsed = preferences?.collapsed === true;
            this.ownedOnly = preferences?.ownedOnly === true;

            this.toggle.hidden = false;
            this.toggle.addEventListener("click", () => {
                this.collapsed = !this.collapsed;
                this.refresh();
                this.revealCurrent();
                this.save();
            });
            this.ownedToggle.addEventListener("click", () => {
                this.setOwnedOnly(!this.ownedOnly);
                this.save();
            });
            tree.addEventListener("click", (event) => {
                const branch = event.target.closest("[data-tree-branch]");

                if (branch) {
                    const item = branch.closest("[data-tree-item]");
                    this.branches[item.dataset.treeItem] = branch.getAttribute("aria-expanded") !== "true";
                    this.refresh();
                    this.save();
                }
            });
            this.search.addEventListener("input", () => this.refresh());
            this.list.addEventListener("htmx:oobBeforeSwap", () => {
                this.scrollBeforeSwap = this.list.scrollTop;
            });
            this.refreshItems();
        }

        setOwnedOnly(ownedOnly) {
            if (this.ownedOnly === ownedOnly) return;

            this.ownedOnly = ownedOnly;
            this.refresh();
            this.revealCurrent();
        }

        restoreOwnedFilter() {
            const preferences = CategoryTree.loadPreferences();
            if (preferences) this.setOwnedOnly(preferences.ownedOnly === true);
        }

        refreshItems(reveal = true) {
            this.items = Array.from(this.list.querySelectorAll("[data-tree-item]"));
            this.byKey = new Map(this.items.map((item) => [item.dataset.treeItem, item]));
            this.search.parentElement.hidden = !this.items.length;

            for (const item of this.list.querySelectorAll("[data-tree-initial-open='ancestor']")) {
                this.branches[item.dataset.treeItem] = true;
            }

            this.refresh();
            const current = this.list.querySelector("[data-tree-item] [aria-current='page']");

            if (!this.ownedOnly && this.search.value && current?.closest("[data-tree-item]").hidden) {
                this.search.value = "";
                this.refresh();
            }

            if (this.scrollBeforeSwap !== undefined) {
                this.list.scrollTop = this.scrollBeforeSwap;
                this.scrollBeforeSwap = undefined;
            }

            if (reveal) this.revealCurrent();
        }

        revealCurrent() {
            const current = this.list.querySelector("[aria-current='page']");
            if (!current || current.closest("[hidden]")) return;

            const row = current.getBoundingClientRect();
            const list = this.list.getBoundingClientRect();
            if (row.top < list.top) {
                this.list.scrollTop += row.top - list.top;
            } else if (row.bottom > list.bottom) {
                this.list.scrollTop += row.bottom - list.bottom;
            }
        }

        findBranches(words) {
            const visible = new Set();
            const expanded = new Set();

            for (const item of this.items) {
                if (this.ownedOnly && !item.hasAttribute("data-tree-owned")) continue;

                if (words.length) {
                    const path = normalizeSearch(item.querySelector("[data-tree-link]").getAttribute("aria-label"));
                    if (!words.every((word) => path.includes(word))) continue;
                }

                visible.add(item.dataset.treeItem);
                let parent = this.byKey.get(item.dataset.treeParent);

                while (parent && !expanded.has(parent.dataset.treeItem)) {
                    const key = parent.dataset.treeItem;
                    expanded.add(key);
                    visible.add(key);
                    parent = this.byKey.get(parent.dataset.treeParent);
                }
            }

            return { visible, expanded };
        }

        refresh() {
            this.tree.toggleAttribute("data-collapsed", this.collapsed);
            this.heading.hidden = this.collapsed;
            this.content.hidden = this.collapsed;
            this.toggle.setAttribute("aria-expanded", !this.collapsed);
            const label = this.collapsed ? this.toggle.dataset.expandLabel : this.toggle.dataset.collapseLabel;
            this.toggle.title = label;
            this.toggle.setAttribute("aria-label", label);
            this.ownedToggle.setAttribute("aria-pressed", this.ownedOnly);

            const query = normalizeSearch(this.search.value);
            const matches = query || this.ownedOnly ? this.findBranches(query ? query.split(/\s+/) : []) : null;
            const hiddenChildren = new Set();

            for (const item of this.items) {
                const key = item.dataset.treeItem;
                const expanded = matches ? matches.expanded.has(key) : (
                    this.branches[key] ?? item.hasAttribute("data-tree-initial-open")
                );
                const branch = item.querySelector("[data-tree-branch]");
                item.hidden = matches ? !matches.visible.has(key) : hiddenChildren.has(item.dataset.treeParent);

                if (branch) {
                    branch.hidden = false;
                    branch.disabled = matches !== null;
                    branch.setAttribute("aria-expanded", expanded);
                }

                if (item.hidden || !expanded) {
                    hiddenChildren.add(key);
                }
            }

            for (const group of this.tree.querySelectorAll("[data-category-group]")) {
                group.hidden = !group.querySelector("[data-tree-item]:not([hidden])");
            }

            this.tree.querySelector("[data-category-empty]").hidden = !this.items.length || !matches || matches.visible.size > 0;
        }

        save() {
            try {
                localStorage.setItem(CategoryTree.storageKey, JSON.stringify({
                    collapsed: this.collapsed, branches: this.branches, ownedOnly: this.ownedOnly,
                }));
            } catch {
                // The tree still works without persistent storage.
            }
        }

        updateLinks() {
            const filters = new URLSearchParams(window.location.search);
            filters.delete("page");
            filters.delete("posted_on");
            filters.delete("operation_category");
            filters.delete("operation");

            for (const link of this.tree.querySelectorAll("[data-tree-link]")) {
                link.search = filters.toString();
            }
        }
    }

    class FilteredSelect {
        constructor(select) {
            this.select = select;
            this.kind = select.form.elements.namedItem(select.dataset.filterKind || "");
            this.wrapper = document.createElement("div");
            this.wrapper.className = "relative min-w-0";
            this.search = document.createElement("input");
            this.search.type = "text";
            this.search.id = `${select.id}-filter`;
            this.search.className = "input input-sm w-full pr-8";
            this.search.placeholder = select.dataset.filterSelect;
            this.search.autocomplete = "off";
            this.search.spellcheck = false;
            this.search.setAttribute("role", "combobox");
            this.search.setAttribute("aria-autocomplete", "list");
            this.list = document.createElement("div");
            this.list.id = `${select.id}-choices`;
            this.list.dataset.choiceList = "";
            this.list.className = "absolute inset-x-0 top-full z-20 mt-1 max-h-56 overflow-y-auto rounded-box border border-base-content/30 bg-base-100 p-1 shadow-sm";
            this.list.setAttribute("role", "listbox");
            this.search.setAttribute("aria-controls", this.list.id);
            const arrow = document.createElement("span");
            arrow.className = "pointer-events-none absolute top-2 right-3 text-xs";
            arrow.setAttribute("aria-hidden", "true");
            arrow.textContent = "▾";

            const label = select.form.querySelector(`label[for="${CSS.escape(select.id)}"]`);
            if (label) {
                label.htmlFor = this.search.id;
            } else {
                this.search.setAttribute("aria-label", select.getAttribute("aria-label") ?? select.dataset.filterSelect);
            }

            for (const attr of ["aria-describedby", "aria-invalid"]) {
                if (select.hasAttribute(attr)) {
                    this.search.setAttribute(attr, select.getAttribute(attr));
                }
            }

            if (select.required) {
                this.search.setAttribute("aria-required", "true");
                select.required = false;
            }

            select.hidden = true;
            select.before(this.wrapper);
            this.wrapper.append(this.search, arrow, this.list, select);
            this.search.addEventListener("focus", () => {
                this.search.select();
                this.renderList("");
            });
            this.search.addEventListener("click", () => {
                if (this.list.hidden) this.renderList("");
            });
            this.search.addEventListener("input", () => this.renderList(this.search.value));
            this.search.addEventListener("change", (event) => event.stopPropagation());
            this.search.addEventListener("keydown", (event) => this.onKeydown(event));
            this.list.addEventListener("mousedown", (event) => event.preventDefault());
            this.list.addEventListener("click", (event) => {
                const choice = event.target.closest("[data-choice]");
                if (choice) this.commit(choice);
            });
            this.wrapper.addEventListener("focusout", (event) => {
                if (!this.wrapper.contains(event.relatedTarget)) this.close();
            });
            select.addEventListener("change", () => this.close());
            select.addEventListener("deneg:choices-changed", () => this.close());
            this.kind?.addEventListener("change", () => this.filterKind());
            this.filterKind();
        }

        filterKind() {
            if (this.kind) {
                for (const option of this.select.options) {
                    const wrongKind = Boolean(option.value && option.dataset.categoryKind !== this.kind.value);
                    option.disabled = wrongKind;
                    option.hidden = wrongKind;
                }
                if (this.select.selectedOptions[0]?.disabled) this.select.value = "";
            }
            this.close();
        }

        renderList(query) {
            const words = normalizeSearch(query).split(/\s+/);
            this.list.replaceChildren();

            for (const option of this.select.options) {
                const name = normalizeSearch(option.label);
                if (option.disabled || option.hidden || !words.every((word) => name.includes(word))) continue;

                const choice = document.createElement("div");
                choice.id = `${this.list.id}-${this.list.childElementCount}`;
                choice.dataset.choice = option.value;
                choice.className = "cursor-pointer wrap-anywhere rounded-field px-2 py-1.5 text-sm hover:bg-base-200 aria-selected:bg-accent";
                choice.setAttribute("role", "option");
                choice.textContent = option.label;
                this.list.append(choice);
            }

            this.choices = Array.from(this.list.children);
            if (!this.choices.length) {
                const empty = document.createElement("p");
                empty.className = "px-2 py-1.5 text-sm text-base-content/65";
                empty.textContent = this.select.dataset.filterEmpty;
                this.list.append(empty);
            }

            this.list.hidden = false;
            this.search.setAttribute("aria-expanded", "true");
            const current = this.choices.findIndex((choice) => choice.dataset.choice === this.select.value);
            this.highlight(current < 0 ? 0 : current, current > 0);
        }

        highlight(index, scroll) {
            this.active = Math.max(0, Math.min(index, this.choices.length - 1));
            for (const [position, choice] of this.choices.entries()) {
                choice.setAttribute("aria-selected", position === this.active);
            }
            const choice = this.choices[this.active];
            if (choice) {
                this.search.setAttribute("aria-activedescendant", choice.id);
                if (scroll) choice.scrollIntoView({ block: "nearest" });
            } else {
                this.search.removeAttribute("aria-activedescendant");
            }
        }

        onKeydown(event) {
            if (event.isComposing || this.list.hidden && !["ArrowDown", "ArrowUp"].includes(event.key)) return;

            if (event.key === "Escape") {
                event.preventDefault();
                this.close();
            } else if (event.key === "Enter") {
                event.preventDefault();
                const choice = this.choices[this.active];
                if (choice) this.commit(choice);
            } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
                event.preventDefault();
                if (this.list.hidden) this.renderList("");
                else this.highlight(this.active + (event.key === "ArrowDown" ? 1 : -1), true);
            }
        }

        commit(choice) {
            const previous = this.select.value;
            this.select.value = choice.dataset.choice;
            this.close();
            if (previous !== this.select.value) this.select.dispatchEvent(new Event("change", { bubbles: true }));
        }

        close() {
            this.list.hidden = true;
            this.search.setAttribute("aria-expanded", "false");
            this.search.removeAttribute("aria-activedescendant");
            this.search.disabled = this.select.disabled;
            this.search.value = this.select.value ? this.select.selectedOptions[0].label : "";
        }

        static enhance(root) {
            for (const select of root.querySelectorAll("select[data-filter-select]:not([data-filter-ready])")) {
                select.dataset.filterReady = "";
                new FilteredSelect(select);
            }
        }
    }

    class DisclosurePreference {
        constructor(key) {
            this.key = key;
        }

        load() {
            if (this.unsavedOpen !== undefined) return this.unsavedOpen;

            try {
                const saved = localStorage.getItem(this.key);
                if (saved === "true" || saved === "false") return saved === "true";
            } catch {
                // Keep the HTML default when browser storage is unavailable.
            }

            return undefined;
        }

        save(open) {
            try {
                localStorage.setItem(this.key, `${open}`);
                this.unsavedOpen = undefined;
            } catch {
                // Keep the choice across fragment updates even without storage.
                this.unsavedOpen = open;
            }
        }
    }

    class ReportTree {
        static preference = new DisclosurePreference("deneg.reportTreeOpen");

        static enhance(root) {
            for (const controls of root.querySelectorAll("[data-report-disclosure]")) {
                const branches = controls.closest("[data-report-tree]").querySelectorAll("details");
                controls.hidden = !branches.length;
                const open = this.preference.load();

                if (open !== undefined) this.setOpen(branches, open);
            }
        }

        static setOpen(branches, open) {
            for (const branch of branches) {
                branch.open = open;
            }
        }

        static toggle(event) {
            const button = event.target.closest("[data-report-open]");
            if (!button) return;

            const open = button.dataset.reportOpen === "true";
            this.setOpen(button.closest("[data-report-tree]").querySelectorAll("details"), open);
            this.preference.save(open);
        }
    }

    class OperationFilters {
        static selector = "#operation-filters";
        static preference = new DisclosurePreference("deneg.operationFiltersOpen");

        static restore(root) {
            const panel = root.matches?.(this.selector) ? root : root.querySelector(this.selector);
            if (!panel) return;

            const open = this.preference.load();
            if (open !== undefined) panel.open = open;
        }

        static rememberToggle(event) {
            const summary = event.target.closest(`${this.selector} > summary`);

            if (summary && !event.defaultPrevented) {
                // The native details toggle runs after the summary click.
                this.preference.save(!summary.parentElement.open);
            }
        }
    }

    function enhanceDisclosures(root) {
        ReportTree.enhance(root);
        OperationFilters.restore(root);
    }

    const dialog = new ActionDialog(document.querySelector("#action-dialog"));
    const tree = document.querySelector("#category-tree");
    const categoryTree = tree ? new CategoryTree(tree) : null;
    FilteredSelect.enhance(document);
    enhanceDisclosures(document);
    document.addEventListener("click", (event) => {
        ReportTree.toggle(event);
        OperationFilters.rememberToggle(event);
    });
    window.addEventListener("pageshow", ({ persisted }) => {
        if (!persisted) return;

        enhanceDisclosures(document);
        categoryTree?.restoreOwnedFilter();
    });

    const importButton = document.querySelector("[data-import-submit]");
    if (importButton) {
        importButton.disabled = false;
        importButton.form.addEventListener("submit", (event) => {
            if (event.defaultPrevented) return;
            if (importButton.disabled) {
                event.preventDefault();
                return;
            }
            importButton.disabled = true;
        });
        window.addEventListener("pageshow", (event) => {
            if (event.persisted) importButton.disabled = false;
        });
    }

    document.addEventListener("htmx:configRequest", ({ detail }) => {
        if (detail.elt.matches("[data-tree-link]")) {
            detail.path = detail.elt.getAttribute("href");
        }
    });

    document.addEventListener("htmx:afterSwap", ({ detail, target }) => {
        if (target.id === "branch-operations") categoryTree?.refreshItems(!detail.boosted);
    });

    document.addEventListener("htmx:afterSettle", ({ target }) => {
        FilteredSelect.enhance(target);
        enhanceDisclosures(target);

        if (target === dialog.content) {
            dialog.show();
        } else if (target.id === "category-results") {
            categoryTree?.updateLinks();
        }
    });
})();
