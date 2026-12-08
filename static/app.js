// Potwierdzenia akcji (zastępuje inline onclick, który blokuje Content-Security-Policy).
// Użycie: <button data-confirm="Na pewno?">.
document.addEventListener("submit", function (event) {
  var button = event.submitter;
  var message = button && button.getAttribute("data-confirm");
  if (message && !window.confirm(message)) {
    event.preventDefault();
  }
});
