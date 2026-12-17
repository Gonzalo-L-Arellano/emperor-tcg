/*
 * Emperor TCG · ayudas de interfaz comunes (todo funciona también sin este archivo).
 *
 * 1. select[data-enviar-al-cambiar]: envía su formulario al cambiar (ej. «Mostrar 25 por página»).
 * 2. Filas agregables en formularios con varias líneas (aperturas, recepciones):
 *      <div data-filas="prefijo">  ... <tbody data-filas-cuerpo> filas </tbody>
 *        <template data-fila-vacia> fila con __prefix__ </template>
 *        <button type="button" data-agregar-fila>Agregar fila</button>
 *    Usa el formulario de gestión de Django (prefijo-TOTAL_FORMS / prefijo-MAX_NUM_FORMS).
 * 3. Formularios con data-ajax-carrito o data-ajax-deseo (tienda): se envían sin recargar la página,
 *    con la animación de la carta volando al carrito y un aviso. Sin JavaScript se envían normal.
 * 4. Avisos flotantes (aviso(texto, tipo)) para el resultado de esos envíos.
 */
(function () {
    "use strict";

    // --- 1. Enviar al cambiar ---
    function prepararEnvioAlCambiar() {
        // Delegado en el documento: también sirve para la paginación que los filtros reemplazan sin recargar
        document.addEventListener("change", function (evento) {
            var campo = evento.target;
            if (campo.matches && campo.matches("select[data-enviar-al-cambiar]") && campo.form) {
                campo.form.submit();
            }
        });
    }

    // --- 2. Filas agregables ---
    function prepararFilas() {
        document.querySelectorAll("[data-filas]").forEach(function (bloque) {
            var prefijo = bloque.getAttribute("data-filas");
            var total = document.querySelector('input[name="' + prefijo + '-TOTAL_FORMS"]');
            var maximo = document.querySelector('input[name="' + prefijo + '-MAX_NUM_FORMS"]');
            var plantilla = bloque.querySelector("template[data-fila-vacia]");
            var cuerpo = bloque.querySelector("[data-filas-cuerpo]");
            var boton = bloque.querySelector("[data-agregar-fila]");
            if (!total || !plantilla || !cuerpo || !boton) {
                return;
            }
            boton.hidden = false;  // sin JavaScript el botón no serviría, por eso parte oculto
            function actualizarBoton() {
                var limite = maximo ? parseInt(maximo.value, 10) : 1000;
                boton.disabled = parseInt(total.value, 10) >= limite;
            }
            boton.addEventListener("click", function () {
                var indice = parseInt(total.value, 10);
                var html = plantilla.innerHTML.replace(/__prefix__/g, String(indice));
                cuerpo.insertAdjacentHTML("beforeend", html);
                total.value = String(indice + 1);
                actualizarBoton();
                var nueva = cuerpo.lastElementChild;
                var primero = nueva && nueva.querySelector("input, select");
                if (primero) {
                    primero.focus();
                }
                // Las validaciones del navegador (validaciones.js) revisan los campos nuevos al escribir
                document.dispatchEvent(new CustomEvent("emperor:filas-agregadas", { detail: { fila: nueva } }));
            });
            actualizarBoton();
        });
    }

    // --- 4. Avisos flotantes ---
    var zonaAvisos = null;

    function aviso(texto, tipo) {
        if (!zonaAvisos) {
            zonaAvisos = document.createElement("div");
            zonaAvisos.className = "avisos-flotantes";
            zonaAvisos.setAttribute("role", "status");
            zonaAvisos.setAttribute("aria-live", "polite");
            document.body.appendChild(zonaAvisos);
        }
        var elemento = document.createElement("div");
        elemento.className = "aviso-flotante " + (tipo || "success");
        elemento.textContent = texto;
        zonaAvisos.appendChild(elemento);
        setTimeout(function () {
            elemento.classList.add("saliendo");
            setTimeout(function () { elemento.remove(); }, 400);
        }, 3200);
    }

    // --- 3. Carrito y deseos sin recargar ---
    function cookie(nombre) {
        var partes = document.cookie ? document.cookie.split("; ") : [];
        for (var i = 0; i < partes.length; i++) {
            var par = partes[i].split("=");
            if (par[0] === nombre) {
                return decodeURIComponent(par.slice(1).join("="));
            }
        }
        return "";
    }

    function volarAlCarrito(origen) {
        var destino = document.querySelector("[data-icono-carrito]");
        if (!origen || !destino || window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
            return;
        }
        var desde = origen.getBoundingClientRect();
        var hasta = destino.getBoundingClientRect();
        if (!desde.width || !hasta.width) {
            return;
        }
        var copia = origen.cloneNode(true);
        copia.classList.add("vuela-al-carrito");
        copia.removeAttribute("id");
        copia.style.left = desde.left + "px";
        copia.style.top = desde.top + "px";
        copia.style.width = desde.width + "px";
        copia.style.height = desde.height + "px";
        document.body.appendChild(copia);
        // Si el carrito de arriba no se ve (se bajó en la página), vuela hacia la esquina superior derecha
        var destinoX = hasta.left + hasta.width / 2;
        var destinoY = Math.max(hasta.top + hasta.height / 2, 24);
        var dx = destinoX - (desde.left + desde.width / 2);
        var dy = destinoY - (desde.top + desde.height / 2);
        requestAnimationFrame(function () {
            copia.style.transform = "translate(" + dx + "px, " + dy + "px) scale(0.12) rotate(-12deg)";
            copia.style.opacity = "0.3";
        });
        setTimeout(function () {
            copia.remove();
            destino.classList.remove("rebote");
            void destino.offsetWidth;  // reinicia la animación
            destino.classList.add("rebote");
        }, 720);
    }

    function actualizarContador(cantidad) {
        document.querySelectorAll("[data-contador-carrito]").forEach(function (contador) {
            contador.textContent = cantidad;
            contador.hidden = !cantidad;
        });
    }

    function enviarSinRecargar(form, alTerminar) {
        var boton = form.querySelector('button[type="submit"], button:not([type])');
        if (boton) {
            boton.disabled = true;
        }
        fetch(form.action, {
            method: "POST",
            body: new FormData(form),
            headers: { "X-Requested-With": "XMLHttpRequest", "X-CSRFToken": cookie("csrftoken") },
            credentials: "same-origin",
        })
            .then(function (respuesta) {
                if (respuesta.redirected || !respuesta.ok) {
                    throw new Error("sin JSON");
                }
                return respuesta.json();
            })
            .then(function (datos) {
                alTerminar(datos);
            })
            .catch(function () {
                form.submit();  // algo salió mal: se envía de la forma normal
            })
            .finally(function () {
                if (boton) {
                    boton.disabled = false;
                }
            });
    }

    function prepararTienda() {
        document.addEventListener("submit", function (evento) {
            var form = evento.target;
            if (!(form instanceof HTMLFormElement)) {
                return;
            }
            var boton = evento.submitter;
            if (boton && boton.name === "comprar_ahora") {
                return;  // «Comprar ahora» va de la forma normal: lleva al carrito
            }
            if (form.hasAttribute("data-ajax-carrito")) {
                evento.preventDefault();
                var tarjeta = form.closest("[data-producto-tarjeta]");
                var imagen = document.querySelector(".ficha-imagen img, .ficha-imagen svg");
                if (tarjeta && tarjeta !== form) {
                    imagen = tarjeta.querySelector(".tarjeta-carta-imagen img, .tarjeta-carta-imagen svg") || imagen;
                } else if (form.closest("tr")) {
                    imagen = imagen || form;
                }
                enviarSinRecargar(form, function (datos) {
                    if (datos.ok) {
                        volarAlCarrito(imagen);
                        actualizarContador(datos.cantidad_carrito);
                    }
                    aviso(datos.mensaje, datos.ok ? "success" : "error");
                });
            } else if (form.hasAttribute("data-ajax-deseo")) {
                evento.preventDefault();
                enviarSinRecargar(form, function (datos) {
                    if (datos.ok) {
                        var boton = form.querySelector("button");
                        var agregar = form.getAttribute("data-url-agregar");
                        var quitar = form.getAttribute("data-url-quitar");
                        form.action = datos.en_deseos ? quitar : agregar;
                        if (boton) {
                            boton.setAttribute("aria-pressed", datos.en_deseos ? "true" : "false");
                            boton.title = datos.en_deseos ? "Quitar de mis deseos" : "Agregar a mis deseos";
                            var texto = boton.querySelector(".sr-only");
                            if (texto) {
                                texto.textContent = boton.title;
                            }
                        }
                    }
                    aviso(datos.mensaje, datos.ok ? "success" : "error");
                });
            }
        });
    }

    window.emperorAviso = aviso;

    document.addEventListener("DOMContentLoaded", function () {
        prepararEnvioAlCambiar();
        prepararFilas();
        prepararTienda();
    });
})();

// Si el navegador igual muestra al presionar «Atrás» una copia guardada de una página con sesión
// (caché de ida y vuelta), se vuelve a pedir: si la sesión se cerró, el servidor manda a «Ingresar».
window.addEventListener("pageshow", function (evento) {
    if (evento.persisted && document.body.dataset.sesion === "1") {
        window.location.reload();
    }
});
