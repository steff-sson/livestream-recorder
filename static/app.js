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
