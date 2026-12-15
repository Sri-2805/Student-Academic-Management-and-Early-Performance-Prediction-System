(() => {
    const shell = document.querySelector(".app-shell");
    const sidebar = document.querySelector(".sidebar");
    const toggle = document.querySelector("[data-sidebar-toggle]");
    const backdrop = document.querySelector(".mobile-sidebar-backdrop");

    const closeMobileSidebar = () => {
        sidebar?.classList.remove("is-open");
        backdrop?.classList.remove("is-visible");
        toggle?.setAttribute("aria-expanded", "false");
    };

    toggle?.addEventListener("click", () => {
        if (window.matchMedia("(max-width: 760px)").matches) {
            const isOpen = sidebar?.classList.toggle("is-open") ?? false;
            backdrop?.classList.toggle("is-visible", isOpen);
            toggle.setAttribute("aria-expanded", String(isOpen));
            return;
        }

        const isCollapsed = shell?.classList.toggle("sidebar-collapsed") ?? false;
        toggle.setAttribute("aria-expanded", String(!isCollapsed));
        toggle.setAttribute(
            "aria-label",
            isCollapsed ? "Expand navigation" : "Collapse navigation"
        );
    });

    backdrop?.addEventListener("click", closeMobileSidebar);
    document.addEventListener("keydown", (event) => {
        if (event.key === "Escape") {
            closeMobileSidebar();
        }
    });

    document.querySelectorAll("[data-password-toggle]").forEach((button) => {
        button.addEventListener("click", () => {
            const input = document.getElementById(button.dataset.passwordToggle);
            if (!input) {
                return;
            }

            const reveal = input.type === "password";
            input.type = reveal ? "text" : "password";
            button.setAttribute("aria-pressed", String(reveal));
            button.setAttribute(
                "aria-label",
                reveal ? "Hide password" : "Show password"
            );
        });
    });

    document.querySelectorAll("canvas[data-chart]").forEach((canvas) => {
        if (!window.Chart) {
            const fallback = canvas.parentElement?.querySelector(".chart-fallback");
            if (fallback) {
                fallback.hidden = false;
                fallback.style.display = "block";
            }
            return;
        }

        const labels = JSON.parse(canvas.dataset.chartLabels || "[]");
        const values = JSON.parse(canvas.dataset.chartValues || "[]");
        const type = canvas.dataset.chart;
        const colors = ["#4f46e5", "#06b6d4", "#16a34a", "#f59e0b", "#818cf8"];

        new window.Chart(canvas, {
            type,
            data: {
                labels,
                datasets: [{
                    label: canvas.dataset.chartLabel || "Value",
                    data: values,
                    backgroundColor: type === "line"
                        ? "rgb(79 70 229 / 12%)"
                        : colors,
                    borderColor: type === "line" ? "#4f46e5" : "#ffffff",
                    borderWidth: type === "line" ? 2 : 1,
                    borderRadius: type === "bar" ? 7 : 0,
                    fill: type === "line",
                    tension: 0.35,
                    pointRadius: type === "line" ? 3 : 0,
                }],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: {
                    legend: {
                        display: type === "doughnut",
                        position: "bottom",
                        labels: { usePointStyle: true, boxWidth: 8 },
                    },
                },
                scales: type === "doughnut" ? {} : {
                    x: {
                        grid: { display: false },
                        ticks: { color: "#64748b", font: { size: 10 } },
                    },
                    y: {
                        beginAtZero: true,
                        suggestedMax: 100,
                        grid: { color: "#eef2f7" },
                        ticks: { color: "#64748b", font: { size: 10 } },
                    },
                },
            },
        });
    });
})();
