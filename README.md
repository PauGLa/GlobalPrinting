# PrintFlow

Gestor de archivos de impresión 3D para la oficina: sueltas el archivo del slicer en la web,
la app saca los datos, calcula el coste, lo guarda en la base de datos y lo manda a la impresora.

Se ejecuta en un PC de la oficina y todo el mundo entra desde el navegador (red local).

## Plan
1. **Inventario y archivos de muestra**: qué se puede automatizar en cada impresora, archivo de configuración. (hecho)
2. **Núcleo** (en curso): web local (Python + FastAPI + SQLite), zona para soltar archivos y carpeta vigilada,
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

## Cómo arrancarlo (Windows)
1. Instala Python 3.11 o superior desde python.org (marca "Add Python to PATH").
2. Descarga este repositorio (GitHub Desktop) y copia `config.example.yaml` como `config.yaml` con las IPs reales.
3. Doble clic en `iniciar.bat`. La primera vez instala lo necesario.
4. Abre `http://localhost:8080` en ese PC, o `http://IP-DEL-PC:8080` desde cualquier ordenador de la oficina.

Archivos que se dejen en la carpeta `entrada/` se importan solos y pasan a `entrada/importados/`.

## Para los compañeros
Abren `http://IP-DEL-PC:8080` y pulsan **Instalar en mi PC**: se descarga un `.bat` que crea un acceso
directo "PrintFlow" en el escritorio que abre la app en su propia ventana (Edge en modo aplicación).
No instala nada más; todos trabajan sobre el mismo servidor y la misma base de datos.

## Qué hace ya
- Lee `.gcode` (ElegooSlicer, Creality Print, OrcaSlicer, Cura), `.3mf` (familia Orca y Cura), `.form` (PreForm) y `.stl`.
- Detecta impresora y material, calcula el coste como el Excel (material + amortización 2x + mano de obra 80 €/h,
  más energía, fallo y margen configurables), avisa de duplicados y guarda la miniatura.
- Web (tema oscuro): al subir un archivo pide proyecto, impresora, material y observaciones; en un STL además
  tipo de pieza y soportes, y no deja añadirlo hasta que está todo. Lista con pestañas por estado, ficha editable, CSV.
- Dos apartados: **Cola de impresión** (trabajos activos agrupados por impresora, con horas en cola) y **Registro**
  (toda la base de datos en tabla, filtros por estado, impresora, proyecto y fechas, totales, exportar, y actividad reciente).
  Cada trabajo guarda su historial: quién lo subió, cambios de estado (con motivo de fallo) y ediciones.
- Al abrir pregunta "Imprimir un archivo" o "Ver los trabajos".
- Proyectos: se leen las subcarpetas de `LCD Projects` del Drive (Google Drive para escritorio, `server.projects_folders`).
- Visor 3D único para todas las impresoras (three.js, incluido en `static/vendor`): cama y volumen de cada máquina,
  laminado del gcode capa a capa, y pieza (STL/3MF) que se puede mover y girar; la posición se guarda para laminar.
- La carpeta vigilada solo acepta archivos ya laminados (gcode, 3mf, form); los STL solo desde la web.
- Ordena los archivos en `data/files/{proyecto}/{tecnología}/{material}/` (configurable).

## Importar el Excel antiguo
Registro > **Importar Excel** (o `python -m printflow.import_excel "Impressió 3D Lúcid.xlsx"`). Lee las hojas RESINA, FDM y
Delphos; se puede repetir sin duplicar filas.

## Pruebas
```
pip install -r requirements-dev.txt
PRINTFLOW_SAMPLES=ruta/a/archivos/de/muestra pytest
```
Las pruebas con archivos reales se saltan si no están las muestras (no se suben al repositorio).
