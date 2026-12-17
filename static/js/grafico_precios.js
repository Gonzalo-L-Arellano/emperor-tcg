/*
 * Emperor TCG · gráfico del historial de precios (ficha de carta en la tienda y en el inventario).
 *
 * Uso en la plantilla:
 *     {{ datos_grafico|json_script:"datos-grafico" }}
 *     <div class="grafico" data-grafico="datos-grafico" data-estado-inicial="NM"></div>
 *
 * Datos: {"estados": [{"estado": "NM", "nombre": "Near Mint (NM)", "precio": [[fecha ISO, valor], ...],
 *                      "costo": [[fecha ISO, valor], ...] (opcional, solo el dueño)}]}
 * Dibuja escalones: el precio se mantiene hasta el siguiente cambio. Se elige el estado y el rango
 * (7 días, 1 mes, 3 meses, 6 meses, 1 año o todo). Sin JavaScript se ve la tabla de cambios de la página.
 */
(function () {
    "use strict";

    var SVG = "http://www.w3.org/2000/svg";
    var DIA = 24 * 60 * 60 * 1000;
    var RANGOS = [
        { clave: "7d", texto: "7 días", dias: 7 },
        { clave: "1m", texto: "1 mes", dias: 30 },
        { clave: "3m", texto: "3 meses", dias: 91 },
        { clave: "6m", texto: "6 meses", dias: 182 },
        { clave: "1a", texto: "1 año", dias: 365 },
        { clave: "todo", texto: "Todo", dias: null },
    ];
    var MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"];
    var SERIES = [
        { clave: "precio", nombre: "Precio de venta", color: "var(--neon)" },
        { clave: "costo", nombre: "Costo promedio", color: "#16a34a" },
    ];

    function pesos(valor) {
        return "$" + Math.round(valor).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ".");
    }

    function fechaCorta(fecha, largo) {
        var dia = String(fecha.getDate()).padStart(2, "0");
        if (largo) {
            return MESES[fecha.getMonth()] + " " + String(fecha.getFullYear()).slice(2);
        }
        return dia + " " + MESES[fecha.getMonth()];
    }

    function fechaCompleta(fecha) {
        return String(fecha.getDate()).padStart(2, "0") + "/" + String(fecha.getMonth() + 1).padStart(2, "0") + "/" +
            fecha.getFullYear();
    }

    function nodo(nombre, atributos, padre) {
        var elemento = document.createElementNS(SVG, nombre);
        Object.keys(atributos || {}).forEach(function (clave) {
            elemento.setAttribute(clave, atributos[clave]);
        });
        if (padre) {
            padre.appendChild(elemento);
        }
        return elemento;
    }

    function convertir(serie) {
        return (serie || []).map(function (punto) {
            return [new Date(punto[0]).getTime(), punto[1]];
        });
    }

    // Valor vigente en el instante t (último punto con fecha <= t), o null si aún no existía
    function valorEn(puntos, t) {
        var valor = null;
        for (var i = 0; i < puntos.length && puntos[i][0] <= t; i++) {
            valor = puntos[i][1];
        }
        return valor;
    }

    // Puntos dentro del rango: el valor al inicio, los cambios del medio y el valor de ahora
    function recortar(puntos, desde, hasta) {
        if (!puntos.length) {
            return [];
        }
        var inicio = Math.max(desde, puntos[0][0]);
        var resultado = [[inicio, valorEn(puntos, inicio)]];
        puntos.forEach(function (punto) {
            if (punto[0] > inicio && punto[0] < hasta) {
                resultado.push(punto);
            }
        });
        resultado.push([hasta, valorEn(puntos, hasta)]);
        return resultado.filter(function (punto) { return punto[1] !== null; });
    }

    function crearGrafico(contenedor) {
        var fuente = document.getElementById(contenedor.getAttribute("data-grafico"));
        if (!fuente) {
            return;
        }
        var datos = JSON.parse(fuente.textContent);
        var estados = (datos.estados || []).filter(function (estado) { return estado.precio && estado.precio.length; });
        if (!estados.length) {
            contenedor.innerHTML = '<p class="dato">Aún no hay precios registrados.</p>';
            return;
        }
        estados.forEach(function (estado) {
            estado.series = { precio: convertir(estado.precio), costo: convertir(estado.costo) };
        });
        var inicial = contenedor.getAttribute("data-estado-inicial");
        var actual = estados.filter(function (e) { return e.estado === inicial; })[0] || estados[0];
        // Rango inicial: el más corto que muestra toda la historia del estado (máximo 3 meses)
        var antiguedad = (Date.now() - actual.series.precio[0][0]) / DIA;
        var rango = RANGOS.filter(function (r) { return r.dias && r.dias >= antiguedad; })[0] || RANGOS[2];
        if (rango.dias > 91) {
            rango = RANGOS[2];
        }
        var conCosto = estados.some(function (e) { return e.series.costo.length; });

        // Controles
        var controles = document.createElement("div");
        controles.className = "grafico-controles";
        var selectorEstado = null;
        if (estados.length > 1) {
            var etiqueta = document.createElement("label");
            etiqueta.className = "en-linea";
            etiqueta.textContent = "Estado ";
            selectorEstado = document.createElement("select");
            estados.forEach(function (estado) {
                var opcion = document.createElement("option");
                opcion.value = estado.estado;
                opcion.textContent = estado.nombre;
                opcion.selected = estado === actual;
                selectorEstado.appendChild(opcion);
            });
            etiqueta.appendChild(selectorEstado);
            controles.appendChild(etiqueta);
        } else {
            var nombre = document.createElement("strong");
            nombre.textContent = actual.nombre;
            controles.appendChild(nombre);
        }
        var botones = document.createElement("div");
        botones.className = "grafico-rangos";
        botones.setAttribute("role", "group");
        botones.setAttribute("aria-label", "Rango de fechas");
        RANGOS.forEach(function (opcion) {
            var boton = document.createElement("button");
            boton.type = "button";
            boton.textContent = opcion.texto;
            boton.setAttribute("aria-pressed", opcion === rango ? "true" : "false");
            boton.addEventListener("click", function () {
                rango = opcion;
                botones.querySelectorAll("button").forEach(function (b) { b.setAttribute("aria-pressed", "false"); });
                boton.setAttribute("aria-pressed", "true");
                dibujar();
            });
            botones.appendChild(boton);
        });
        controles.appendChild(botones);

        var resumen = document.createElement("p");
        resumen.className = "grafico-resumen";
        var lienzo = document.createElement("div");
        lienzo.className = "grafico-lienzo";
        var tooltip = document.createElement("div");
        tooltip.className = "grafico-tooltip";
        tooltip.hidden = true;
        var leyenda = document.createElement("ul");
        leyenda.className = "grafico-leyenda";
        SERIES.forEach(function (serie) {
            if (serie.clave === "costo" && !conCosto) {
                return;
            }
            var item = document.createElement("li");
            item.innerHTML = '<span style="background:' + serie.color + '"></span>' + serie.nombre;
            leyenda.appendChild(item);
        });

        contenedor.innerHTML = "";
        contenedor.appendChild(controles);
        contenedor.appendChild(resumen);
        contenedor.appendChild(lienzo);
        lienzo.appendChild(tooltip);
        contenedor.appendChild(leyenda);

        if (selectorEstado) {
            selectorEstado.addEventListener("change", function () {
                actual = estados.filter(function (e) { return e.estado === selectorEstado.value; })[0];
                dibujar();
            });
        }

        function dibujar() {
            var hasta = Date.now();
            var primero = actual.series.precio[0][0];
            var desde = rango.dias ? hasta - rango.dias * DIA : primero;
            desde = Math.min(desde, hasta - DIA);
            var visibles = SERIES.map(function (serie) {
                return { serie: serie, puntos: recortar(actual.series[serie.clave], desde, hasta) };
            }).filter(function (v) { return v.puntos.length; });

            // Resumen del rango
            var precios = visibles[0].puntos.map(function (p) { return p[1]; });
            var inicio = precios[0];
            var fin = precios[precios.length - 1];
            var cambio = inicio ? Math.round(100 * (fin - inicio) / inicio) : 0;
            var claseCambio = cambio > 0 ? "variacion-sube" : (cambio < 0 ? "variacion-baja" : "");
            var textoCambio = (cambio > 0 ? "+" : "") + cambio + "%";
            resumen.innerHTML = "<span>Precio actual: <strong>" + pesos(fin) + "</strong></span>" +
                '<span>Variación en el rango: <strong class="' + claseCambio + '">' + textoCambio + "</strong></span>" +
                "<span>Mínimo: <strong>" + pesos(Math.min.apply(null, precios)) + "</strong></span>" +
                "<span>Máximo: <strong>" + pesos(Math.max.apply(null, precios)) + "</strong></span>";
            if (conCosto) {
                var costos = visibles.filter(function (v) { return v.serie.clave === "costo"; })[0];
                var costoActual = costos ? costos.puntos[costos.puntos.length - 1][1] : 0;
                resumen.innerHTML += "<span>Costo promedio: <strong>" + (costoActual ? pesos(costoActual) : "sin registro") +
                    "</strong></span>";
                if (costoActual) {
                    // Igual que en los reportes: sobre el precio sin IVA (19%)
                    var neto = Math.round(fin / 1.19);
                    resumen.innerHTML += "<span>Margen bruto: <strong>" + Math.round(100 * (neto - costoActual) / neto) + "%</strong></span>";
                }
            }

            // Escalas
            var ancho = Math.max(lienzo.clientWidth, 280);
            var alto = 260;
            var margen = { izquierda: 68, derecha: 16, arriba: 12, abajo: 28 };
            var valores = [];
            visibles.forEach(function (v) { v.puntos.forEach(function (p) { valores.push(p[1]); }); });
            var minimo = Math.min.apply(null, valores);
            var maximo = Math.max.apply(null, valores);
            var holgura = (maximo - minimo) * 0.12 || Math.max(maximo * 0.1, 100);
            minimo = Math.max(0, minimo - holgura);
            maximo = maximo + holgura;
            function x(t) {
                return margen.izquierda + (t - desde) / (hasta - desde) * (ancho - margen.izquierda - margen.derecha);
            }
            function y(valor) {
                return margen.arriba + (1 - (valor - minimo) / (maximo - minimo)) * (alto - margen.arriba - margen.abajo);
            }

            var viejo = lienzo.querySelector("svg");
            if (viejo) {
                viejo.remove();
            }
            var svg = nodo("svg", { viewBox: "0 0 " + ancho + " " + alto, role: "img",
                "aria-label": "Historial de precios de " + actual.nombre });
            lienzo.insertBefore(svg, tooltip);

            // Guías horizontales con montos
            for (var i = 0; i <= 4; i++) {
                var valor = minimo + (maximo - minimo) * i / 4;
                nodo("line", { x1: margen.izquierda, x2: ancho - margen.derecha, y1: y(valor), y2: y(valor),
                    "class": "grafico-guia" }, svg);
                var texto = nodo("text", { x: margen.izquierda - 8, y: y(valor) + 4, "text-anchor": "end",
                    "class": "grafico-eje" }, svg);
                texto.textContent = pesos(valor);
            }
            // Fechas abajo
            var largo = (hasta - desde) > 120 * DIA;
            for (var j = 0; j <= 4; j++) {
                var t = desde + (hasta - desde) * j / 4;
                var etiquetaFecha = nodo("text", { x: x(t), y: alto - 6, "class": "grafico-eje",
                    "text-anchor": j === 0 ? "start" : (j === 4 ? "end" : "middle") }, svg);
                etiquetaFecha.textContent = fechaCorta(new Date(t), largo);
            }

            // Líneas en escalones
            visibles.forEach(function (v) {
                var d = "";
                v.puntos.forEach(function (punto, indice) {
                    if (indice === 0) {
                        d += "M" + x(punto[0]) + "," + y(punto[1]);
                    } else {
                        d += " H" + x(punto[0]) + " V" + y(punto[1]);
                    }
                });
                if (v.serie.clave === "precio") {
                    var area = d + " V" + y(minimo) + " H" + x(v.puntos[0][0]) + " Z";
                    nodo("path", { d: area, style: "fill:" + v.serie.color, "class": "grafico-area" }, svg);
                }
                nodo("path", { d: d, style: "stroke:" + v.serie.color, "class": "grafico-linea" }, svg);
            });

            // Cursor y tooltip al pasar el mouse (o el dedo)
            var cursor = nodo("line", { y1: margen.arriba, y2: alto - margen.abajo, "class": "grafico-cursor",
                visibility: "hidden" }, svg);
            var puntosActivos = visibles.map(function (v) {
                return nodo("circle", { r: 4.5, style: "fill:" + v.serie.color, "class": "grafico-punto-activo",
                    visibility: "hidden" }, svg);
            });
            var zona = nodo("rect", { x: margen.izquierda, y: margen.arriba, width: ancho - margen.izquierda - margen.derecha,
                height: alto - margen.arriba - margen.abajo, fill: "transparent" }, svg);

            function mostrar(evento) {
                var caja = svg.getBoundingClientRect();
                var px = (evento.clientX - caja.left) * ancho / caja.width;
                var t = desde + (px - margen.izquierda) / (ancho - margen.izquierda - margen.derecha) * (hasta - desde);
                t = Math.min(Math.max(t, desde), hasta);
                var lineas = ["<strong>" + fechaCompleta(new Date(t)) + "</strong>"];
                cursor.setAttribute("x1", x(t));
                cursor.setAttribute("x2", x(t));
                cursor.setAttribute("visibility", "visible");
                visibles.forEach(function (v, indice) {
                    var valorT = valorEn(v.puntos, t);
                    if (valorT === null) {
                        puntosActivos[indice].setAttribute("visibility", "hidden");
                        return;
                    }
                    puntosActivos[indice].setAttribute("cx", x(t));
                    puntosActivos[indice].setAttribute("cy", y(valorT));
                    puntosActivos[indice].setAttribute("visibility", "visible");
                    lineas.push(v.serie.nombre + ": " + pesos(valorT));
                });
                tooltip.innerHTML = lineas.join("<br>");
                tooltip.hidden = false;
                var izquierda = (x(t) / ancho) * caja.width;
                tooltip.style.left = Math.min(izquierda + 12, caja.width - tooltip.offsetWidth - 4) + "px";
                tooltip.style.top = "8px";
            }
            function ocultar() {
                tooltip.hidden = true;
                cursor.setAttribute("visibility", "hidden");
                puntosActivos.forEach(function (p) { p.setAttribute("visibility", "hidden"); });
            }
            zona.addEventListener("pointermove", mostrar);
            zona.addEventListener("pointerdown", mostrar);
            zona.addEventListener("pointerleave", ocultar);
        }

        dibujar();
        var espera;
        window.addEventListener("resize", function () {
            clearTimeout(espera);
            espera = setTimeout(dibujar, 150);
        });
    }

    function dibujarPendientes() {
        document.querySelectorAll("[data-grafico]:not([data-grafico-listo])").forEach(function (contenedor) {
            contenedor.setAttribute("data-grafico-listo", "");
            crearGrafico(contenedor);
        });
    }

    document.addEventListener("DOMContentLoaded", dibujarPendientes);
    // Los filtros que se aplican sin recargar traen un gráfico nuevo (static/js/filtros.js)
    document.addEventListener("contenido-actualizado", dibujarPendientes);
})();
