/*
 * Emperor TCG · ayudas de torneos (todo funciona también sin este archivo; el servidor valida lo mismo).
 *
 * - Crear/editar torneo: suma los porcentajes del reparto mientras se escriben y calcula los sobres de cada
 *   posición, los sobres totales y la recaudación con los cupos llenos (mismo cálculo que torneos/servicios.py:
 *   se redondea hacia abajo y lo que sobra va al 1° lugar).
 * - Inscribir en la tienda: al elegir un cliente con cuenta se completa su última ID de Bandai.
 */
(function () {
    "use strict";

    function pesos(valor) {
        return "$" + Math.round(valor).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ".");
    }

    function numero(campo) {
        var valor = campo ? parseInt(campo.value, 10) : NaN;
        return isNaN(valor) ? 0 : valor;
    }

    function prepararFormulario(form) {
        var campos = form.querySelectorAll("[data-reparto]");
        var suma = form.querySelector("[data-suma-reparto]");
        var aviso = form.querySelector("[data-aviso-reparto]");
        var cupos = form.querySelector('[data-calculo="cupos"]');
        var sobres = form.querySelector('[data-calculo="sobres"]');
        var precio = form.querySelector('[data-calculo="precio"]');

        function calcular() {
            var total = 0;
            var reparto = {};
            campos.forEach(function (campo) {
                var valor = numero(campo);
                if (valor > 0) {
                    reparto[campo.getAttribute("data-reparto")] = valor;
                    total += valor;
                }
            });
            suma.textContent = total + "%";
            if (total === 100) {
                aviso.textContent = "El reparto suma 100%.";
                aviso.className = "mensaje success";
            } else if (total === 0) {
                aviso.textContent = numero(sobres) ? "Define el reparto: hay premios por jugador." : "Sin premios por posición.";
                aviso.className = "mensaje";
            } else if (total < 100) {
                aviso.textContent = "Suma " + total + "%: faltan " + (100 - total) + "% para llegar a 100%.";
                aviso.className = "mensaje warning";
            } else {
                aviso.textContent = "Suma " + total + "%: sobran " + (total - 100) + "%.";
                aviso.className = "mensaje error";
            }

            // Sobres por posición con los cupos llenos
            var pozo = numero(cupos) * numero(sobres);
            var repartidos = 0;
            var porPosicion = {};
            Object.keys(reparto).forEach(function (posicion) {
                porPosicion[posicion] = Math.floor(pozo * reparto[posicion] / 100);
                repartidos += porPosicion[posicion];
            });
            if (reparto["1"] !== undefined) {
                porPosicion["1"] += pozo - repartidos;
            }
            form.querySelectorAll("[data-sobres-posicion]").forEach(function (celda) {
                var posicion = celda.getAttribute("data-sobres-posicion");
                celda.textContent = porPosicion[posicion] !== undefined && pozo ? porPosicion[posicion] : "—";
            });
            form.querySelector("[data-total-sobres]").textContent = pozo || "—";
            form.querySelector("[data-calculo-sobres]").textContent = pozo
                ? pozo + " (" + numero(sobres) + " por jugador × " + numero(cupos) + " cupos)"
                : "Sin premio por jugador";
            form.querySelector("[data-calculo-recaudacion]").textContent = numero(cupos) && numero(precio)
                ? pesos(numero(cupos) * numero(precio)) + " (" + numero(cupos) + " × " + pesos(numero(precio)) + ")"
                : "—";
        }

        form.addEventListener("input", calcular);
        form.addEventListener("change", calcular);
        calcular();
    }

    document.addEventListener("DOMContentLoaded", function () {
        document.querySelectorAll("form[data-torneo-form]").forEach(prepararFormulario);

        document.addEventListener("cliente-elegido", function (evento) {
            var bloque = evento.target.closest("[data-inscripcion]");
            var form = bloque ? bloque.closest("form") : null;
            var idBandai = form ? form.querySelector('input[name="id_bandai"]') : null;
            if (idBandai && evento.detail && evento.detail.id_bandai && !idBandai.value) {
                idBandai.value = evento.detail.id_bandai;
            }
        });
    });
})();
