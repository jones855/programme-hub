document.addEventListener("DOMContentLoaded", () => {
  const form = document.querySelector("form[data-conditional]");
  if (form) {
    const sync = () => document.querySelectorAll("[data-if]").forEach(d => {
      const values = [...form.elements].filter(e => e.name === d.dataset.if && (!["radio", "checkbox"].includes(e.type) || e.checked)).map(e => e.value);
      d.hidden = !values.includes(d.dataset.val);
    });
    form.addEventListener("change", sync);
    sync();
  }
  const total = document.getElementById("total");
  if (total) {
    const add = () => { total.textContent = [...document.querySelectorAll("input[type=number]")].reduce((s, e) => s + (+e.value || 0), 0); };
    document.addEventListener("input", add);
    add();
  }
  document.querySelectorAll("[data-selectall]").forEach(box => box.addEventListener("click",
    () => document.querySelectorAll("[name=ids]").forEach(c => { c.checked = box.checked; })));
});
