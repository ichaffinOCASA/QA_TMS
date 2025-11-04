TMS Sync Timer (Selenium)

Objetivo: medir tiempos de arranque/login del portal TMS y el tiempo de sincronización por cada Nro de transporte usando Selenium.

Qué mide
- Tiempo de carga de login: `driver.get(login)` hasta que el formulario es visible.
- Tiempo de login: click en "Ingresar" hasta que se ve el menú principal.
- Tiempo de navegación a Transportes: hasta ver el botón "Sincronizar Transporte".
- Tiempo de sincronización por Nro: desde confirmar en el modal hasta que finaliza (toast de éxito/error o fin de spinner). 

Archivos
- `__QA_TMS/tms_sync_timer.py`: runner principal.
- `__QA_TMS/tms_config.ini`: configuración (URLs, credenciales, selectores, transportes).
- `__QA_TMS/requirements.txt`: dependencias Python.
- Salidas: `__QA_TMS/results/sync_times.csv` y `__QA_TMS/results/sync_times.json`.

Uso rápido
1) Crear venv e instalar deps:
   - `python -m venv .venv`
   - `.venv\\Scripts\\activate`
   - `pip install -r __QA_TMS\\requirements.txt`

2) Editar `__QA_TMS/tms_config.ini` con:
   - URLs del portal (`url_login`, `url_transports`).
   - Usuario/clave.
   - Lista `transport_numbers` (CSV) o archivo `transport_numbers_file`.
   - Si hace falta, ajustar selectores en `[selectors]`.

3) Ejecutar:
   - `python __QA_TMS\\tms_sync_timer.py --config __QA_TMS\\tms_config.ini`

Notas importantes
- El script incluye selectores por defecto razonables; ajusta los de login y el botón/modal de "Sincronizar" si el DOM cambia.
- Para la detección de fin de sincronización, se intenta primero un toast con textos típicos y, si no aparece, se usa la desaparición del estado "Sincronizando"/spinner y que el botón vuelva a estar clickeable.
- Puedes forzar el criterio de fin con `sync.finish_selector` o `sync.finish_text_contains` en la config.
