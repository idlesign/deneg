(() => {
    "use strict";

    const region = document.querySelector("#status-toasts");
    if (!region) return;

    const duration = 3000;
    const hoverAvailable = window.matchMedia("(any-hover: hover)");

    function startToast(toast) {
        let remaining = duration;
        let startedAt;
        let timer = null;

        function resume() {
            if (timer !== null) return;
            startedAt = performance.now();
            timer = window.setTimeout(() => toast.remove(), remaining);
        }

        toast.addEventListener("pointerenter", (event) => {
            if (event.pointerType === "touch" || timer === null) return;
            window.clearTimeout(timer);
            timer = null;
            remaining = Math.max(0, remaining - (performance.now() - startedAt));
        });
        toast.addEventListener("pointerleave", (event) => {
            if (event.pointerType !== "touch") resume();
        });

        if (!hoverAvailable.matches || !toast.matches(":hover")) resume();
    }

    region.querySelectorAll("[data-status-toast]").forEach(startToast);
    new MutationObserver((mutations) => {
        for (const mutation of mutations) {
            for (const node of mutation.addedNodes) {
                if (node instanceof HTMLElement && node.matches("[data-status-toast]")) startToast(node);
            }
        }
    }).observe(region, { childList: true });
})();
