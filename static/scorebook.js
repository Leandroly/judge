const scoreForm = document.querySelector("[data-score-form]");
if (scoreForm) {
  const criteria = [...scoreForm.querySelectorAll("fieldset[data-weight]")];
  const total = scoreForm.querySelector("[data-total]");
  const title = scoreForm.querySelector("[data-total-title]");
  function updateTotal() {
    let points = 0;
    let selected = 0;
    for (const criterion of criteria) {
      const choice = criterion.querySelector("input:checked");
      if (choice) {
        points += Number(choice.value) * Number(criterion.dataset.weight);
        selected += 1;
      }
    }
    total.textContent = selected ? points : "—";
    title.textContent = selected > 0 && selected < criteria.length
      ? `Subtotal · ${selected}/${criteria.length} scored` : "Weighted total";
  }
  scoreForm.addEventListener("change", updateTotal);
  document.querySelector(".lineup-list").addEventListener("click", (event) => {
    const link = event.target.closest("a");
    const hasEdits = [...scoreForm.querySelectorAll("input[type=radio]")]
      .some(input => input.checked !== input.defaultChecked);
    if (link && hasEdits && !window.confirm("Leave this team and discard your unsaved changes?")) {
      event.preventDefault();
    }
  });
  window.addEventListener("pageshow", updateTotal);
  updateTotal();
}

const lineup = document.querySelector(".lineup");
if (lineup && window.matchMedia("(max-width: 46rem)").matches) {
  lineup.open = false;
}
