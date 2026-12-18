const suggestionTimers = {};
const suggestionRequests = {};

function hideSuggestions(inputId) {
    const box = document.getElementById(inputId + "-suggestions");

    clearTimeout(suggestionTimers[inputId]);
    suggestionRequests[inputId]?.abort();

    box.replaceChildren();
    box.style.display = "none";
}

async function getVillageSuggestions(inputId, suggestionsId) {
    const input = document.getElementById(inputId);
    const box = document.getElementById(suggestionsId);
    const query = input.value.trim();

    suggestionRequests[inputId]?.abort();

    if (!query) {
        hideSuggestions(inputId);
        return;
    }

    const controller = new AbortController();
    suggestionRequests[inputId] = controller;

    try {
        const response = await fetch(
            `/api/villages?q=${encodeURIComponent(query)}`,
            { signal: controller.signal }
        );

        if (!response.ok) {
            throw new Error("Village search failed");
        }

        const villages = await response.json();

        if (controller.signal.aborted ||
            input.value.trim() !== query) {
            return;
        }

        box.replaceChildren();

        if (!Array.isArray(villages) || !villages.length) {
            box.style.display = "none";
            return;
        }

        villages.forEach(village => {
            const item = document.createElement("div");

            item.className = "suggestion-item";
            item.textContent = village;
            item.tabIndex = 0;

            function selectVillage() {
                input.value = village;
                hideSuggestions(inputId);
            }

            item.addEventListener("click", selectVillage);

            item.addEventListener("keydown", event => {
                if (event.key === "Enter") {
                    selectVillage();
                }
            });

            box.appendChild(item);
        });

        box.style.display = "block";

    } catch (error) {
        if (error.name !== "AbortError") {
            box.style.display = "none";
            console.error(error);
        }
    }
}

function swapVillages() {
    const from = document.getElementById("from");
    const to = document.getElementById("to");

    [from.value, to.value] = [to.value, from.value];

    hideSuggestions("from");
    hideSuggestions("to");
}

async function searchBuses() {
    const from = document.getElementById("from").value.trim();
    const to = document.getElementById("to").value.trim();
    const results = document.getElementById("bus-results");
    const button = document.querySelector(".search-btn");

    hideSuggestions("from");
    hideSuggestions("to");

    if (!from || !to) {
        results.textContent = "Please enter both villages.";
        return;
    }

    if (from.toLowerCase() === to.toLowerCase()) {
        results.textContent = "Please select two different villages.";
        return;
    }

    if (button?.disabled) {
        return;
    }

    results.textContent = "Searching for bus services...";

    if (button) {
        button.disabled = true;
        button.textContent = "Searching...";
    }

    try {
        const response = await fetch(
            `/api/search?from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}`
        );

        const data = await response.json();

        if (!response.ok) {
            results.textContent = data.error || "Search failed.";
            return;
        }

        results.replaceChildren();

        if (!Array.isArray(data) || !data.length) {
            results.textContent =
                "No planned routes found for these villages.";
            return;
        }

        data.forEach(route => {
            const card = document.createElement("article");
            card.className = "bus-card";

            const title = document.createElement("h3");

            title.textContent =
                "\u{1F68C} " +
                route.starting_village +
                " \u2192 " +
                route.destination_village;

            const status = document.createElement("p");
            status.textContent = "Route status: " + route.status;

            const note = document.createElement("p");
            note.textContent =
                "Sign in as a passenger to view available schedules and journey updates.";

            const link = document.createElement("a");
            link.href = "/login/passenger";
            link.textContent = "Passenger login";

            card.append(title, status, note, link);
            results.appendChild(card);
        });

    } catch (error) {
        results.textContent =
            "Unable to connect. Please try again.";

    } finally {
        if (button) {
            button.disabled = false;
            button.textContent = "Search Buses";
        }
    }
}

document.addEventListener("DOMContentLoaded", () => {
    ["from", "to"].forEach(inputId => {
        const input = document.getElementById(inputId);

        if (!input) {
            return;
        }

        input.addEventListener("input", () => {
            hideSuggestions(inputId);

            suggestionTimers[inputId] = setTimeout(() => {
                getVillageSuggestions(
                    inputId,
                    inputId + "-suggestions"
                );
            }, 300);
        });

        input.addEventListener("keydown", event => {
            if (event.key === "Enter") {
                searchBuses();
            }

            if (event.key === "Escape") {
                hideSuggestions(inputId);
            }
        });
    });

    document.addEventListener("click", event => {
        if (!event.target.closest(".search-field")) {
            ["from", "to"].forEach(id => {
                if (document.getElementById(id)) {
                    hideSuggestions(id);
                }
            });
        }
    });
});
