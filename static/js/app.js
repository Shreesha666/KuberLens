/**
 * Client-Side Application Script
 * Manages HTMX navigation events, progress bar, active sidebar highlighting,
 * and browser history restoration.
 */

// Configure HTMX for live financial intelligence platform
if (window.htmx) {
    // Disable dead DOM snapshot cache for financial platform so Back/Forward buttons
    // always fetch fresh live partials and cleanly execute view scripts.
    htmx.config.historyCacheSize = 0;
    htmx.config.refreshOnHistoryMiss = false;
    htmx.config.historyRestoreAsHxRequest = true;
}

document.addEventListener("DOMContentLoaded", function () {
    // Ensure config is set
    if (window.htmx) {
        htmx.config.historyCacheSize = 0;
        htmx.config.refreshOnHistoryMiss = false;
        htmx.config.historyRestoreAsHxRequest = true;
    }

    // Ensure main content container is always marked as the HTMX history element
    // so history restorations never overwrite the persistent body, header, or sidebar.
    const mainContent = document.getElementById("main-content");
    if (mainContent && !mainContent.hasAttribute("hx-history-elt")) {
        mainContent.setAttribute("hx-history-elt", "");
    }

    // 1. Sidebar Active State Updater
    function updateActiveSidebar(currentPath) {
        if (!currentPath) currentPath = window.location.pathname;
        const navLinks = document.querySelectorAll("#sidebar .sidebar-nav .nav-link");
        
        navLinks.forEach((link) => {
            const href = link.getAttribute("hx-get") || link.getAttribute("href");
            if (!href) return;

            // Strict match for dashboard root, startsWith match for submodules
            const isMatch = (href === "/" || href === "/dashboard/")
                ? (currentPath === "/" || currentPath === "/dashboard/")
                : (currentPath.startsWith(href));

            if (isMatch) {
                link.classList.add("active");
            } else {
                link.classList.remove("active");
            }
        });
    }

    // Initialize on page load
    updateActiveSidebar();

    // 2. High-Performance Fail-Safe Progress Bar
    const progressBar = document.getElementById("htmx-progress-bar");
    let progressSafetyTimer = null;

    function isPollingRequest(event) {
        const elt = event?.detail?.elt;
        const path = event?.detail?.pathInfo?.requestPath || "";
        const xhrUrl = event?.detail?.xhr?.responseURL || "";
        const trigger = elt?.getAttribute?.("hx-trigger") || "";
        const isSilent = Boolean(
            elt?.hasAttribute?.("data-silent-refresh") ||
            elt?.closest?.("[data-silent-refresh]")
        );
        return (
            trigger.includes("every") ||
            isSilent ||
            path.includes("refresh=15s") ||
            xhrUrl.includes("refresh=15s") ||
            path.includes("/quote/") ||
            xhrUrl.includes("/quote/")
        );
    }

    function startProgressBar() {
        if (!progressBar) return;
        clearTimeout(progressSafetyTimer);
        progressBar.style.opacity = "1";
        progressBar.style.width = "45%";

        setTimeout(() => {
            if (progressBar && progressBar.style.opacity === "1") {
                progressBar.style.width = "75%";
            }
        }, 150);

        // Safety fallback: Never leave progress bar stuck on screen for > 4 seconds
        progressSafetyTimer = setTimeout(() => {
            finishProgressBar();
        }, 4000);
    }

    function finishProgressBar() {
        if (!progressBar) return;
        clearTimeout(progressSafetyTimer);
        progressBar.style.width = "100%";
        setTimeout(() => {
            if (progressBar) {
                progressBar.style.opacity = "0";
                setTimeout(() => {
                    if (progressBar) progressBar.style.width = "0%";
                }, 200);
            }
        }, 150);
    }

    function cancelProgressBar() {
        if (!progressBar) return;
        clearTimeout(progressSafetyTimer);
        progressBar.style.opacity = "0";
        progressBar.style.width = "0%";
    }

    document.addEventListener("htmx:configRequest", function (event) {
        // Skip progress bar animation for background polling / periodic sync
        if (isPollingRequest(event)) {
            return;
        }
        startProgressBar();
    });

    document.addEventListener("htmx:afterRequest", function (event) {
        if (isPollingRequest(event)) {
            return;
        }
        finishProgressBar();
    });

    // Update sidebar after dynamic content swap
    document.addEventListener("htmx:afterOnLoad", function (event) {
        if (event.detail.target && event.detail.target.id === "main-content") {
            updateActiveSidebar(window.location.pathname);
            // Close mobile sidebar if open
            const sidebar = document.getElementById("sidebar");
            if (sidebar && sidebar.classList.contains("show")) {
                sidebar.classList.remove("show");
            }
        }
    });

    // Reset progress bar on history back/forward, errors, or aborted requests
    document.addEventListener("htmx:historyRestore", function () {
        cancelProgressBar();
        updateActiveSidebar(window.location.pathname);
        if (window.initKpiCounters) {
            window.initKpiCounters(document, "counter");
        }
    });

    // Guard history element targeting on history restores
    document.addEventListener("htmx:historyCacheMissLoad", function (event) {
        if (event.detail) {
            // Strictly guard: ensure history swap target is #main-content, never document.body
            if (event.detail.historyElt === document.body || !event.detail.historyElt) {
                const main = document.getElementById("main-content");
                if (main) {
                    event.detail.historyElt = main;
                }
            }
            // If the server returned a full HTML document (e.g. auth redirect), do a clean page reload
            if (typeof event.detail.response === "string") {
                const trimmed = event.detail.response.trim();
                if (trimmed.startsWith("<!DOCTYPE") || trimmed.startsWith("<html")) {
                    window.location.reload();
                }
            }
        }
    });

    document.addEventListener("htmx:historyCacheHit", function (event) {
        if (event.detail && (event.detail.historyElt === document.body || !event.detail.historyElt)) {
            const main = document.getElementById("main-content");
            if (main) {
                event.detail.historyElt = main;
            }
        }
    });

    window.addEventListener("popstate", function () {
        cancelProgressBar();
    });

    document.addEventListener("htmx:sendError", function () {
        cancelProgressBar();
    });

    document.addEventListener("htmx:abort", function () {
        cancelProgressBar();
    });

    document.addEventListener("htmx:timeout", function () {
        cancelProgressBar();
    });

    // Handle HTMX Response Errors Gracefully
    document.addEventListener("htmx:responseError", function (event) {
        cancelProgressBar();
        if (isPollingRequest(event)) {
            return; // Silent failover for background sync blips
        }
        const status = event.detail.xhr.status;
        showToast("Error", `Request failed with HTTP status ${status}. Please try again.`, "danger");
    });

    // 3. Mobile Sidebar Toggle
    const mobileToggle = document.getElementById("mobile-sidebar-toggle");
    if (mobileToggle) {
        mobileToggle.addEventListener("click", function () {
            const sidebar = document.getElementById("sidebar");
            if (sidebar) {
                sidebar.classList.toggle("show");
            }
        });
    }

    // 4. Accessible SweetAlert2 Toast Notification Engine
    function getToastThemeConfig() {
        const isDark = document.documentElement.getAttribute("data-bs-theme") === "dark";
        return {
            background: isDark ? "rgba(15, 23, 42, 0.96)" : "#ffffff",
            color: isDark ? "#f8fafc" : "#1e293b",
            customClass: {
                popup: "kuberlens-swal-toast"
            }
        };
    }

    function createSwalToastInstance() {
        if (typeof Swal === "undefined") return null;
        return Swal.mixin({
            toast: true,
            position: "top-end",
            showConfirmButton: false,
            timer: 4000,
            timerProgressBar: true,
            didOpen: (toast) => {
                toast.onmouseenter = Swal.stopTimer;
                toast.onmouseleave = Swal.resumeTimer;
            }
        });
    }

    let kuberSwalToast = createSwalToastInstance();

    window.showToast = function (title, message, variant = "info") {
        if (!kuberSwalToast && typeof Swal !== "undefined") {
            kuberSwalToast = createSwalToastInstance();
        }

        // Map variant string to SweetAlert2 standard icons: 'success', 'error', 'warning', 'info'
        let icon = "info";
        const v = (variant || "info").toLowerCase();
        if (v === "danger" || v === "error") icon = "error";
        else if (v === "success") icon = "success";
        else if (v === "warning") icon = "warning";
        else if (v === "info" || v === "primary" || v === "secondary") icon = "info";

        if (kuberSwalToast) {
            const themeCfg = getToastThemeConfig();
            kuberSwalToast.fire({
                icon: icon,
                title: title || undefined,
                html: message,
                background: themeCfg.background,
                color: themeCfg.color,
                customClass: themeCfg.customClass
            });
        } else {
            // DOM Toast Fallback
            const container = document.getElementById("toast-container");
            if (!container) return;

            const toast = document.createElement("div");
            toast.className = `toast align-items-center text-bg-${variant} border-0 show mb-2`;
            toast.setAttribute("role", "alert");
            toast.setAttribute("aria-live", "assertive");
            toast.setAttribute("aria-atomic", "true");
            toast.innerHTML = `
                <div class="d-flex">
                    <div class="toast-body">
                        <strong>${title || 'Notification'}:</strong> ${message}
                    </div>
                    <button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast" aria-label="Close"></button>
                </div>
            `;
            container.appendChild(toast);
            setTimeout(() => {
                toast.remove();
            }, 4000);
        }
    };

    // Process Django Messages Bridge (Initial Load & HTMX Swaps)
    function processDjangoMessages(rootElement = document) {
        if (!rootElement) return;
        const messageNodes = rootElement.querySelectorAll("[data-django-message]");
        messageNodes.forEach((node, index) => {
            const message = node.getAttribute("data-django-message") || node.innerText.trim();
            const tags = (node.getAttribute("data-tags") || "info").toLowerCase();
            if (message) {
                let variant = "info";
                let title = "";
                if (tags.includes("success")) {
                    variant = "success";
                    title = "Success";
                } else if (tags.includes("error") || tags.includes("danger")) {
                    variant = "error";
                    title = "Error";
                } else if (tags.includes("warning")) {
                    variant = "warning";
                    title = "Notice";
                } else {
                    variant = "info";
                    title = "Information";
                }

                // Stagger sequential toasts by 200ms
                setTimeout(() => {
                    window.showToast(title, message, variant);
                }, index * 200);
            }
            node.remove();
        });
    }

    // Process on initial page render
    processDjangoMessages(document);

    // Process on HTMX content swaps
    document.addEventListener("htmx:afterOnLoad", function (event) {
        const target = event.detail?.target || document;
        processDjangoMessages(target);
    });

    // Inspect HX-Trigger response headers for programmatic toasts
    document.addEventListener("htmx:afterRequest", function (event) {
        const triggerHeader = event.detail?.xhr?.getResponseHeader("HX-Trigger");
        if (triggerHeader) {
            try {
                const parsed = JSON.parse(triggerHeader);
                if (parsed.showToast) {
                    const { title, message, variant } = parsed.showToast;
                    window.showToast(title, message, variant);
                }
            } catch (e) {
                // Non-JSON HX-Trigger header, ignore
            }
        }
    });

    // 5. Close Search Results Dropdowns on Click Outside or Escape
    document.addEventListener("click", function (event) {
        document.querySelectorAll(".search-results-dropdown, #search-results, #ai-search-results").forEach(function (dropdown) {
            const container = dropdown.closest(".header-search-box, .position-relative") || dropdown.parentElement;
            if (container && !container.contains(event.target)) {
                dropdown.innerHTML = "";
            }
        });
    });

    document.addEventListener("keydown", function (event) {
        if (event.key === "Escape") {
            document.querySelectorAll(".search-results-dropdown, #search-results, #ai-search-results").forEach(function (dropdown) {
                dropdown.innerHTML = "";
            });
        }
    });

    // 6. Precision Live Refresh Countdown Engine (Lockstep with HTMX 15s Poller)
    let refreshCountdownTimer = null;
    let cycleStartTimestamp = performance.now();
    let isSyncing = false;
    const REFRESH_CYCLE_MS = 15000;

    function resetCountdownCycle() {
        cycleStartTimestamp = performance.now();
        isSyncing = false;
        renderCountdownFrame();
    }

    function renderCountdownFrame() {
        const badges = document.querySelectorAll("[data-refresh-countdown]");
        if (!badges.length) return;

        let displayText = "";
        if (isSyncing) {
            displayText = "Syncing...";
        } else {
            const elapsed = performance.now() - cycleStartTimestamp;
            const remainingMs = Math.max(0, REFRESH_CYCLE_MS - elapsed);
            const remainingSec = Math.ceil(remainingMs / 1000);
            displayText = (remainingSec > 0) ? (remainingSec + "s") : "Syncing...";
        }

        badges.forEach(function (badge) {
            badge.textContent = displayText;
        });
    }

    function startPrecisionCountdown() {
        if (refreshCountdownTimer) {
            clearInterval(refreshCountdownTimer);
        }
        resetCountdownCycle();

        // 250ms check loop ensures zero timer drift and millisecond-accurate display transitions
        refreshCountdownTimer = setInterval(function () {
            const badges = document.querySelectorAll("[data-refresh-countdown]");
            if (!badges.length) {
                return;
            }
            renderCountdownFrame();
        }, 250);
    }

    // Initialize countdown
    startPrecisionCountdown();

    // When HTMX initiates the 15-second background request, mark syncing immediately
    document.addEventListener("htmx:beforeRequest", function (evt) {
        const path = evt.detail?.pathInfo?.requestPath || "";
        const trigger = evt.detail?.elt?.getAttribute?.("hx-trigger") || "";
        if (path.includes("refresh=15s") || trigger.includes("every 15s")) {
            isSyncing = true;
            renderCountdownFrame();
        }
    });

    // When HTMX finishes swapping and settles the DOM, lock the new 15s cycle timestamp
    document.addEventListener("htmx:afterSettle", function () {
        resetCountdownCycle();
    });

    // Render immediately whenever new DOM elements are loaded or swapped by HTMX
    document.addEventListener("htmx:load", function () {
        renderCountdownFrame();
    });
});

