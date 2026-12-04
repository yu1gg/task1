document.addEventListener("DOMContentLoaded", () => {
  const jobResults = document.querySelector(".job-results-list");
  const selectedJob = jobResults?.querySelector(".job-result-link[aria-current]");
  if (selectedJob) {
    const listBounds = jobResults.getBoundingClientRect();
    const itemBounds = selectedJob.getBoundingClientRect();
    if (itemBounds.top < listBounds.top) {
      jobResults.scrollTop += itemBounds.top - listBounds.top;
    } else if (itemBounds.bottom > listBounds.bottom) {
      jobResults.scrollTop += itemBounds.bottom - listBounds.bottom;
    }
  }

  document.querySelectorAll("[data-add-skill-row]").forEach((button) => {
    button.addEventListener("click", () => {
      const tbody = document.querySelector("#skill-rows");
      if (!tbody) return;
      const row = tbody.querySelector("tr.skill-row");
      if (!row) return;
      const clone = row.cloneNode(true);
      clone.querySelectorAll("input, select").forEach((input) => {
        if (input.tagName === "SELECT") {
          if (input.name === "skill_level") {
            input.value = "3";
          } else if (input.name === "skill_importance") {
            input.value = "nice";
          } else {
            input.selectedIndex = 0;
          }
        } else {
          input.value = "";
        }
      });
      tbody.appendChild(clone);
    });
  });
});
