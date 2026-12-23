function findStation() {
    var name = document.getElementById('station-name').value;
    if (!name) {
        alert('Bitte Sendername eingeben');
        return;
    }

    fetch('/api/find-station?name=' + encodeURIComponent(name))
        .then(function(response) { return response.json(); })
        .then(function(data) {
            if (data.url) {
                // Feld kommt aus dem Theme-Macro input() ohne id, daher über name
                document.querySelector('input[name="url"]').value = data.url;
            } else {
                alert('Sender "' + name + '" nicht gefunden. URL manuell eingeben.');
            }
        })
        .catch(function(err) {
            alert('Fehler bei der Suche: ' + err);
        });
}

// Anfragen, die dauern: Knopf sperren, damit sie nicht doppelt losgehen
document.querySelectorAll('form[data-once]').forEach(function(form) {
    form.addEventListener('submit', function() { form.querySelector('button[type="submit"]').disabled = true; });
});
// Beim Zurückblättern kommt die Seite aus dem Speicher: Knöpfe wieder freigeben
window.addEventListener('pageshow', function() {
    document.querySelectorAll('form[data-once] button[type="submit"]').forEach(function(b) { b.disabled = false; });
});
