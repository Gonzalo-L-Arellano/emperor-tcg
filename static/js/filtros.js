/*
 * Emperor TCG · filtros que se aplican solos (formularios <form method="get" class="filtros">).
 *
 * - Textos de búsqueda: los resultados cambian MIENTRAS se escribe (sin recargar la página).
 * - Listas, fechas y casillas: se aplican al cambiarlas, también sin recargar.
 * - Cómo: se pide la misma página con los filtros (fetch) y se reemplaza todo el contenido
 *   alrededor del formulario (resumen, tabla, paginación, botón de Excel). El formulario no se toca,
 *   así el cursor sigue donde estaba. La dirección del navegador se actualiza (recargar o compartir
 *   el enlace mantiene los filtros).
 * - Si algo falla (sin conexión, sesión vencida), se envía el formulario normal. Sin JavaScript también
 *   funciona: el botón «Filtrar» solo se oculta cuando este script está activo.
 * - Los botones con nombre, como «Exportar a Excel», se mantienen.
 */
(function () {
    "use strict";

    var CLAVE_FOCO = "emperor-filtro-foco";  // para el envío normal: ruta, posición de la página y campo activo
    var ESPERA_MS = 150;  // pausa mínima entre letras antes de pedir resultados
    var pedidoEnCurso = null;

    // --- Envío normal (respaldo) ---

    function enviarNormal(form, campo) {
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
        form.submit();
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
            window.scrollTo(0, guardado.scroll);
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

    // --- Actualizar sin recargar ---

    function direccion(form) {
        var datos = new URLSearchParams(new FormData(form));
        return (form.getAttribute("action") || location.pathname) + "?" + datos.toString();
    }

    // Reemplaza todo lo que rodea a `viejo` (hasta <main>) por lo que rodea a `nuevo` en la página recibida
    function reemplazarAlrededor(viejo, nuevo, raiz) {
        while (viejo !== raiz && viejo.parentNode && nuevo.parentNode) {
            var padre = viejo.parentNode;
            Array.prototype.slice.call(padre.childNodes).forEach(function (nodo) {
                if (nodo !== viejo) {
                    padre.removeChild(nodo);
                }
            });
            var antes = true;
            Array.prototype.slice.call(nuevo.parentNode.childNodes).forEach(function (nodo) {
                if (nodo === nuevo) {
                    antes = false;
                    return;
                }
                var copia = document.importNode(nodo, true);
                if (antes) {
                    padre.insertBefore(copia, viejo);
                } else {
                    padre.appendChild(copia);
                }
            });
            viejo = padre;
            nuevo = nuevo.parentNode;
        }
    }

    function actualizar(form, campo) {
        var url = direccion(form);
        var indice = Array.prototype.indexOf.call(document.querySelectorAll("form.filtros"), form);
        var raiz = document.querySelector("main");
        if (!window.fetch || !window.DOMParser || !raiz || indice < 0) {
            enviarNormal(form, campo);
            return;
        }
        if (pedidoEnCurso) {
            pedidoEnCurso.abort();  // solo vale la respuesta de lo último que se escribió
        }
        pedidoEnCurso = window.AbortController ? new AbortController() : null;
        document.body.classList.add("filtrando");

        fetch(url, { credentials: "same-origin", signal: pedidoEnCurso ? pedidoEnCurso.signal : undefined })
            .then(function (respuesta) {
                // Una redirección a otra página (ej. la sesión venció) se resuelve con el envío normal
                if (!respuesta.ok || (respuesta.redirected && new URL(respuesta.url).pathname !== location.pathname)) {
                    throw new Error("respuesta inesperada");
                }
                return respuesta.text();
            })
            .then(function (html) {
                var pagina = new DOMParser().parseFromString(html, "text/html");
                var formNuevo = pagina.querySelectorAll("form.filtros")[indice];
                if (!formNuevo || !pagina.querySelector("main")) {
                    throw new Error("página distinta");
                }
                reemplazarAlrededor(form, formNuevo, raiz);
                history.replaceState(null, "", url);
                // Aviso para los scripts que dibujan algo dentro del contenido nuevo (ej. el gráfico de precios)
                document.dispatchEvent(new CustomEvent("contenido-actualizado"));
                document.body.classList.remove("filtrando");
            })
            .catch(function (error) {
                if (error.name === "AbortError") {
                    return;  // llegó una búsqueda más nueva
                }
                document.body.classList.remove("filtrando");
                enviarNormal(form, campo);
            });
    }

    function prepararFiltros(form) {
        var espera;
        form.addEventListener("submit", function (evento) {
            // Enter o un botón sin nombre: también sin recargar (los botones con nombre, como Excel, siguen normal)
            if (!evento.submitter || !evento.submitter.name) {
                evento.preventDefault();
                clearTimeout(espera);
                actualizar(form, document.activeElement);
            }
        });
        Array.prototype.forEach.call(form.elements, function (campo) {
            if (!campo.name || campo.type === "submit") {
                return;
            }
            var esTexto = ["text", "search", "number"].indexOf(campo.type) !== -1;
            if (esTexto) {
                campo.addEventListener("input", function () {
                    clearTimeout(espera);
                    espera = setTimeout(function () { actualizar(form, campo); }, ESPERA_MS);
                });
            } else {
                campo.addEventListener("change", function () { actualizar(form, campo); });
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
