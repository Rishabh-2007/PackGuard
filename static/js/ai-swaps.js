(() => {
  document.querySelectorAll("[data-ai-swaps-button]").forEach((button) => {
    button.addEventListener("click", async () => {
      const panel = button.closest("[data-ai-swaps-panel]");
      if (!panel) return;
      const status = panel.querySelector("[data-ai-swaps-status]");
      const results = panel.querySelector("[data-ai-swaps-results]");
      const originalLabel = button.textContent;

      button.disabled = true;
      button.textContent = "Finding swaps...";
      if (status) status.textContent = "Comparing this product with healthier alternatives...";
      if (results) results.replaceChildren();

      try {
        const response = await fetch(
          `/api/ai-swaps/${encodeURIComponent(button.dataset.barcode)}`,
          { headers: { Accept: "application/json" } }
        );
        const data = await response.json();
        if (!response.ok || !data.success || !Array.isArray(data.swaps)) {
          throw new Error(data.error || `Swap request failed (${response.status}).`);
        }

        if (status) {
          status.textContent = data.notice || (data.source === "curated"
            ? "Showing curated swaps for this product category."
            : "AI suggestions tailored to this product.");
        }
        if (results) {
          data.swaps.forEach((swap) => {
            const card = document.createElement("li");
            card.className = "card";

            const heading = document.createElement("div");
            heading.className = "row-between";
            const name = document.createElement("strong");
            name.textContent = swap.name;
            const category = document.createElement("span");
            category.className = "badge";
            category.textContent = swap.category;
            heading.append(name, category);

            const reason = document.createElement("p");
            reason.className = "muted";
            reason.textContent = swap.why_healthier;
            const comparison = document.createElement("p");
            comparison.textContent = swap.comparison_note;
            card.append(heading, reason, comparison);
            results.append(card);
          });
        }
      } catch (error) {
        console.error("Product-specific swaps request failed.", error);
        if (status) status.textContent = `Could not load swaps: ${error.message}`;
      } finally {
        button.disabled = false;
        button.textContent = originalLabel;
      }
    });
  });

  const categoryFilter = document.getElementById("swap-category-filter");
  if (categoryFilter) {
    categoryFilter.addEventListener("change", () => {
      const selectedCategory = categoryFilter.value;
      document.querySelectorAll("[data-swap-category]").forEach((item) => {
        item.style.display = !selectedCategory || item.dataset.swapCategory === selectedCategory
          ? ""
          : "none";
      });
    });
  }
})();
