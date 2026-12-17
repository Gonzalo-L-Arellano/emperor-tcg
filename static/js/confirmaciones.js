/*
 * Emperor TCG · ventanas de confirmación propias (en vez de la ventana gris del navegador).
 *
 * Un formulario pide confirmación antes de enviarse si tiene:
 *   data-confirmar="Texto que explica qué va a pasar."
 *   data-confirmar-titulo="¿Anular la venta V-000123?"   (opcional)
 *   data-confirmar-boton="Anular venta"                    (opcional, texto del botón que confirma)
 *   data-confirmar-peligro                                 (opcional: botón rojo, para acciones delicadas)
 *   data-confirmar-si="tipo=AJUSTE"                        (opcional: solo pide confirmación si ese campo tiene ese valor)
 *
 * Usa <dialog>: se maneja con el teclado (Tab, Enter) y Esc cierra sin hacer nada. Toma los colores del
 * diseño de cada zona (neón en la tienda, claro en el panel). Sin JavaScript el formulario se envía igual
 * y el servidor valida todo.
 */
(function () {
    "use strict";

    var ventana, titulo, texto, botonConfirmar, botonCancelar, formularioPendiente, botonPendiente;

    function crearVentana() {
        ventana = document.createElement("dialog");
        ventana.className = "confirmacion";
        ventana.setAttribute("aria-labelledby", "confirmacion-titulo");
        ventana.setAttribute("aria-describedby", "confirmacion-texto");
        ventana.innerHTML =
            '<h2 id="confirmacion-titulo"></h2>' +
            '<p id="confirmacion-texto"></p>' +
            '<div class="confirmacion-botones">' +
            '<button type="button" class="boton-secundario" data-accion="cancelar">Cancelar</button>' +
            '<button type="button" data-accion="confirmar"></button>' +
            "</div>";
        document.body.appendChild(ventana);
        titulo = ventana.querySelector("#confirmacion-titulo");
        texto = ventana.querySelector("#confirmacion-texto");
        botonConfirmar = ventana.querySelector('[data-accion="confirmar"]');
        botonCancelar = ventana.querySelector('[data-accion="cancelar"]');

        botonCancelar.addEventListener("click", function () { ventana.close("cancelar"); });
        botonConfirmar.addEventListener("click", function () { ventana.close("confirmar"); });
        // Clic fuera del recuadro = cancelar
        ventana.addEventListener("click", function (evento) {
            if (evento.target === ventana) {
                ventana.close("cancelar");
            }
        });
        ventana.addEventListener("close", function () {
            var form = formularioPendiente, boton = botonPendiente;
            formularioPendiente = botonPendiente = null;
            if (!form) {
                return;
            }
            if (ventana.returnValue === "confirmar") {
                form.dataset.confirmado = "1";
                if (form.requestSubmit) {
                    form.requestSubmit(boton || undefined);
                } else {
                    form.submit();
                }
            } else if (boton) {
                boton.focus();
            }
        });
    }

    function debeConfirmar(form) {
        var condicion = form.getAttribute("data-confirmar-si");
        if (!condicion) {
            return true;
        }
        var partes = condicion.split("=");
        var campo = form.elements[partes[0]];
        return Boolean(campo) && campo.value === partes[1];
    }

    function preguntar(form, boton) {
        if (!ventana) {
            crearVentana();
        }
        formularioPendiente = form;
        botonPendiente = boton;
        titulo.textContent = form.getAttribute("data-confirmar-titulo") || "¿Confirmas esta acción?";
        texto.textContent = form.getAttribute("data-confirmar");
        botonConfirmar.textContent = form.getAttribute("data-confirmar-boton") || "Confirmar";
        botonConfirmar.className = form.hasAttribute("data-confirmar-peligro") ? "boton-peligro" : "";
        ventana.returnValue = "";
        ventana.showModal();
        botonCancelar.focus();  // lo seguro queda seleccionado: Enter no confirma por accidente
    }

    document.addEventListener("submit", function (evento) {
        var form = evento.target;
        if (!form.hasAttribute || !form.hasAttribute("data-confirmar")) {
            return;
        }
        if (form.dataset.confirmado === "1") {
            delete form.dataset.confirmado;  // si vuelve a enviarse (por ejemplo con errores), pregunta de nuevo
            return;
        }
        if (!debeConfirmar(form) || typeof HTMLDialogElement === "undefined") {
            return;
        }
        evento.preventDefault();
        preguntar(form, evento.submitter);
    });
})();
