/*
 * Emperor TCG · ayudas del punto de venta (el POS funciona igual sin este archivo).
 *
 * - Búsqueda mientras se escribe: pide al servidor solo la tabla de resultados (?parcial=1).
 *   Con Enter se busca de la forma normal (así funciona el lector de código de barras).
 * - Después de agregar, los resultados siguen a la vista y la búsqueda queda seleccionada: escribir o
 *   escanear otra cosa la reemplaza.
 * - Pago: muestra «Paga con» solo en efectivo, calcula el total con descuento y el vuelto,
 *   y los botones rápidos (Exacto, $10.000…) llenan «Paga con».
 */
(function () {
    "use strict";

    function pesos(valor) {
        var signo = valor < 0 ? "−" : "";
        return signo + "$" + Math.abs(Math.round(valor)).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ".");
    }

    function prepararBusqueda(form) {
        var campo = form.querySelector('input[name="busqueda"]');
        var resultados = document.getElementById("resultados-pos");
        if (!campo || !resultados) {
            return;
        }
        var espera;
        var ultima = campo.value;
        var pedido = 0;
        if (campo.hasAttribute("data-seleccionar")) {
            campo.focus();
            campo.select();
        }
        campo.addEventListener("input", function () {
            clearTimeout(espera);
            espera = setTimeout(function () {
                var texto = campo.value.trim();
                if (texto === ultima) {
                    return;
                }
                ultima = texto;
                var numero = ++pedido;
                var url = form.getAttribute("data-pos-buscar") + "?parcial=1&busqueda=" + encodeURIComponent(texto);
                fetch(url, { headers: { "X-Requested-With": "XMLHttpRequest" }, credentials: "same-origin" })
                    .then(function (respuesta) { return respuesta.ok ? respuesta.text() : Promise.reject(); })
                    .then(function (html) {
                        if (numero !== pedido) {
                            return;  // llegó tarde: ya se escribió otra cosa
                        }
                        resultados.innerHTML = html;
                        // Los botones del carrito vuelven con esta búsqueda
                        document.querySelectorAll("[data-busqueda-pos]").forEach(function (oculto) {
                            oculto.value = texto;
                        });
                        var direccion = texto ? "?busqueda=" + encodeURIComponent(texto) : location.pathname;
                        history.replaceState(null, "", direccion);
                    })
                    .catch(function () { /* sin conexión: queda la búsqueda con Enter */ });
            }, 250);
        });
    }

    function prepararPago(form) {
        var subtotal = parseInt(form.getAttribute("data-subtotal"), 10) || 0;
        var descuento = form.querySelector('input[name="descuento"]');
        var recibido = form.querySelector('input[name="efectivo_recibido"]');
        var medios = form.querySelectorAll('input[name="medio_pago"]');
        var soloEfectivo = form.querySelectorAll("[data-solo-efectivo]");
        var filaDescuento = form.querySelector("[data-fila-descuento]");
        var textoDescuento = form.querySelector("[data-descuento]");
        var textoTotal = form.querySelector("[data-total]");
        var filaVuelto = form.querySelector("[data-fila-vuelto]");
        var textoVuelto = form.querySelector("[data-vuelto]");

        function medioElegido() {
            var elegido = form.querySelector('input[name="medio_pago"]:checked');
            return elegido ? elegido.value : "";
        }
        function total() {
            var valor = descuento ? parseInt(descuento.value, 10) || 0 : 0;
            return Math.max(subtotal - valor, 0);
        }
        function actualizar() {
            var efectivo = medioElegido() === "EFECTIVO";
            soloEfectivo.forEach(function (elemento) { elemento.hidden = !efectivo; });
            var valorDescuento = descuento ? parseInt(descuento.value, 10) || 0 : 0;
            filaDescuento.hidden = !valorDescuento;
            textoDescuento.textContent = "− " + pesos(valorDescuento);
            textoTotal.textContent = pesos(total());
            var pagaCon = recibido ? parseInt(recibido.value, 10) : NaN;
            filaVuelto.hidden = !efectivo || isNaN(pagaCon);
            if (!filaVuelto.hidden) {
                var vuelto = pagaCon - total();
                textoVuelto.textContent = vuelto < 0 ? "Faltan " + pesos(-vuelto) : pesos(vuelto);
                filaVuelto.classList.toggle("pos-falta", vuelto < 0);
            }
        }
        medios.forEach(function (medio) { medio.addEventListener("change", actualizar); });
        [descuento, recibido].forEach(function (campo) {
            if (campo) {
                campo.addEventListener("input", actualizar);
            }
        });
        form.querySelectorAll("[data-paga-con]").forEach(function (boton) {
            boton.addEventListener("click", function () {
                var valor = boton.getAttribute("data-paga-con");
                recibido.value = valor === "exacto" ? total() : valor;
                actualizar();
            });
        });
        actualizar();
    }

    document.addEventListener("DOMContentLoaded", function () {
        document.querySelectorAll("form[data-pos-buscar]").forEach(prepararBusqueda);
        document.querySelectorAll("form[data-pos-pago]").forEach(prepararPago);
    });
})();
