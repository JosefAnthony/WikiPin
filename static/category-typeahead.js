(function () {
  function translate(text, variables) {
    if (typeof window.t === "function") return window.t(text, variables);
    if (!variables) return text;
    return text.replace(/\{(\w+)\}/g, (match, key) =>
      Object.prototype.hasOwnProperty.call(variables, key) ? String(variables[key]) : match
    );
  }

  function escapeHtml(value) {
    return String(value ?? "").replace(/[&<>"']/g, (character) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#039;"
    }[character]));
  }

  async function fetchCommonsCategories(query) {
    const response = await fetch(
      "/api/commons/categories/search?" + new URLSearchParams({ q: query }).toString()
    );
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.error) {
      throw new Error(
        data.error ||
          translate("Could not search Commons categories: {error}", {
            error: response.status || query
          })
      );
    }
    const rows = Array.isArray(data.results) ? data.results : [];
    return rows
      .map((item) => {
        if (typeof item === "string") return item;
        if (!item || typeof item !== "object") return "";
        return item.name || item.title || item.label || "";
      })
      .map((name) => String(name).replace(/^Category\s*:\s*/i, "").trim())
      .filter(Boolean);
  }

  function initCategoryTypeahead(root) {
    if (!root || root.dataset.commonsCategoryReady === "1") return;
    const input = root.querySelector("input");
    const menu = root.querySelector(".typeahead-menu");
    if (!input || !menu) return;
    root.dataset.commonsCategoryReady = "1";

    let searchTimer = null;
    let requestId = 0;
    let items = [];
    let activeIndex = -1;
    let selecting = false;

    input.setAttribute("role", "combobox");
    input.setAttribute("aria-autocomplete", "list");
    input.setAttribute("aria-expanded", "false");
    input.setAttribute("autocomplete", "off");
    if (menu.id) input.setAttribute("aria-controls", menu.id);
    input.setAttribute("aria-haspopup", "listbox");

    function hide() {
      clearTimeout(searchTimer);
      requestId += 1;
      items = [];
      activeIndex = -1;
      menu.hidden = true;
      menu.innerHTML = "";
      input.setAttribute("aria-expanded", "false");
      input.removeAttribute("aria-activedescendant");
    }

    function setActive(index) {
      const buttons = Array.from(menu.querySelectorAll(".typeahead-item[data-index]"));
      if (!buttons.length) return;
      activeIndex = (index + buttons.length) % buttons.length;
      buttons.forEach((button, position) => {
        const isActive = position === activeIndex;
        button.classList.toggle("active", isActive);
        button.setAttribute("aria-selected", isActive ? "true" : "false");
      });
      buttons[activeIndex].scrollIntoView({ block: "nearest" });
    }

    function selectCategory(name) {
      selecting = true;
      clearTimeout(searchTimer);
      input.value = name;
      hide();
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.dispatchEvent(new Event("change", { bubbles: true }));
      selecting = false;
    }

    function renderSuggestions(results) {
      items = results;
      activeIndex = -1;
      if (!items.length) {
        menu.innerHTML =
          '<div class="typeahead-empty">' +
          escapeHtml(translate("No matching Commons categories found.")) +
          "</div>";
      } else {
        menu.innerHTML = items.map((name, index) => `
          <button type="button" class="typeahead-item" role="option" aria-selected="false" data-index="${index}">
            <span class="typeahead-item-top">
              <span class="typeahead-item-title">${escapeHtml(name)}</span>
            </span>
          </button>
        `).join("");
      }
      menu.hidden = false;
      input.setAttribute("aria-expanded", "true");
    }

    async function loadSuggestions(query) {
      const currentRequest = ++requestId;
      menu.hidden = false;
      menu.innerHTML =
        '<div class="typeahead-empty">' +
        escapeHtml(translate("Searching Commons categories.")) +
        "</div>";
      input.setAttribute("aria-expanded", "true");
      try {
        const results = await fetchCommonsCategories(query);
        if (currentRequest !== requestId) return;
        renderSuggestions(results);
      } catch (error) {
        if (currentRequest !== requestId) return;
        menu.hidden = false;
        menu.innerHTML =
          '<div class="typeahead-empty">' +
          escapeHtml(translate("Could not search Commons categories: {error}", {
            error: error.message || translate("Unknown error")
          })) +
          "</div>";
        input.setAttribute("aria-expanded", "true");
      }
    }

    function scheduleSuggestions(query) {
      clearTimeout(searchTimer);
      if (query.length < 2) {
        hide();
        return;
      }
      searchTimer = setTimeout(() => loadSuggestions(query), 250);
    }

    input.addEventListener("input", () => {
      if (selecting) return;
      scheduleSuggestions(input.value.trim());
    });

    input.addEventListener("focus", () => {
      if (selecting) return;
      const query = input.value.trim();
      if (query.length >= 2) scheduleSuggestions(query);
    });

    input.addEventListener("keydown", (event) => {
      if (menu.hidden) return;
      if (event.key === "ArrowDown") {
        event.preventDefault();
        setActive(activeIndex + 1);
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        setActive(activeIndex - 1);
      } else if (event.key === "Enter" && activeIndex >= 0 && items[activeIndex]) {
        event.preventDefault();
        selectCategory(items[activeIndex]);
      } else if (event.key === "Escape") {
        event.preventDefault();
        hide();
      }
    });

    input.addEventListener("blur", () => {
      setTimeout(() => {
        if (!root.contains(document.activeElement)) hide();
      }, 120);
    });

    menu.addEventListener("mousedown", (event) => {
      event.preventDefault();
    });

    menu.addEventListener("click", (event) => {
      const button = event.target.closest(".typeahead-item[data-index]");
      if (!button) return;
      const name = items[Number(button.dataset.index)];
      if (name) selectCategory(name);
    });

    document.addEventListener("click", (event) => {
      if (!root.contains(event.target)) hide();
    });
  }

  window.initCommonsCategoryTypeahead = initCategoryTypeahead;

  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("[data-commons-category]").forEach((root) => {
      initCategoryTypeahead(root);
    });
  });
})();
