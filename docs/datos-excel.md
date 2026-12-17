# Qué tiene que generar PrintFlow (a partir del Excel "Impressió 3D Lúcid")

El Excel tiene 3 hojas de trabajos: **RESINA** (1.039 trabajos, 2023–2026), **FDM** (231) y **Delphos**
(43, formato más nuevo), más **Consumibles** (precios €/kg y €/l), **Reparacions** y **càlculs pm**
(coste de prototipo = material + amortización + manipulación).

## Campos de cada trabajo (unión de las tres hojas)
| Campo en la app | Columna Excel | De dónde sale |
|---|---|---|
| Nº | Num / Nº | automático |
| Prioridad (Alta/Mitja/Baixa) | Prioritat / PRIORITY | lo elige quien sube el archivo |
| Nombre | Nom / NAME | nombre del archivo |
| Proyecto (cliente) | Projecte | carpeta del Drive (`LCD Projects\<PROYECTO - código>`) o a mano |
| Fase, Unidad, Kit | FASE / UNIT / KIT (Delphos) | a mano, opcionales (etiquetas) |
| Impresora | Printer / PRINTER | **archivo** (`printer_model`, `machine_type`) |
| Material | Resina / MATERIAL | **archivo** (`filament_settings_id`; en .form, Local API) |
| g / ml | g / ml | **archivo** (`filament used [g]`; en .form, Local API) |
| Tiempo | TIME (Delphos) | **archivo** (`estimated printing time`; en .form, Local API) |
| Coste (€) | Cost (€) | calculado con la tabla de Consumibles |
| Pedido, entrega deseada | Demanat, Entrega desitjada | formulario al subir |
| Iniciado, entrega prevista | Iniciat, Entrega prevista | automático al enviar a la impresora + tiempo estimado |
| Estado | Estat (Fet / En marxa / FAILED) | automático desde la impresora |
| Motivo de fallo | Impressió ("Failed half-way"…) | a mano al marcar fallido |
| Ruta | Ruta / ROUTE | ruta original del archivo |

## Lo que he visto en los archivos reales del Drive
- **ElegooSlicer `.gcode`** (Giga): trae todo en texto: slicer y versión, impresora, boquilla 0.6, material,
  perfil, altura de capa, capas, mm/cm³/g de filamento, tiempo estimado, coste y miniatura. Lectura directa.
- **`.3mf` de ElegooSlicer**: es el proyecto **sin laminar**: trae impresora, material y perfil, pero
  no gramos ni tiempo. Para tener gramos y tiempo hay que soltar el `.gcode`, o que la app lo lamine por línea de comandos.
- **`.3mf` de Cura** (Artillery): confirma que es una **Sidewinder X1** laminada con Cura. Igual: sin gramos ni tiempo.
- **PreForm `.form`**: binario propio de Formlabs. En claro solo se lee la versión de PreForm y la impresora
  (p. ej. `Form4L`, `FRML-4-0`). Volumen, capas y tiempo se sacan con la **Formlabs Local API**
  (`/load-form/` y `/scene/estimate-print-time/`), que también envía (`/scene/print/`) y da el estado (`/devices/`).
  Hoy el equipo escribe los ml en el nombre (`KEYA_11.40ml_261109.form`); la app lo usará como respaldo.
- **`.3mf` de Creality Print 7.3** (K1 Max): igual que los demás, proyecto sin laminar: trae impresora (`Creality K1 Max`),
  boquilla 0.4, material y capa, pero no gramos ni tiempo.

**Conclusión:** casi todo lo que guardáis es `.3mf` sin laminar. Para sacar gramos y tiempo sin pasos extra,
la app laminará el `.3mf` con el slicer por línea de comandos (OrcaSlicer, de la misma familia que ElegooSlicer y
Creality Print) usando la impresora y el material que ya trae el archivo. Si se suelta un `.gcode`, se lee directamente.

## Convención de nombres que ya usáis
`EOGiga1_0.6_<nombre>_<material>_<capa>_<tiempo>.gcode` (ElegooSlicer), `ASX1_...` (Artillery),
`<AAAAMMDD>_<pieza>.form`. La app puede leerla para rellenar campos cuando falte algo.
