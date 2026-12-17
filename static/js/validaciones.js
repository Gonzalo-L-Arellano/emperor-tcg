/*
 * Emperor TCG · validación de formularios en el navegador.
 *
 * Revisa cada campo mientras se escribe y antes de enviar, con los MISMOS mensajes que el servidor
 * (config/formularios.py y config/validadores.py). El servidor siempre vuelve a validar: esto es una
 * ayuda para corregir antes de enviar, no la protección.
 *
 * Lee las reglas de los atributos que pone Django en cada campo:
 *   required, maxlength, minlength, min, max, type="email|number|date|datetime-local"
 *   data-validar="rut|celular|telefono|nombre-persona|texto|codigo-carta|…"  (ver REGLAS)
 *   data-minimo="3"                   mínimo de caracteres para «texto»
 *   data-no-mayor-que="stock_minimo"  número que no puede superar a otro campo
 *   data-no-despues-de="hasta"        fecha que no puede ser posterior a otro campo
 *   data-mostrar-si="tipo=SALIDA"     el campo solo se muestra (y envía) si otro campo tiene ese valor
 *   data-duplicado="carta"            avisa al instante si el dato ya existe (inventario:verificar_duplicado)
 *   data-expansion-desde-codigo="expansion"  elige la expansión según el código de la carta
 */
(function () {
    "use strict";

    // ---------- Utilidades ----------

    function miles(numero) {
        return Number(numero).toLocaleString("es-CL");
    }

    function soloDigitos(texto) {
        return (texto || "").replace(/\D/g, "");
    }

    function limpiarEspacios(texto) {
        return (texto || "").trim().replace(/\s+/g, " ");
    }

    function campoDelFormulario(form, nombre) {
        var campo = form.elements[nombre];
        return campo && campo.nodeType ? campo : null;
    }

    function etiquetaDe(campo) {
        var etiqueta = campo.id && document.querySelector('label[for="' + campo.id + '"]');
        return etiqueta ? etiqueta.textContent.replace(/[:*]/g, "").trim() : campo.name;
    }

    // ---------- RUT ----------

    function digitoVerificador(cuerpo) {
        var suma = 0, factor = 2;
        for (var i = cuerpo.length - 1; i >= 0; i--) {
            suma += Number(cuerpo[i]) * factor;
            factor = factor === 7 ? 2 : factor + 1;
        }
        var resto = 11 - (suma % 11);
        return resto === 11 ? "0" : resto === 10 ? "K" : String(resto);
    }

    function formatearRut(valor) {
        var limpio = (valor || "").replace(/[^0-9kK]/g, "").toUpperCase().slice(0, 9);
        if (limpio.length < 2) {
            return limpio;
        }
        var cuerpo = limpio.slice(0, -1).replace(/K/g, "");
        var dv = limpio.slice(-1);
        return cuerpo.replace(/\B(?=(\d{3})+(?!\d))/g, ".") + "-" + dv;
    }

    // ---------- Código de barras (EAN/UPC/GTIN) ----------

    function codigoBarrasValido(codigo) {
        var cuerpo = codigo.slice(0, -1), suma = 0;
        for (var i = 0; i < cuerpo.length; i++) {
            var digito = Number(cuerpo[cuerpo.length - 1 - i]);
            suma += i % 2 === 0 ? digito * 3 : digito;
        }
        return (10 - (suma % 10)) % 10 === Number(codigo.slice(-1));
    }

    // ---------- Teléfonos ----------

    function nueveDigitos(valor) {
        var digitos = (valor || "").replace(/[\s\-().]/g, "").replace(/^\+/, "");
        if (digitos.length === 11 && digitos.indexOf("56") === 0) {
            digitos = digitos.slice(2);
        }
        return /^\d{9}$/.test(digitos) ? digitos : null;
    }

    function formatearTelefono(digitos) {
        return "+56 " + digitos[0] + " " + digitos.slice(1, 5) + " " + digitos.slice(5);
    }

    // ---------- Contraseñas ----------

    var CLAVES_COMUNES = [
        "12345678", "123456789", "1234567890", "password", "password1", "contraseña", "contrasena",
        "qwerty123", "qwertyuiop", "abc12345", "abcd1234", "11111111", "00000000", "iloveyou",
        "admin123", "welcome1", "123123123", "987654321", "asdf1234", "chile123", "colocolo",
    ];

    function datosDelUsuario(form, campoClave) {
        var datos = (campoClave.getAttribute("data-datos-usuario") || "").split("|");
        ["username", "first_name", "last_name", "apellido_materno", "email"].forEach(function (nombre) {
            var campo = campoDelFormulario(form, nombre);
            if (campo && campo.value) {
                datos.push(campo.value);
            }
        });
        return datos
            .map(function (dato) { return dato.toLowerCase().split("@")[0].trim(); })
            .filter(function (dato) { return dato.length >= 4; });
    }

    function requisitosClave(form, campo) {
        var clave = campo.value || "";
        var minuscula = clave.toLowerCase();
        return [
            { texto: "Al menos 8 caracteres", cumple: clave.length >= 8 },
            { texto: "Al menos una letra y un número", cumple: /[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]/.test(clave) && /\d/.test(clave) },
            {
                texto: "Distinta de tu usuario, nombre y correo",
                cumple: clave.length > 0 && !datosDelUsuario(form, campo).some(function (dato) {
                    return minuscula.indexOf(dato) !== -1;  // igual que el servidor: no puede contener tus datos
                }),
            },
            { texto: "Que no sea una contraseña común", cumple: clave.length > 0 && CLAVES_COMUNES.indexOf(minuscula) === -1 },
        ];
    }

    function mostrarRequisitosClave(form, campo) {
        var lista = document.getElementById(campo.id + "-requisitos");
        if (!lista) {
            lista = document.createElement("ul");
            lista.id = campo.id + "-requisitos";
            lista.className = "requisitos-clave";
            lista.setAttribute("aria-label", "Requisitos de la contraseña");
            mensajeDe(campo).insertAdjacentElement("afterend", lista);
            // La lista fija de Django (para quien no tiene JavaScript) se reemplaza por esta, que se marca en verde
            var ayuda = document.getElementById(campo.id + "_helptext");
            if (ayuda) {
                ayuda.hidden = true;
            }
        }
        lista.innerHTML = "";
        requisitosClave(form, campo).forEach(function (requisito) {
            var item = document.createElement("li");
            item.textContent = requisito.texto;
            item.className = requisito.cumple ? "cumple" : "";
            item.setAttribute("aria-label", requisito.texto + (requisito.cumple ? ": cumple" : ": falta"));
            lista.appendChild(item);
        });
    }

    // ---------- Reglas de data-validar (mismos mensajes que el servidor) ----------

    var NOMBRE_PERSONA = /^[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]+(?:[ '\-][A-Za-zÁÉÍÓÚÜÑáéíóúüñ]+)*$/;

    var REGLAS = {
        "nombre-persona": function (valor) {
            return NOMBRE_PERSONA.test(limpiarEspacios(valor)) ? "" : "Solo puede tener letras, espacios, guion o apóstrofo.";
        },
        "texto": function (valor, campo) {
            var minimo = Number(campo.getAttribute("data-minimo") || 2);
            var limpio = limpiarEspacios(valor);
            return limpio.length >= minimo && /[0-9A-Za-zÁÉÍÓÚÜÑáéíóúüñ]/.test(limpio)
                ? "" : "Debe tener al menos " + minimo + " caracteres, con letras o números.";
        },
        "usuario": function (valor) {
            return /^[\w.@+\-]+$/.test(valor) ? "" : "El usuario solo puede tener letras, números y los signos @ . + - _ (sin espacios).";
        },
        "rut": function (valor) {
            var limpio = valor.replace(/[.\s\-]/g, "").toUpperCase();
            if (!/^\d{7,8}[0-9K]$/.test(limpio)) {
                return "Escribe un RUT válido, por ejemplo 76.123.456-0.";
            }
            return digitoVerificador(limpio.slice(0, -1)) === limpio.slice(-1) ? "" : "El dígito verificador del RUT no corresponde.";
        },
        "celular": function (valor) {
            var digitos = nueveDigitos(valor);
            return digitos && digitos[0] === "9" ? "" : "Escribe un celular chileno de 9 dígitos que empiece con 9 (ej: 9 1234 5678).";
        },
        "telefono": function (valor) {
            var digitos = nueveDigitos(valor);
            return digitos && /[2-9]/.test(digitos[0]) ? "" : "Escribe un teléfono chileno de 9 dígitos (ej: 2 2345 6789 o 9 1234 5678).";
        },
        "codigo-carta": function (valor) {
            return /^[A-Z]{1,4}[0-9]{0,3}-[0-9]{3}[A-Z]?$/.test(valor.trim().toUpperCase())
                ? "" : "Escribe el código como aparece en la carta, por ejemplo GD01-001.";
        },
        "codigo-expansion": function (valor) {
            return /^[A-Z]{1,4}[0-9]{1,3}[A-Z]?$/.test(valor.trim().toUpperCase())
                ? "" : "Escribe el código de la expansión, por ejemplo GD01 o ST01.";
        },
        "codigo-barras": function (valor) {
            var codigo = valor.replace(/\s/g, "");
            if (!/^\d+$/.test(codigo) || [8, 12, 13, 14].indexOf(codigo.length) === -1) {
                return "El código de barras debe tener 8, 12, 13 o 14 dígitos.";
            }
            return codigoBarrasValido(codigo) ? "" : "El código de barras no es válido (revisa que esté bien escrito).";
        },
        "documento": function (valor) {
            var limpio = limpiarEspacios(valor);
            return /^[A-Za-z0-9][A-Za-z0-9 .\-\/#]*$/.test(limpio) && /\d/.test(limpio)
                ? "" : "Escribe el número del documento (letras, números, guion o barra), ej: F-12345.";
        },
        "id-bandai": function (valor) {
            return /^[A-Za-z0-9\-]{4,30}$/.test(valor.trim()) ? "" : "El ID de Bandai solo puede tener letras, números y guion (4 a 30 caracteres).";
        },
        "fecha-futura": function (valor) {
            return new Date(valor.length === 10 ? valor + "T23:59" : valor) > new Date() ? "" : "La fecha debe ser futura.";
        },
        "fecha-no-futura": function (valor) {
            var hoy = new Date();
            hoy.setHours(23, 59, 59, 999);
            return new Date(valor + "T00:00") <= hoy ? "" : "La fecha no puede ser futura.";
        },
        "fecha-lanzamiento": function (valor) {
            var fecha = new Date(valor + "T00:00"), limite = new Date();
            limite.setFullYear(limite.getFullYear() + 2);
            return fecha.getFullYear() >= 2020 && fecha <= limite
                ? "" : "La fecha de lanzamiento debe estar entre 2020 y dos años más desde hoy.";
        },
        "clave": function (valor, campo) {
            var falta = requisitosClave(campo.form, campo).filter(function (requisito) { return !requisito.cumple; });
            return falta.length ? "La contraseña no cumple: " + falta[0].texto.toLowerCase() + "." : "";
        },
        "confirmar-clave": function (valor, campo) {
            var original = campoDelFormulario(campo.form, campo.name.replace("2", "1"));
            return !original || original.value === valor ? "" : "Las dos contraseñas no coinciden. Escríbelas igual.";
        },
    };

    // ---------- Validación de un campo ----------

    function validable(campo) {
        if (!campo.name || campo.disabled || campo.type === "hidden" || campo.type === "submit" || campo.type === "button") {
            return false;
        }
        return !campo.closest("[hidden]");
    }

    function errorDe(campo) {
        var valor = campo.type === "checkbox" ? (campo.checked ? "on" : "") : campo.value;
        var vacio = campo.type === "file" ? campo.files.length === 0 : !String(valor).trim();

        if (vacio) {
            if (!campo.required) {
                return "";
            }
            if (campo.getAttribute("data-mensaje-requerido")) {
                return campo.getAttribute("data-mensaje-requerido");
            }
            if (campo.type === "checkbox") {
                return "Debes marcar esta casilla para continuar.";
            }
            if (campo.type === "date") {
                return "Elige una fecha en el calendario.";
            }
            if (campo.type === "datetime-local") {
                return "Elige la fecha y la hora en el calendario.";
            }
            return campo.tagName === "SELECT" ? "Elige una opción válida de la lista." : "Completa este campo.";
        }
        if (campo.type === "checkbox" || campo.type === "file") {
            return "";
        }

        var largo = valor.length;
        var maximo = Number(campo.getAttribute("maxlength"));
        var minimo = Number(campo.getAttribute("minlength"));
        if (maximo && largo > maximo) {
            return "Máximo " + maximo + " caracteres (escribiste " + largo + ").";
        }
        if (minimo && largo < minimo) {
            return "Mínimo " + minimo + " caracteres (escribiste " + largo + ").";
        }

        if (campo.type === "number") {
            if (!/^-?\d+$/.test(valor)) {
                return "Escribe un número entero, sin puntos, comas ni letras.";
            }
            var numero = Number(valor);
            if (campo.min !== "" && numero < Number(campo.min)) {
                return "Debe ser " + miles(campo.min) + " o más.";
            }
            if (campo.max !== "" && numero > Number(campo.max)) {
                return "No puede ser más de " + miles(campo.max) + ".";
            }
            var otroNumero = campo.getAttribute("data-no-mayor-que");
            var comparado = otroNumero && campoDelFormulario(campo.form, otroNumero);
            if (comparado && comparado.value !== "" && numero > Number(comparado.value)) {
                return "No puede ser mayor que «" + etiquetaDe(comparado) + "».";
            }
        }
        if (campo.type === "email" && !/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(valor)) {
            return "Escribe un correo válido, por ejemplo nombre@correo.cl.";
        }
        var otraFecha = campo.getAttribute("data-no-despues-de");
        var fechaComparada = otraFecha && campoDelFormulario(campo.form, otraFecha);
        if (fechaComparada && fechaComparada.value && valor > fechaComparada.value) {
            return "La fecha «" + etiquetaDe(campo).toLowerCase() + "» debe ser anterior a «" + etiquetaDe(fechaComparada).toLowerCase() + "».";
        }

        var regla = REGLAS[campo.getAttribute("data-validar")];
        return regla ? regla(valor, campo) : "";
    }

    function mensajeDe(campo) {
        var id = (campo.id || campo.name) + "-mensaje";
        var mensaje = document.getElementById(id);
        if (!mensaje) {
            mensaje = document.createElement("span");
            mensaje.id = id;
            mensaje.className = "campo-mensaje";
            mensaje.setAttribute("aria-live", "polite");
            var despues = campo.type === "checkbox" && campo.nextElementSibling && campo.nextElementSibling.tagName === "LABEL"
                ? campo.nextElementSibling : campo;
            despues.insertAdjacentElement("afterend", mensaje);
            var descrito = (campo.getAttribute("aria-describedby") || "").split(" ").filter(Boolean);
            descrito.push(id);
            campo.setAttribute("aria-describedby", descrito.join(" "));
        }
        return mensaje;
    }

    function revisar(campo) {
        if (!validable(campo)) {
            return true;
        }
        var error = errorDe(campo);
        var mensaje = mensajeDe(campo);
        mensaje.textContent = error;
        campo.classList.toggle("campo-invalido", Boolean(error));
        campo.classList.toggle("campo-valido", !error && campo.value !== "" && campo.type !== "checkbox");
        campo.setAttribute("aria-invalid", error ? "true" : "false");
        if (!error) {
            // El error que mostró el servidor ya no aplica: se oculta
            var delServidor = campo.id && document.getElementById(campo.id + "_error");
            if (delServidor) {
                delServidor.hidden = true;
            }
        }
        if (campo.getAttribute("data-validar") === "clave") {
            mostrarRequisitosClave(campo.form, campo);
        }
        return !error;
    }

    // ---------- Formato automático al escribir ----------

    function formatear(campo, alSalir) {
        var regla = campo.getAttribute("data-validar");
        if (regla === "rut") {
            campo.value = formatearRut(campo.value);
        } else if (regla === "codigo-carta" || regla === "codigo-expansion") {
            campo.value = campo.value.toUpperCase().replace(/\s/g, "");
        } else if (regla === "codigo-barras") {
            campo.value = soloDigitos(campo.value);
        } else if (alSalir && (regla === "celular" || regla === "telefono")) {
            var digitos = nueveDigitos(campo.value);
            if (digitos && !errorDe(campo)) {
                campo.value = formatearTelefono(digitos);
            }
        }
    }

    // ---------- Teléfono con país: solo números y el largo de cada país ----------

    // Chile: 9 dígitos (se muestran como 9 1234 5678). Otros países: hasta 12 dígitos.
    function agruparTelefonoChile(digitos) {
        if (digitos.length <= 1) {
            return digitos;
        }
        if (digitos.length <= 5) {
            return digitos[0] + " " + digitos.slice(1);
        }
        return digitos[0] + " " + digitos.slice(1, 5) + " " + digitos.slice(5);
    }

    function prepararTelefonos(form) {
        form.querySelectorAll(".campo-telefono").forEach(function (grupo) {
            var pais = grupo.querySelector("select");
            var numero = grupo.querySelector("input");
            if (!numero) {
                return;
            }
            var anterior = numero.value;
            function ajustar(evento) {
                var prefijo = pais ? pais.value : "56";
                var maximo = prefijo === "56" ? 9 : 12;
                var cursor = numero.selectionStart === null ? numero.value.length : numero.selectionStart;
                if (evento && evento.inputType === "insertText" && numero.value.replace(/\D/g, "").length > maximo) {
                    // Ya estaba completo: la tecla no entra (no se corre ni se pierde el último dígito)
                    numero.value = anterior;
                    numero.setSelectionRange(cursor - 1, cursor - 1);
                    return;
                }
                var digitosAntes = numero.value.slice(0, cursor).replace(/\D/g, "").length;
                var digitos = numero.value.replace(/\D/g, "");  // letras y símbolos no entran
                if (digitos.length > maximo && digitos.indexOf(prefijo) === 0) {
                    // Pegaron el número con el prefijo del país (ej: +56 9 1234 5678): se quita el prefijo
                    digitos = digitos.slice(prefijo.length);
                    digitosAntes = Math.max(0, digitosAntes - prefijo.length);
                }
                digitos = digitos.slice(0, maximo);
                var texto = prefijo === "56" ? agruparTelefonoChile(digitos) : digitos;
                if (texto === numero.value) {
                    anterior = texto;
                    return;
                }
                numero.value = texto;
                anterior = texto;
                // El cursor queda después del mismo dígito en que estaba
                var posicion = 0;
                var vistos = 0;
                var buscados = Math.min(digitosAntes, digitos.length);
                while (posicion < texto.length && vistos < buscados) {
                    if (/\d/.test(texto[posicion])) {
                        vistos += 1;
                    }
                    posicion += 1;
                }
                if (document.activeElement === numero) {
                    numero.setSelectionRange(posicion, posicion);
                }
            }
            numero.addEventListener("input", ajustar);
            if (pais) {
                pais.addEventListener("change", ajustar);
            }
            ajustar();
        });
    }

    // ---------- Campos que se muestran según otro campo ----------

    function contenedorDe(campo) {
        return campo.closest("p, .campo, td") || campo.parentElement;
    }

    function prepararMostrarSi(form) {
        form.querySelectorAll("[data-mostrar-si]").forEach(function (campo) {
            var partes = campo.getAttribute("data-mostrar-si").split("=");
            var control = campoDelFormulario(form, partes[0]);
            if (!control) {
                return;
            }
            function actualizar() {
                var visible = control.value === partes[1];
                contenedorDe(campo).hidden = !visible;
                campo.disabled = !visible;  // oculto = no se envía ni se valida
                if (!visible) {
                    campo.value = "";
                }
            }
            control.addEventListener("change", actualizar);
            actualizar();
        });
    }

    // ---------- Expansión según el código de la carta ----------

    function prepararExpansionDesdeCodigo(form) {
        form.querySelectorAll("[data-expansion-desde-codigo]").forEach(function (campo) {
            var selector = campoDelFormulario(form, campo.getAttribute("data-expansion-desde-codigo"));
            if (!selector) {
                return;
            }
            var elegidaSola = !selector.value;
            selector.addEventListener("change", function () { elegidaSola = false; });
            campo.addEventListener("input", function () {
                var prefijo = campo.value.toUpperCase().split("-")[0];
                if (!elegidaSola || prefijo.length < 3) {
                    return;
                }
                var opcion = Array.prototype.find.call(selector.options, function (o) {
                    return o.value && o.textContent.trim().toUpperCase().indexOf(prefijo + " ") === 0;
                });
                selector.value = opcion ? opcion.value : "";
            });
        });
    }

    // ---------- Rellenar un campo desde la opción elegida (ej. costo según el producto) ----------

    function prepararRellenos(form) {
        form.querySelectorAll("select[data-rellena]").forEach(function (lista) {
            if (lista.dataset.rellenoListo) {
                return;  // ya preparado (las filas nuevas de un formulario vuelven a llamar esta función)
            }
            lista.dataset.rellenoListo = "1";
            // En los formsets el nombre lleva prefijo: «lineas-0-producto» → «lineas-0-costo_unitario»
            var partes = lista.name.split("-");
            partes[partes.length - 1] = lista.getAttribute("data-rellena");
            var destino = campoDelFormulario(form, partes.join("-"));
            if (!destino) {
                return;
            }
            var propuesto = "";
            function costoElegido() {
                var opcion = lista.options[lista.selectedIndex];
                return opcion ? opcion.getAttribute("data-costo") || "" : "";
            }
            function avisarSinCosto() {
                // Producto elegido que nunca ha tenido costo: se dice en el campo, para que se escriba a mano
                destino.placeholder = lista.value && !costoElegido() ? "Sin costo anterior" : "";
            }
            lista.addEventListener("change", function () {
                var valor = costoElegido();
                // Solo propone si el campo está vacío o tiene lo que propuso antes (no pisa lo que escribió la persona)
                if (!destino.value || destino.value === propuesto) {
                    destino.value = valor;
                    propuesto = valor;
                    destino.dispatchEvent(new Event("input", { bubbles: true }));
                }
                avisarSinCosto();
            });
            avisarSinCosto();
        });
    }

    // ---------- Aviso de duplicados ----------

    function prepararDuplicados(form) {
        form.querySelectorAll("[data-duplicado]").forEach(function (campo) {
            var junto = campo.getAttribute("data-duplicado-junto");
            var campoJunto = junto && campoDelFormulario(form, junto);
            var aviso = document.createElement("span");
            aviso.className = "campo-aviso";
            aviso.setAttribute("aria-live", "polite");
            aviso.hidden = true;
            mensajeDe(campo).insertAdjacentElement("afterend", aviso);

            function consultar() {
                if (!campo.value.trim() || errorDe(campo)) {
                    aviso.hidden = true;
                    return;
                }
                var url = new URL(campo.getAttribute("data-duplicado-url"), window.location.origin);
                url.searchParams.set("tipo", campo.getAttribute("data-duplicado"));
                url.searchParams.set("valor", campo.value);
                if (campoJunto) {
                    url.searchParams.set("junto", campoJunto.value);
                }
                if (campo.getAttribute("data-duplicado-excluir")) {
                    url.searchParams.set("excluir", campo.getAttribute("data-duplicado-excluir"));
                }
                fetch(url, { headers: { "X-Requested-With": "XMLHttpRequest" } })
                    .then(function (respuesta) { return respuesta.ok ? respuesta.json() : { existe: false }; })
                    .then(function (datos) {
                        aviso.hidden = !datos.existe;
                        aviso.textContent = datos.existe ? datos.mensaje + " " : "";
                        if (datos.existe && datos.enlace) {
                            var enlace = document.createElement("a");
                            enlace.href = datos.enlace;
                            enlace.textContent = "Ver";
                            aviso.appendChild(enlace);
                        }
                    })
                    .catch(function () { aviso.hidden = true; });
            }
            campo.addEventListener("change", consultar);
            if (campoJunto) {
                campoJunto.addEventListener("change", consultar);
            }
        });
    }

    // ---------- Preparar cada formulario ----------

    function prepararFormulario(form) {
        var campos = Array.prototype.filter.call(form.elements, function (campo) {
            return campo.name && ["INPUT", "SELECT", "TEXTAREA"].indexOf(campo.tagName) !== -1;
        });
        if (!campos.length) {
            return;
        }
        form.noValidate = true;  // usamos nuestros mensajes en vez de las burbujas del navegador

        campos.forEach(function (campo) {
            // «Tocado»: ya salió del campo o ya intentó enviar. Desde ahí se revisa mientras escribe,
            // así el mensaje se corrige al escribir y no recién al salir (lo que movía el botón al hacer clic).
            campo.addEventListener("input", function () {
                formatear(campo, false);
                var regla = campo.getAttribute("data-validar");
                // El RUT se revisa apenas tiene sus dígitos (incluido el verificador), sin esperar a salir del campo
                var rutCompleto = regla === "rut" && campo.value.replace(/[^0-9kK]/g, "").length >= 8;
                if (campo.dataset.tocado || regla === "clave" || rutCompleto) {
                    revisar(campo);
                }
            });
            campo.addEventListener("change", function () {
                campo.dataset.tocado = "1";
                revisar(campo);
            });
            campo.addEventListener("blur", function () {
                campo.dataset.tocado = "1";
                formatear(campo, true);
                revisar(campo);
            });
            if (campo.getAttribute("aria-invalid") === "true") {
                campo.classList.add("campo-invalido");  // error que vino del servidor
            }
            if (campo.getAttribute("data-validar") === "clave") {
                // Los requisitos se ven desde que entra al campo, antes de escribir
                campo.addEventListener("focus", function () { mostrarRequisitosClave(form, campo); });
            }
        });

        prepararMostrarSi(form);
        prepararTelefonos(form);
        prepararExpansionDesdeCodigo(form);
        prepararRellenos(form);
        prepararDuplicados(form);

        // En fase de captura: si hay errores, la confirmación (confirmaciones.js) ni siquiera se abre
        form.addEventListener("submit", function (evento) {
            campos.forEach(function (campo) { campo.dataset.tocado = "1"; });
            var conError = campos.filter(function (campo) { return !revisar(campo); });
            if (conError.length) {
                evento.preventDefault();
                evento.stopImmediatePropagation();
                conError[0].focus();
            }
        }, true);
    }

    document.addEventListener("DOMContentLoaded", function () {
        document.querySelectorAll("form").forEach(prepararFormulario);
    });

    // Filas agregadas con «Agregar fila» (interfaz.js): también proponen el costo al elegir el producto
    document.addEventListener("emperor:filas-agregadas", function (evento) {
        var form = evento.detail && evento.detail.fila ? evento.detail.fila.closest("form") : null;
        if (form) {
            prepararRellenos(form);
        }
    });


    // Para las pruebas en el navegador y otros scripts
    window.EmperorValidaciones = { formatearRut: formatearRut, errorDe: errorDe, revisar: revisar };
})();
