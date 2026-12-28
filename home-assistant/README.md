# Home Assistant + escenas de Smart Life

Tus escenas de Smart Life se activan en Home Assistant con el servicio `scene.turn_on`. La app puede
llamarlas **directamente** (recomendado, sin scripts) o a través de los scripts incluidos.

| Escena en Smart Life / HA | Entidad esperada | Acción en Barredora OS |
| --- | --- | --- |
| Barredora ARRIBA | `scene.barredora_arriba` | `forward` (avanzar) |
| Barredora ABAJO | `scene.barredora_abajo` | `backward` (retroceder) |
| Barredora IZQUIERDA | `scene.barredora_izquierda` | `turn_left` |
| Barredora DERECHA | `scene.barredora_derecha` | `turn_right` |
| Barredora PAUSA/REANUDAR | `scene.barredora_pausa_reanudar` | `pause` |
| Barredora HOME | `scene.barredora_home` | `dock` (volver a la base) |
| Barredora AUTO | `scene.barredora_auto` | `auto` |
| Barredora PIN | `scene.barredora_pin` | `spot` (punto) |
| Barredora ALREDEDOR | `scene.barredora_alrededor` | `edge` (borde/alrededor) |

> Los IDs pueden variar si Home Assistant añadió un sufijo (`_2`) o si renombraste la entidad.
> Compruébalos en **Herramientas para desarrolladores → Estados**, filtrando por `barredora`.

## Opción A — Sin scripts (recomendada)

1. En Home Assistant, prueba primero una escena en **Herramientas para desarrolladores → Acciones**:
   servicio `scene.turn_on`, destino `scene.barredora_arriba`. La barredora debe moverse.
2. En Barredora OS: **Configuración → Control IR → Home Assistant**.
3. Sustituye el **Mapa de comandos (JSON)** por el contenido de
   [`app_commands_scenes.json`](app_commands_scenes.json) (ajusta los `entity_id` si hiciera falta).
4. Ajusta la **Espera entre comandos** a `0.8–1.5 s` si las escenas van por la nube de Smart Life.
5. **Desactiva «Enviar pausa antes de cada misión»** si la barredora ya está en pausa/reposo: la
   escena `PAUSA/REANUDAR` es un interruptor y, si la barredora ya estaba pausada, podría reanudar
   una limpieza en lugar de detenerla. Deja la barredora pausada manualmente antes de lanzar la misión.
6. Guarda y prueba en **Panel → Control manual**.

## Opción B — Con scripts (mapa JSON por defecto de la app)

1. Copia el contenido de [`scripts_barredora.yaml`](scripts_barredora.yaml) al final de
   `/config/scripts.yaml` de Home Assistant (sin la clave `script:`), o crea los scripts desde la
   interfaz con los mismos IDs.
2. Recarga scripts: **Herramientas para desarrolladores → YAML → Recargar scripts**.
3. Comprueba que existen `script.barredora_adelante`, `script.barredora_atras`, etc.
4. En la app deja el mapa JSON por defecto (llama a `script.turn_on` con esos `entity_id`).
5. Desactiva «Enviar pausa antes de cada misión» y deja la barredora pausada antes de probar.

## Prueba manual recomendada

1. Barredora despierta, en pausa/reposo y visible por la cámara.
2. Pulsa **Avanzar**, **Izquierda** y **Derecha**: deben moverse/girar en el sentido correcto.
3. Pulsa **Volver a la base**.
4. Comprueba **AUTO**, **Punto** y **Borde**. Las misiones usan `auto` (AUTO supervisado), `spot`
   (Limpieza por punto) y `dock`; `edge` solo se usa desde el control manual (si ALREDEDOR no es
   la limpieza de borde, cambia solo la acción `edge`).
5. Lanza una misión pequeña con supervisión y la **Parada de emergencia** a mano.

## Nota sobre PAUSA/REANUDAR

La escena es un *toggle*: si la barredora está limpiando, la pausa; si está en pausa, la reanuda.
Por eso la app no puede saber si enviar `pause` la detendrá o la reanudará. Durante las primeras
pruebas:

- Deja **«Enviar pausa antes de cada misión» desactivado** y pausa la barredora manualmente.
- Si se pierde el marcador o pulsas la parada de emergencia, la app envía `pause`; comprueba que la
  barredora queda detenida. Si se reanudara, usa el botón físico o el mando original como parada de
  seguridad.
- Al pulsar **Cancelar y volver a la base**, la app envía `dock` (`scene.barredora_home`) para que la
  barredora regrese al cargador en lugar de quedarse pausada.
