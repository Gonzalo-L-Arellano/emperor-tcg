/*
 * Emperor TCG · filtros que se aplican solos (formularios <form method="get" class="filtros">).
 *
 * - Listas, fechas y casillas: se aplican al cambiarlas.
 * - Textos de búsqueda: se aplican al dejar de escribir (medio segundo) o con Enter.
 * - Al recargar, la página queda en la misma posición (no salta arriba) y el cursor vuelve al campo
 *   donde se estaba escribiendo.
 * - El botón «Filtrar» se oculta (sigue funcionando sin JavaScript); los botones con nombre, como
 *   «Exportar a Excel», se mantienen.
 */
(function () {
    "use strict";

    var CLAVE_FOCO = "emperor-filtro-foco";  // guarda la ruta, la posición de la página y el campo activo
    var ESPERA_MS = 500;

    function aplicar(form, campo) {
        var esTexto = campo && campo.type !== "checkbox" && campo.tagName !== "SELECT";
        try {
            sessionStorage.setItem(CLAVE_FOCO, JSON.stringify({
                ruta: location.pathname,
                scroll: window.scrollY,
                nombre: esTexto ? campo.name : "",
            }));
        } catch (error) {
            // Sin almacenamiento (modo privado estricto): solo no se recupera la posición ni el foco
        }
        if (form.requestSubmit) {
            form.requestSubmit();
        } else {
            form.submit();
        }
    }

    function recuperarFoco() {
        var guardado;
        try {
            guardado = JSON.parse(sessionStorage.getItem(CLAVE_FOCO) || "null");
            sessionStorage.removeItem(CLAVE_FOCO);
        } catch (error) {
            return;
        }
        if (!guardado || guardado.ruta !== location.pathname) {
            return;
        }
        if (guardado.scroll) {
            window.scrollTo(0, guardado.scroll);  // misma posición que antes de filtrar
        }
        var campo = guardado.nombre && document.querySelector('form.filtros [name="' + guardado.nombre + '"]');
        if (campo) {
            campo.focus({ preventScroll: true });
            var largo = campo.value.length;
            if (campo.setSelectionRange && ["text", "search"].indexOf(campo.type) !== -1) {
                campo.setSelectionRange(largo, largo);
            }
        }
    }

    function prepararFiltros(form) {
        var espera;
        Array.prototype.forEach.call(form.elements, function (campo) {
            if (!campo.name) {
                return;
            }
            if (campo.type === "submit") {
                return;  // botones con nombre (ej. «Exportar a Excel») se mantienen
            }
            var esTexto = ["text", "search", "number"].indexOf(campo.type) !== -1;
            if (esTexto) {
                campo.addEventListener("input", function () {
                    clearTimeout(espera);
                    espera = setTimeout(function () { aplicar(form, campo); }, ESPERA_MS);
                });
                campo.addEventListener("keydown", function (evento) {
                    if (evento.key === "Enter") {
                        evento.preventDefault();
                        clearTimeout(espera);
                        aplicar(form, campo);
                    }
                });
            } else {
                campo.addEventListener("change", function () { aplicar(form, campo); });
            }
        });
        // Botón «Filtrar» sin nombre: se oculta porque los filtros ya se aplican solos
        form.querySelectorAll('button[type="submit"]:not([name]), button:not([type]):not([name])').forEach(function (boton) {
            boton.hidden = true;
        });
    }

    document.addEventListener("DOMContentLoaded", function () {
        document.querySelectorAll('form.filtros:not([data-sin-auto])').forEach(function (form) {
            if ((form.getAttribute("method") || "get").toLowerCase() === "get") {
                prepararFiltros(form);
            }
        });
        recuperarFoco();
    });
})();
