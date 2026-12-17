# PrintFlow

Gestor de archivos de impresión 3D para la oficina: sueltas el archivo del slicer en la web,
la app saca los datos, calcula el coste, lo guarda en la base de datos y lo manda a la impresora.

Se ejecuta en un PC de la oficina y todo el mundo entra desde el navegador (red local).

## Plan
1. **Inventario y archivos de muestra**: qué se puede automatizar en cada impresora, archivo de configuración. (en curso)
2. **Núcleo**: web local (Python + FastAPI + SQLite), zona para soltar archivos y carpeta vigilada,
   lectores de `.gcode` (familia Orca: Creality Print, ElegooSlicer, Artillery Studio; Cura) y `.form` (PreForm),
   base de datos, tabla con filtros, cálculo de coste.
   Incluye el **motor de laminado** (OrcaSlicer por línea de comandos para FDM, Formlabs Local API para resina),
   necesario para sacar gramos y tiempo de los `.3mf` sin laminar.
   **Subir un STL con requisitos**: el usuario elige material, impresora, "rígida / estándar / rápida / flexible"
   y tipo de soportes (ninguno, normales, árbol); la app elige uno de **vuestros perfiles exportados del slicer**
   (no genera G-code propio: siempre lamina el slicer real), lamina, enseña la vista previa
   con gramos, tiempo y coste, y al confirmar lo envía.
3. **Envío a impresoras**: conectores Moonraker, OctoPrint y Formlabs Local API, cola y estado en vivo.
4. **Presupuestos y puesta en marcha**: PDF/CSV, servicio en el PC de la oficina, guía para el equipo.

Ver [docs/impresoras.md](docs/impresoras.md) y [config.example.yaml](config.example.yaml).
