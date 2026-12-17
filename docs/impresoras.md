# Inventario de impresoras y slicers

| Impresora | Tipo | Slicer oficial | Archivo | Envío por red | Estado |
|---|---|---|---|---|---|
| Formlabs Form 2 | Resina (SLA) | PreForm | `.form` | Formlabs Local API (PreForm Server) | IP en config.yaml |
| Formlabs Form 3 | Resina (SLA) | PreForm | `.form` | Formlabs Local API | IP en config.yaml |
| Formlabs Form 4L (FuturisticHawk) | Resina (MSLA) | PreForm 3.65 | `.form` | Formlabs Local API | IP en config.yaml |
| Elegoo OrangeStorm Giga | FDM | ElegooSlicer 1.5 (confirmado) | `.gcode` | Klipper / Moonraker (API HTTP) | IP en config.yaml |
| Creality K1 Max | FDM | Creality Print 7.3 (confirmado) | `.gcode` | Moonraker si se activa el modo root; sin root, protocolo propio de Creality Print | Root aprobado; IP en config.yaml |
| Artillery Sidewinder X1 | FDM | Cura (confirmado en vuestros archivos) | `.gcode` | Sin red: Raspberry Pi + OctoPrint por USB, o exportar a SD | Sin red |

## Qué hace falta de cada impresora
- IP fija en la red de la oficina (o reserva DHCP).
- Para Moonraker: nada más si no tiene contraseña; si la tiene, la API key.
- Para Formlabs: PreForm Server instalado en el PC donde corra PrintFlow.
- Para la Artillery: decidir si se compra una Raspberry Pi (unos 60–80 €) o se queda en "exportar a SD".

## Archivos de muestra
Poner en `samples/` uno o dos archivos reales de cada slicer (gcode de Creality Print, ElegooSlicer,
Artillery Studio/Cura y un `.form` de PreForm). Sirven para escribir y probar los lectores.

## Fuentes
- Formlabs Local API (spec v0.8): https://formlabs-dashboard-api-resources.s3.amazonaws.com/formlabs-local-api-v0.8.0.html
- Formlabs Local API: https://formlabs.com/support/Formlabs-Local-API/
- OrangeStorm Giga (Klipper): https://simplyprint.io/compatibility/elegoo-orangestorm-giga
- K1 Max y Moonraker: https://simplyprint.io/setup-guide/creality/k1-max.md
- ElegooSlicer: https://github.com/ELEGOO-3D/ElegooSlicer
- Artillery Studio: https://wiki.artillery3d.com/en/software
