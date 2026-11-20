// Cuenta regresiva de los carteles «Se busca».
// Cada elemento con data-hasta muestra DD:HH:MM:SS y achica su barra (data-barra) hasta el vencimiento.
(function () {
    var relojes = document.querySelectorAll("[data-hasta]");
    if (!relojes.length) {
        return;
    }

    function dos(numero) {
        return String(numero).padStart(2, "0");
    }

    function actualizar() {
        var ahora = Date.now();
        relojes.forEach(function (reloj) {
            var fin = new Date(reloj.dataset.hasta).getTime();
            var inicio = new Date(reloj.dataset.desde).getTime();
            var resta = Math.max(0, Math.floor((fin - ahora) / 1000));
            var dias = Math.floor(resta / 86400);
            var horas = Math.floor((resta % 86400) / 3600);
            var minutos = Math.floor((resta % 3600) / 60);
            reloj.textContent = dos(dias) + ":" + dos(horas) + ":" + dos(minutos) + ":" + dos(resta % 60);

            var barra = document.getElementById(reloj.dataset.barra);
            if (barra && fin > inicio) {
                barra.style.width = Math.max(0, Math.min(100, (100 * (fin - ahora)) / (fin - inicio))) + "%";
            }
        });
    }

    actualizar();
    setInterval(actualizar, 1000);
})();
