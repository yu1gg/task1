document.addEventListener("DOMContentLoaded", () => {
  const form = document.querySelector("[data-profile-form]");
  const rows = form.querySelector("[data-profile-skill-rows]");
  const template = form.querySelector("[data-profile-skill-template]");
  const add = form.querySelector("[data-profile-add-skill]");
  const submit = form.querySelector("[data-profile-submit]");
  const maxRows = Number(rows.dataset.maxRows);
  const updateRowLimit = () => {
    add.disabled = rows.children.length >= maxRows;
  };

  add.addEventListener("click", () => {
    if (rows.children.length >= maxRows) return;
    const row = template.content.cloneNode(true);
    const input = row.querySelector("input");
    rows.append(row);
    updateRowLimit();
    input.focus();
  });

  rows.addEventListener("click", (event) => {
    const remove = event.target.closest("[data-profile-remove-skill]");
    if (!remove) return;
    const row = remove.closest("[data-profile-skill-row]");
    const next = row.nextElementSibling || row.previousElementSibling;
    row.remove();
    updateRowLimit();
    (next?.querySelector("input") || add).focus();
  });

  const saveLabel = submit.textContent;
  form.addEventListener("submit", (event) => {
    if (submit.disabled) {
      event.preventDefault();
      return;
    }
    submit.disabled = true;
    submit.textContent = "保存中…";
  });
  window.addEventListener("pageshow", (event) => {
    if (!event.persisted) return;
    submit.disabled = false;
    submit.textContent = saveLabel;
  });

  updateRowLimit();
  const invalid = form.querySelector("[data-profile-invalid]");
  if (invalid) {
    invalid.scrollIntoView({block: "center"});
    invalid.focus({preventScroll: true});
  }

  const toast = document.querySelector("[data-profile-saved]");
  if (toast && window.bootstrap) {
    window.scrollTo(0, 0);
    bootstrap.Toast.getOrCreateInstance(toast).show();
  }
});
