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
      const weight = Number(criterion.dataset.weight);
      const breakdown = criterion.querySelector("[data-points]");
      if (choice) {
        const earned = Number(choice.value) * weight;
        breakdown.textContent = `${choice.value} × ${weight} = ${earned} ${earned === 1 ? "point" : "points"}`;
        points += earned;
        selected += 1;
      } else {
        breakdown.textContent = "";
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
