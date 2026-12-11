/*
 * Emperor TCG · calendario desplegable para los campos de fecha (input type="date" y "datetime-local").
 *
 * El campo original queda oculto y sigue siendo el que se envía y se valida (valor AAAA-MM-DD o
 * AAAA-MM-DDTHH:MM, igual que antes). En su lugar se ve un campo de solo lectura con la fecha en formato
 * chileno (04/12/2026); al hacer clic se despliega el calendario. La fecha no se escribe a mano.
 * Sin JavaScript queda el campo de fecha del navegador y el servidor valida igual.
 *
 * El calendario respeta:
 *   min / max                         del campo
 *   data-validar="fecha-futura|fecha-no-futura|fecha-lanzamiento"   (mismas reglas que validaciones.js)
 *   data-no-despues-de="hasta"        el «desde» no pasa del «hasta» y el «hasta» no queda antes del «desde»
 *   required                          sin «Borrar» si el campo es obligatorio
 *
 * Teclado: Enter, Espacio o flecha abajo lo abren; flechas mueven el día; Re Pág / Av Pág cambian de mes;
 * Escape lo cierra; Supr o Retroceso borran la fecha (si no es obligatoria).
 */
(function () {
    "use strict";

    var MESES = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto",
        "Septiembre", "Octubre", "Noviembre", "Diciembre"];
    var DIAS = ["Lu", "Ma", "Mi", "Ju", "Vi", "Sá", "Do"];
    var HORA_INICIAL = [14, 0];  // apertura de la tienda: hora propuesta si el campo aún no tiene una
    var abierto = null;  // calendario desplegado: { campo, texto, caja, limites, foco }

    // ---------- Fechas (siempre a medianoche, hora local) ----------

    function dos(numero) {
        return (numero < 10 ? "0" : "") + numero;
    }

    function aIso(fecha) {
        return fecha.getFullYear() + "-" + dos(fecha.getMonth() + 1) + "-" + dos(fecha.getDate());
    }

    function leer(texto) {
        var partes = /^(\d{4})-(\d{2})-(\d{2})/.exec(texto || "");
        return partes ? new Date(Number(partes[1]), Number(partes[2]) - 1, Number(partes[3])) : null;
    }

    function hoy() {
        var ahora = new Date();
        return new Date(ahora.getFullYear(), ahora.getMonth(), ahora.getDate());
    }

    function sumarDias(fecha, dias) {
        return new Date(fecha.getFullYear(), fecha.getMonth(), fecha.getDate() + dias);
    }

    function sumarMeses(fecha, meses) {
        // Mismo día en el otro mes (o su último día: 31 de enero + 1 mes = 28 o 29 de febrero)
        var ultimo = new Date(fecha.getFullYear(), fecha.getMonth() + meses + 1, 0).getDate();
        return new Date(fecha.getFullYear(), fecha.getMonth() + meses, Math.min(fecha.getDate(), ultimo));
    }

    function mismoDia(a, b) {
        return Boolean(a && b) && a.getTime() === b.getTime();
    }

    function conHora(campo) {
        return campo.type === "datetime-local";
    }

    function horaDe(campo) {
        var partes = /T(\d{2}):(\d{2})/.exec(campo.value);
        return partes ? [Number(partes[1]), Number(partes[2])] : HORA_INICIAL;
    }

    function textoDe(campo) {
        var fecha = leer(campo.value);
        if (!fecha) {
            return "";
        }
        var texto = dos(fecha.getDate()) + "/" + dos(fecha.getMonth() + 1) + "/" + fecha.getFullYear();
        if (conHora(campo)) {
            var hora = horaDe(campo);
            texto += " " + dos(hora[0]) + ":" + dos(hora[1]);
        }
        return texto;
    }

    // ---------- Qué días se pueden elegir ----------

    function limites(campo) {
        var minimo = leer(campo.min);
        var maximo = leer(campo.max);
        var hoyDia = hoy();

        function subirMinimo(fecha) {
            if (fecha && (!minimo || fecha > minimo)) {
                minimo = fecha;
            }
        }
        function bajarMaximo(fecha) {
            if (fecha && (!maximo || fecha < maximo)) {
                maximo = fecha;
            }
        }

        var regla = campo.getAttribute("data-validar");
        if (regla === "fecha-futura") {
            subirMinimo(hoyDia);
        } else if (regla === "fecha-no-futura") {
            bajarMaximo(hoyDia);
        } else if (regla === "fecha-lanzamiento") {
            subirMinimo(new Date(2020, 0, 1));
            bajarMaximo(new Date(hoyDia.getFullYear() + 2, hoyDia.getMonth(), hoyDia.getDate()));
        }

        if (campo.form) {
            var posterior = campo.getAttribute("data-no-despues-de");
            var hasta = posterior && campo.form.querySelector('[name="' + posterior + '"]');
            bajarMaximo(hasta && leer(hasta.value));
            if (campo.name) {
                campo.form.querySelectorAll('[data-no-despues-de="' + campo.name + '"]').forEach(function (desde) {
                    subirMinimo(leer(desde.value));
                });
            }
        }
        return { minimo: minimo, maximo: maximo };
    }

    function permitido(fecha, limite) {
        return (!limite.minimo || fecha >= limite.minimo) && (!limite.maximo || fecha <= limite.maximo);
    }

    // ---------- Valor del campo original ----------

    function fijar(campo, fecha, hora) {
        var valor = "";
        if (fecha) {
            valor = aIso(fecha);
            if (conHora(campo)) {
                hora = hora || horaDe(campo);
                valor += "T" + dos(hora[0]) + ":" + dos(hora[1]);
            }
        }
        if (campo.value === valor) {
            return;
        }
        campo.value = valor;
        // validaciones.js revisa el campo y filtros.js aplica el filtro con estos eventos
        campo.dispatchEvent(new Event("input", { bubbles: true }));
        campo.dispatchEvent(new Event("change", { bubbles: true }));
    }

    function horaElegida() {
        var horas = abierto.caja.querySelector(".calendario-horas");
        var minutos = abierto.caja.querySelector(".calendario-minutos");
        return horas ? [Number(horas.value), Number(minutos.value)] : null;
    }

    // ---------- Dibujo ----------

    function opciones(desde, hasta, elegido, etiqueta, paso) {
        var html = "";
        for (var valor = desde; valor <= hasta; valor += paso || 1) {
            html += '<option value="' + valor + '"' + (valor === elegido ? " selected" : "") + ">"
                + (etiqueta ? etiqueta(valor) : valor) + "</option>";
        }
        return html;
    }

    function dibujar() {
        var campo = abierto.campo;
        var limite = abierto.limites;
        var foco = abierto.foco;
        var anio = foco.getFullYear();
        var mes = foco.getMonth();
        var elegida = leer(campo.value);
        var hoyDia = hoy();

        var desdeAnio = Math.min(limite.minimo ? limite.minimo.getFullYear() : hoyDia.getFullYear() - 5, anio);
        var hastaAnio = Math.max(limite.maximo ? limite.maximo.getFullYear() : hoyDia.getFullYear() + 3, anio);
        var sinAnterior = limite.minimo && new Date(anio, mes, 0) < limite.minimo;
        var sinSiguiente = limite.maximo && new Date(anio, mes + 1, 1) > limite.maximo;

        var html = '<div class="calendario-cabecera">'
            + '<button type="button" class="calendario-flecha" data-meses="-1" aria-label="Mes anterior"'
            + (sinAnterior ? " disabled" : "") + ">‹</button>"
            + '<select class="calendario-mes" aria-label="Mes">'
            + opciones(0, 11, mes, function (indice) { return MESES[indice]; }) + "</select>"
            + '<select class="calendario-anio" aria-label="Año">' + opciones(desdeAnio, hastaAnio, anio) + "</select>"
            + '<button type="button" class="calendario-flecha" data-meses="1" aria-label="Mes siguiente"'
            + (sinSiguiente ? " disabled" : "") + ">›</button>"
            + "</div>";

        html += '<div class="calendario-semana" aria-hidden="true"><span>' + DIAS.join("</span><span>") + "</span></div>";

        html += '<div class="calendario-dias">';
        var vacios = (new Date(anio, mes, 1).getDay() + 6) % 7;  // la semana parte el lunes
        for (var i = 0; i < vacios; i++) {
            html += "<span></span>";
        }
        var diasDelMes = new Date(anio, mes + 1, 0).getDate();
        for (var dia = 1; dia <= diasDelMes; dia++) {
            var fecha = new Date(anio, mes, dia);
            var clases = "calendario-dia" + (mismoDia(fecha, hoyDia) ? " hoy" : "") + (mismoDia(fecha, elegida) ? " elegido" : "");
            html += '<button type="button" class="' + clases + '" data-dia="' + dia + '"'
                + ' tabindex="' + (mismoDia(fecha, foco) ? "0" : "-1") + '"'
                + ' aria-label="' + dia + " de " + MESES[mes].toLowerCase() + " de " + anio + '"'
                + (mismoDia(fecha, elegida) ? ' aria-pressed="true"' : "")
                + (permitido(fecha, limite) ? "" : " disabled") + ">" + dia + "</button>";
        }
        html += "</div>";

        if (conHora(campo)) {
            var hora = horaDe(campo);
            var paso = hora[1] % 5 === 0 ? 5 : 1;  // de 5 en 5 minutos, salvo que ya tenga otra hora guardada
            html += '<div class="calendario-hora"><span>Hora</span>'
                + '<select class="calendario-horas" aria-label="Hora">' + opciones(0, 23, hora[0], dos) + "</select>"
                + "<span>:</span>"
                + '<select class="calendario-minutos" aria-label="Minutos">' + opciones(0, 59, hora[1], dos, paso) + "</select>"
                + "</div>";
        }

        html += '<div class="calendario-pie">';
        if (permitido(hoyDia, limite)) {
            html += '<button type="button" class="calendario-accion" data-accion="hoy">Hoy</button>';
        }
        if (!campo.required && campo.value) {
            html += '<button type="button" class="calendario-accion" data-accion="borrar">Borrar</button>';
        }
        if (conHora(campo)) {
            html += '<button type="button" class="calendario-accion calendario-listo" data-accion="listo">Listo</button>';
        }
        html += "</div>";

        abierto.caja.innerHTML = html;
        ubicar();
    }

    function redibujar(selectorFoco) {
        dibujar();
        var elemento = selectorFoco && abierto.caja.querySelector(selectorFoco);
        if (elemento && !elemento.disabled) {
            elemento.focus();
        } else {
            enfocarDia();
        }
    }

    function enfocarDia() {
        var caja = abierto.caja;
        var boton = caja.querySelector('.calendario-dia[data-dia="' + abierto.foco.getDate() + '"]:not([disabled])')
            || caja.querySelector(".calendario-dia:not([disabled])");
        if (boton) {
            boton.focus();
        } else {
            caja.querySelector(".calendario-mes").focus();  // mes sin días permitidos
        }
    }

    function ubicar() {
        var caja = abierto.caja;
        var rect = abierto.texto.getBoundingClientRect();
        var ancho = caja.offsetWidth;
        var alto = caja.offsetHeight;
        var izquierda = Math.min(rect.left, window.innerWidth - ancho - 8);
        var arriba = rect.bottom + 6;
        if (arriba + alto > window.innerHeight - 8 && rect.top - alto - 6 >= 8) {
            arriba = rect.top - alto - 6;  // no cabe abajo: se abre hacia arriba
        }
        caja.style.left = (Math.max(8, izquierda) + window.scrollX) + "px";
        caja.style.top = (arriba + window.scrollY) + "px";
    }

    // ---------- Abrir y cerrar ----------

    function abrir(campo) {
        if (abierto && abierto.campo === campo) {
            return;
        }
        cerrar(false);
        var limite = limites(campo);
        var foco = leer(campo.value);
        if (!foco) {
            foco = hoy();
            if (limite.minimo && foco < limite.minimo) {
                foco = limite.minimo;
            }
            if (limite.maximo && foco > limite.maximo) {
                foco = limite.maximo;
            }
        }
        var caja = document.createElement("div");
        caja.className = "calendario-caja";
        caja.setAttribute("role", "dialog");
        caja.setAttribute("aria-label", conHora(campo) ? "Elegir fecha y hora" : "Elegir fecha");
        document.body.appendChild(caja);

        var texto = campo.parentNode.querySelector(".calendario-texto");
        abierto = { campo: campo, texto: texto, caja: caja, limites: limite, foco: foco };
        texto.setAttribute("aria-expanded", "true");
        prepararCaja(caja);
        dibujar();
        enfocarDia();
    }

    function cerrar(devolverFoco) {
        if (!abierto) {
            return;
        }
        var anterior = abierto;
        abierto = null;
        anterior.caja.remove();
        anterior.texto.setAttribute("aria-expanded", "false");
        if (devolverFoco) {
            anterior.texto.focus();
        }
    }

    function moverFoco(fecha, mantenerMes) {
        if (!permitido(fecha, abierto.limites)) {
            return;
        }
        var cambiaMes = fecha.getMonth() !== abierto.foco.getMonth() || fecha.getFullYear() !== abierto.foco.getFullYear();
        abierto.foco = fecha;
        if (cambiaMes && !mantenerMes) {
            redibujar();
        } else {
            abierto.caja.querySelectorAll(".calendario-dia").forEach(function (boton) {
                boton.tabIndex = Number(boton.getAttribute("data-dia")) === fecha.getDate() ? 0 : -1;
            });
            enfocarDia();
        }
    }

    function elegirDia(dia) {
        var fecha = new Date(abierto.foco.getFullYear(), abierto.foco.getMonth(), dia);
        fijar(abierto.campo, fecha, horaElegida());
        if (conHora(abierto.campo)) {
            abierto.foco = fecha;
            redibujar('.calendario-dia[data-dia="' + dia + '"]');  // sigue abierto para elegir la hora
        } else {
            cerrar(true);
        }
    }

    function prepararCaja(caja) {
        caja.addEventListener("click", function (evento) {
            var boton = evento.target.closest("button");
            if (!boton || boton.disabled || !abierto) {
                return;
            }
            if (boton.hasAttribute("data-meses")) {
                var meses = Number(boton.getAttribute("data-meses"));
                abierto.foco = sumarMeses(abierto.foco, meses);
                redibujar('[data-meses="' + meses + '"]');
            } else if (boton.hasAttribute("data-dia")) {
                elegirDia(Number(boton.getAttribute("data-dia")));
            } else {
                var accion = boton.getAttribute("data-accion");
                if (accion === "hoy") {
                    abierto.foco = hoy();
                    elegirDia(abierto.foco.getDate());
                } else if (accion === "borrar") {
                    fijar(abierto.campo, null);
                    cerrar(true);
                } else if (accion === "listo") {
                    cerrar(true);
                }
            }
        });

        caja.addEventListener("change", function (evento) {
            var lista = evento.target;
            evento.stopPropagation();
            if (lista.classList.contains("calendario-mes") || lista.classList.contains("calendario-anio")) {
                var mes = Number(caja.querySelector(".calendario-mes").value);
                var anio = Number(caja.querySelector(".calendario-anio").value);
                var ultimo = new Date(anio, mes + 1, 0).getDate();
                abierto.foco = new Date(anio, mes, Math.min(abierto.foco.getDate(), ultimo));
                redibujar("." + lista.className);
            } else if (abierto.campo.value) {
                fijar(abierto.campo, leer(abierto.campo.value), horaElegida());  // cambió la hora
            }
        });

        caja.addEventListener("keydown", function (evento) {
            if (evento.key === "Escape") {
                evento.preventDefault();
                cerrar(true);
                return;
            }
            if (!evento.target.classList.contains("calendario-dia")) {
                return;
            }
            var saltos = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 };
            if (evento.key in saltos) {
                evento.preventDefault();
                moverFoco(sumarDias(abierto.foco, saltos[evento.key]));
            } else if (evento.key === "PageUp" || evento.key === "PageDown") {
                evento.preventDefault();
                abierto.foco = sumarMeses(abierto.foco, evento.key === "PageUp" ? -1 : 1);
                redibujar();
            }
        });

        // Si el foco sale del calendario con Tab, se cierra
        caja.addEventListener("focusout", function (evento) {
            var destino = evento.relatedTarget;
            if (abierto && destino && !caja.contains(destino) && destino !== abierto.texto) {
                cerrar(false);
            }
        });
    }

    // ---------- Preparar cada campo de fecha ----------

    function preparar(campo) {
        if (campo.dataset.calendario || campo.readOnly || campo.disabled) {
            return;
        }
        campo.dataset.calendario = "1";

        var envoltura = document.createElement("span");
        envoltura.className = "calendario" + (conHora(campo) ? " con-hora" : "");
        var texto = document.createElement("input");
        texto.type = "text";
        texto.readOnly = true;
        texto.autocomplete = "off";
        texto.className = "calendario-texto";
        texto.placeholder = conHora(campo) ? "Elegir fecha y hora" : "Elegir fecha";
        texto.setAttribute("aria-haspopup", "dialog");
        texto.setAttribute("aria-expanded", "false");
        texto.setAttribute("aria-describedby", (campo.id || campo.name) + "-mensaje");
        var etiqueta = campo.labels && campo.labels[0] ? campo.labels[0].textContent.replace(/[:*\s]+$/, "").trim() : "";
        texto.setAttribute("aria-label", (etiqueta ? etiqueta + ": " : "") + "abre el calendario");
        if (campo.id) {
            texto.id = campo.id + "-calendario";
        }

        campo.parentNode.insertBefore(envoltura, campo);
        envoltura.appendChild(texto);
        envoltura.appendChild(campo);
        var mensaje = document.getElementById((campo.id || campo.name) + "-mensaje");
        if (mensaje) {
            envoltura.appendChild(mensaje);  // el mensaje de validación queda bajo el campo visible
        }
        campo.classList.add("calendario-original");
        campo.tabIndex = -1;
        campo.setAttribute("aria-hidden", "true");
        texto.value = textoDe(campo);

        function actualizar() {
            texto.value = textoDe(campo);
        }
        campo.addEventListener("input", actualizar);
        campo.addEventListener("change", actualizar);
        // Etiquetas con for="…" y validaciones.js (que enfoca el primer campo con error) llegan al original
        campo.addEventListener("focus", function () { texto.focus(); });
        campo.addEventListener("click", function () { abrir(campo); });

        texto.addEventListener("click", function () {
            if (abierto && abierto.campo === campo) {
                cerrar(true);
            } else {
                abrir(campo);
            }
        });
        texto.addEventListener("keydown", function (evento) {
            var tecla = evento.key;
            if (tecla === "Enter" || tecla === " " || tecla === "ArrowDown") {
                evento.preventDefault();
                abrir(campo);
            } else if (tecla === "Escape") {
                cerrar(true);
            } else if ((tecla === "Delete" || tecla === "Backspace") && !campo.required) {
                evento.preventDefault();
                fijar(campo, null);
            }
        });
    }

    function prepararTodos() {
        document.querySelectorAll('input[type="date"], input[type="datetime-local"]').forEach(preparar);
    }

    document.addEventListener("DOMContentLoaded", prepararTodos);

    // Al volver con «Atrás» el navegador puede restaurar el valor del campo original
    window.addEventListener("pageshow", function () {
        document.querySelectorAll(".calendario-original").forEach(function (campo) {
            campo.parentNode.querySelector(".calendario-texto").value = textoDe(campo);
        });
    });

    // Clic fuera del calendario: se cierra
    document.addEventListener("mousedown", function (evento) {
        if (abierto && !abierto.caja.contains(evento.target) && evento.target !== abierto.texto) {
            cerrar(false);
        }
    });

    window.addEventListener("resize", function () { cerrar(false); });
})();
