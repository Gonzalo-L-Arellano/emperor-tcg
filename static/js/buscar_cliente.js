/*
 * Emperor TCG · buscador de clientes registrados (POS e inscripción a torneos en la tienda).
 *
 *   <div class="buscador-cliente" data-buscar-cliente="/gestion/clientes/buscar/">
 *       <input type="text" name="cliente_nombre">     ← se escribe el nombre o el correo
 *       <input type="hidden" name="cliente">          ← id del cliente elegido (vacío = sin cuenta)
 *       <ul class="sugerencias" hidden></ul>
 *       <p data-cliente-elegido hidden>… <strong></strong></p>
 *   </div>
 *
 * Al elegir un cliente se guarda su id y se escribe su nombre. Si se cambia el texto después, se quita el
 * cliente (queda como «sin cuenta»). Avisa con el evento «cliente-elegido» (detail: datos del cliente),
 * que usa la inscripción a torneos para traer la ID de Bandai.
 */
(function () {
    "use strict";

    function preparar(bloque) {
        var url = bloque.getAttribute("data-buscar-cliente");
        var texto = bloque.querySelector('input[type="text"], input[type="search"]');
        var oculto = bloque.querySelector('input[type="hidden"]');
        var lista = bloque.querySelector(".sugerencias");
        var elegido = bloque.querySelector("[data-cliente-elegido]");
        if (!texto || !oculto || !lista) {
            return;
        }
        texto.setAttribute("autocomplete", "off");
        texto.setAttribute("role", "combobox");
        texto.setAttribute("aria-expanded", "false");
        var espera;
        var resultados = [];
        var activo = -1;

        function cerrar() {
            lista.hidden = true;
            texto.setAttribute("aria-expanded", "false");
            activo = -1;
        }
        function mostrarElegido(cliente) {
            if (!elegido) {
                return;
            }
            elegido.hidden = !cliente;
            var nombre = elegido.querySelector("strong");
            if (cliente && nombre) {
                nombre.textContent = cliente.nombre + (cliente.detalle ? " (" + cliente.detalle + ")" : "");
            }
        }
        function elegir(cliente) {
            oculto.value = cliente.id;
            texto.value = cliente.nombre;
            mostrarElegido(cliente);
            cerrar();
            bloque.dispatchEvent(new CustomEvent("cliente-elegido", { bubbles: true, detail: cliente }));
        }
        function dibujar() {
            lista.innerHTML = "";
            resultados.forEach(function (cliente, indice) {
                var item = document.createElement("li");
                item.setAttribute("role", "option");
                item.className = indice === activo ? "activo" : "";
                var nombre = document.createElement("strong");
                nombre.textContent = cliente.nombre;
                var detalle = document.createElement("small");
                detalle.textContent = cliente.detalle;
                item.appendChild(nombre);
                item.appendChild(detalle);
                item.addEventListener("mousedown", function (evento) {
                    evento.preventDefault();  // que el campo no pierda el foco antes de elegir
                    elegir(cliente);
                });
                lista.appendChild(item);
            });
            if (!resultados.length) {
                var vacio = document.createElement("li");
                vacio.className = "sin-resultados";
                vacio.textContent = "Sin clientes registrados con ese nombre: quedará como cliente sin cuenta.";
                lista.appendChild(vacio);
            }
            lista.hidden = false;
            texto.setAttribute("aria-expanded", "true");
        }

        texto.addEventListener("input", function () {
            if (oculto.value) {
                oculto.value = "";  // se cambió el nombre: ya no es el cliente elegido
                mostrarElegido(null);
                bloque.dispatchEvent(new CustomEvent("cliente-elegido", { bubbles: true, detail: null }));
            }
            clearTimeout(espera);
            var consulta = texto.value.trim();
            if (consulta.length < 2) {
                cerrar();
                return;
            }
            espera = setTimeout(function () {
                fetch(url + "?q=" + encodeURIComponent(consulta), {
                    headers: { "X-Requested-With": "XMLHttpRequest" }, credentials: "same-origin",
                })
                    .then(function (respuesta) { return respuesta.ok ? respuesta.json() : Promise.reject(); })
                    .then(function (datos) {
                        resultados = datos.clientes || [];
                        activo = -1;
                        dibujar();
                    })
                    .catch(cerrar);
            }, 250);
        });
        texto.addEventListener("keydown", function (evento) {
            if (lista.hidden || !resultados.length) {
                return;
            }
            if (evento.key === "ArrowDown" || evento.key === "ArrowUp") {
                evento.preventDefault();
                activo = (activo + (evento.key === "ArrowDown" ? 1 : -1) + resultados.length) % resultados.length;
                dibujar();
            } else if (evento.key === "Enter" && activo >= 0) {
                evento.preventDefault();
                elegir(resultados[activo]);
            } else if (evento.key === "Escape") {
                cerrar();
            }
        });
        texto.addEventListener("blur", function () { setTimeout(cerrar, 150); });
    }

    document.addEventListener("DOMContentLoaded", function () {
        document.querySelectorAll("[data-buscar-cliente]").forEach(preparar);
    });
})();
