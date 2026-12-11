/*
 * Emperor TCG · ayudas del cierre de caja (funciona igual sin este archivo).
 * - Muestra la diferencia entre lo contado y lo esperado mientras se escribe.
 * - «Contar por billetes y monedas»: suma las cantidades y pasa el total al campo «Efectivo contado».
 */
(function () {
    "use strict";

    function pesos(valor) {
        return "$" + Math.abs(Math.round(valor)).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ".");
    }

    document.addEventListener("DOMContentLoaded", function () {
        var form = document.querySelector("form[data-cierre-caja]");
        if (!form) {
            return;
        }
        var esperado = parseInt(form.getAttribute("data-esperado"), 10) || 0;
        var contado = form.querySelector('input[name="efectivo_contado"]');
        var aviso = form.querySelector("[data-diferencia]");
        var totalBilletes = form.querySelector("[data-total-contado]");
        var usar = form.querySelector("[data-usar-contado]");
        var suma = 0;

        function mostrarDiferencia() {
            var valor = parseInt(contado.value, 10);
            if (isNaN(valor)) {
                aviso.textContent = "Escribe el efectivo contado.";
                aviso.className = "mensaje";
                return;
            }
            var diferencia = valor - esperado;
            if (diferencia === 0) {
                aviso.textContent = "Cuadra con lo esperado.";
                aviso.className = "mensaje success";
            } else if (diferencia < 0) {
                aviso.textContent = "Faltan " + pesos(diferencia) + ": explica la diferencia en la observación.";
                aviso.className = "mensaje error";
            } else {
                aviso.textContent = "Sobran " + pesos(diferencia) + ": explica la diferencia en la observación.";
                aviso.className = "mensaje warning";
            }
        }

        function contar() {
            suma = 0;
            form.querySelectorAll("[data-denominacion]").forEach(function (campo) {
                suma += (parseInt(campo.value, 10) || 0) * parseInt(campo.getAttribute("data-denominacion"), 10);
            });
            totalBilletes.textContent = pesos(suma);
        }

        contado.addEventListener("input", mostrarDiferencia);
        form.querySelectorAll("[data-denominacion]").forEach(function (campo) {
            campo.addEventListener("input", contar);
        });
        if (usar) {
            usar.addEventListener("click", function () {
                contado.value = suma;
                contado.dispatchEvent(new Event("input", { bubbles: true }));
            });
        }
        mostrarDiferencia();
    });
})();
