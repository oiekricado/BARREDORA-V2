# Barredora OS

**Control visual inteligente para tu barredora.** Una app web autoalojada que usa la cámara del
servidor, OpenCV y un marcador ArUco para localizar la barredora, dividir el piso en zonas, planificar
rutas de cobertura eficientes y controlarla mediante su mando IR (Smart Life vía Home Assistant o un
puente ESP32 local).

> Incluye un **modo simulación** completo: la cámara, la barredora y el marcador ArUco son virtuales,
> así que puedes desplegar la app en Coolify y probar todo el flujo (zonas, rutas, misiones, pausas,
> parada de emergencia, horarios e historial) antes de conectar hardware real.

![Panel de control de Barredora OS](docs/screenshots/dashboard.png)

## Contenido

- [Qué hace](#qué-hace)
- [Cómo funciona](#cómo-funciona)
- [El control remoto y sus funciones](#el-control-remoto-y-sus-funciones)
- [Antes de usarla con hardware real](#antes-de-usarla-con-hardware-real)
- [Inicio rápido en local](#inicio-rápido-en-local)
- [Despliegue en Coolify](#despliegue-en-coolify)
- [Guía de uso de la interfaz](#guía-de-uso-de-la-interfaz)
- [Conectar tu cámara real y calibrar](#conectar-tu-cámara-real-y-calibrar)
- [Control IR: Smart Life / Home Assistant / ESP32](#control-ir-smart-life--home-assistant--esp32)
- [API y variables de entorno](#api-y-variables-de-entorno)
- [Desarrollo, pruebas y CI](#desarrollo-pruebas-y-ci)
- [Estructura del repositorio](#estructura-del-repositorio)
- [Limitaciones, seguridad y siguientes pasos](#limitaciones-seguridad-y-siguientes-pasos)

---

## Qué hace

- **Localización en metros reales**: detecta un marcador ArUco (`DICT_4X4_50`) sobre la barredora y
  lo sitúa en el piso mediante una homografía de 4 puntos. La orientación se obtiene del propio
  marcador, sin sensores adicionales.
- **Zonas de limpieza y zonas de evitar**: dibuja polígonos directamente sobre la imagen de la cámara.
  Las zonas de evitar (planta, mascotas, cables…) se rodean automáticamente con un margen de
  seguridad; las zonas de limpieza no pueden solaparse.
- **Planificador de rutas a medida**: dentro de cada zona genera franjas paralelas alternadas
  (*boustrophedon*) orientadas según el eje más largo, las recorta contra obstáculos y conecta todo
  con A* sobre una rejilla de ocupación. El resultado es una ruta con estadísticas de distancia,
  superficie, franjas y tiempo estimado.
- **Estrategias supervisadas AUTO y Punto (PIN)**: la barredora limpia con su propia función
  (**AUTO** o **Punto**); la app solo usa las escenas direccionales (girar/retroceder) como
  guardia cuando la barredora se acerca a una **zona de evitar**, y al terminar el tiempo
  configurado envía volver a la base. La estrategia «Ruta por zonas» sigue disponible en
  Configuración. **Cancelar misión** envía la barredora a la base; la **parada de emergencia**
  mantiene la pausa de seguridad. También puedes iniciar sin que el marcador esté visible
  (`allow_start_without_marker`, activado por defecto): la misión espera a detectarlo.
- **Control en lazo cerrado con visión**: durante la misión la app compara la pose ArUco con el
  siguiente punto de la ruta y decide girar a izquierda/derecha o avanzar. Si el marcador se pierde
  más de un tiempo configurable, **pausa la misión y envía Play/Pausa**.
- **Control IR flexible**:
  - **Simulación** (sin hardware).
  - **Home Assistant** por REST: reutiliza tu control IR de Smart Life con scripts o servicios.
  - **Puente ESP32 IR** por HTTP local, con firmware incluido para aprender los códigos RAW de tu
    mando y emitirlos sin nube.
- **Alertas por WhatsApp (Evolution API)**: envía un mensaje cuando la limpieza se pausa manualmente
  o por pérdida del marcador ArUco, con motivo, misión, duración y hora local.
- **Visión robusta a distancia**: la hoja imprimible del marcador se genera de 8 a 18 cm (15 cm
  por defecto) y, si el marcador se pierde de cerca, el detector reintenta a 2× solo en un ROI
  alrededor de su última posición (sin reescalar el frame completo, para no hundir los FPS). Con
  más resolución de cámara (`CAMERA_WIDTH=1280`, `CAMERA_HEIGHT=720` o 1920×1080) se gana bastante
  alcance.
- **Panel en tiempo real**: video MJPEG con overlay (zonas, ruta, robot, objetivo), pose, estado de
  la misión, cobertura, pausa/reanudar/cancelar, control manual tipo D-pad y **parada de
  emergencia** siempre visible.
- **Horarios**: limpiezas automáticas por día y hora, con zona horaria configurable, estado
  activo/inactivo y botón «Ejecutar ahora».
- **Historial**: cada misión queda registrada en SQLite con duración, recorrido real, cobertura,
  franjas, zonas, origen y mensaje.
- **Ahorro de energía**: cuando nadie usa la app (pestaña cerrada u oculta) la cámara, el detector
  ArUco y la codificación de video se detienen por completo; el servidor despierta solo al abrir o
  usar la app, al enviar comandos o unos segundos antes de un horario programado. Una misión activa
  nunca se duerme.
- **Listo para autoalojar**: Dockerfile multi-etapa, `docker-compose.yml` para Coolify, volumen
  persistente, healthcheck, login con contraseña única y cookie HttpOnly firmada, PWA instalable.

| Zonas y rutas | Configuración y calibración |
| --- | --- |
| ![Zonas y rutas](docs/screenshots/zonas.png) | ![Calibración](docs/screenshots/calibracion.png) |

## Cómo funciona

```text
                         ┌──────────────────────────────────────────────┐
 Cámara (USB / RTSP /    │  Backend FastAPI (1 proceso, 1 hilo de control) │
 HTTP) o cámara simulada │                                              │
        │                │  OpenCV ArUco ──► pose (x, y, yaw) en metros  │
        └───────────────►│        │                                     │
                         │        ▼                                     │
                         │  Motor de misión ◄── Ruta (Shapely + A*)     │
                         │        │                                     │
                         │        ▼                                     │
                         │  Pasarela de comandos (cooldown global)      │
                         └────────┼─────────────────────────────────────┘
                                  ▼
              ┌───────────────────┼────────────────────┐
              ▼                   ▼                    ▼
        Simulación       Home Assistant REST     Puente ESP32 IR
      (barredora virtual)  (scripts / remote)    (HTTP local, códigos RAW)
              │                   │                    │
              └───────────────────┴────────────────────┘
                                  ▼
                         Barredora + control IR
                                  │
                                  └──► la cámara vuelve a leer la pose (lazo cerrado)
```

1. **Captura**: un hilo lector mantiene siempre el último frame de la cámara (o se genera en modo
   simulación). El bucle de control procesa a los FPS configurados (6–8 fps recomendados).
2. **Percepción**: se detecta el marcador configurado, se filtra por tamaño mínimo con histéresis y,
   si falla un frame aislado, se mantiene la última pose hasta 0.6 s para evitar parpadeo. En caso
   de pérdida reciente se reintenta en un ROI 2× con realce de contraste/bordes; la pose se suaviza
   con EMA y se transforma a coordenadas del piso con la homografía de calibración.
3. **Planificación**: el planificador recorta cada zona de limpieza por el margen interior y las
   zonas de evitar, calcula franjas paralelas al eje más largo y las une con A* y suavizado por
   línea de visión.
4. **Ejecución**: el motor de misión decide el siguiente comando (`turn_left`, `turn_right`,
   `forward`) según el error de rumbo y la distancia al objetivo. Todos los envíos pasan por una
   pasarela con *cooldown* global y registro de actividad.
5. **Seguridad**: si el ArUco no se detecta durante `lost_timeout_s`, se pausa la misión y se envía
   Play/Pausa. La parada de emergencia cancela la misión y envía la pausa inmediatamente (ignorando
   el cooldown). El contenedor sigue sirviendo la interfaz aunque la cámara se desconecte.
6. **Interfaz**: React + Vite consumen la API REST, el stream MJPEG y sondean `/api/state` cada
   500 ms. El backend sirve el frontend compilado en el mismo puerto (8000).

### Ahorro de energía y rendimiento

Pensado para servidores pequeños o compartidos:

- **Hibernación automática** (`power_save_enabled`, activada por defecto): si no hay peticiones a
  la API durante `idle_sleep_after_s` segundos (30 s por defecto) y no hay ninguna misión activa,
  el bucle de control detiene la cámara (en webcam USB libera el dispositivo), deja de detectar
  ArUco, no renderiza overlay ni codifica JPEG y se queda esperando con consumo mínimo. El hilo del
  planificador sigue vivo comprobando horarios cada 5 s.
- **Despertar manual**: abrir la Web, iniciar sesión, calibrar, editar zonas, usar el control
  manual o cualquier llamada autenticada a la API reinicia el temporizador y, si estaba dormido,
  arranca la cámara de nuevo. El panel muestra «Conectando con la cámara…» durante 1–3 s.
- **Despertar por horario**: `schedule_prewake_s` (25 s por defecto) antes de cada horario
  programado la cámara se enciende sola para abrir el dispositivo y detectar el marcador; a la hora
  exacta se despierta el runtime si hiciera falta y se lanza la misión sin depender de que la web
  esté abierta. Si falla un intento (red/IR), se reintenta en los siguientes ticks mientras siga
  dentro de la ventana del horario.
- **Pestaña oculta**: al pasar la pestaña a segundo plano se pausa el sondeo y se retira el stream
  MJPEG; al volver, se reanuda automáticamente. Si cierras el navegador, el servidor hiberna tras
  el tiempo configurado.
- **Misiones activas**: mientras una misión está en marcha o pausada, la hibernación nunca se
  activa, aunque cierres el navegador.
- **Otras optimizaciones**: el lector de cámara descarta frames con `grab()` y solo decodifica a
  `camera_fps × 1.25` (no a los 30 fps nativos); en webcams USB pide formato **MJPG** para que
  720p/1080p no se saturen por ancho de banda USB; el overlay pinta las zonas por ROI y dibuja el
  resto directamente (sin copias ni mezclas a pantalla completa por elemento); los JPEG se
  codifican bajo demanda y solo cuando hay un stream o snapshot que los pide (con caché por frame);
  OpenCV usa 1 hilo por defecto (`CV2_NUM_THREADS=1`). En Configuración → Ahorro de energía puedes
  ajustar el interruptor, los segundos de espera y la anticipación de horarios.

Recomendaciones según tu servidor: con un CPU modesto deja `camera_fps` en 6–8 y usa
`CAMERA_WIDTH=1280`, `CAMERA_HEIGHT=720`; si el stream baja de 5 fps, prueba `camera_fps=6` o baja
a 960×540 (con marcador de 18 cm). Evita dejar el panel abierto en primer plano sin necesidad. Si
consumes solo la API o el stream MJPEG sin el panel web, la hibernación se activará igualmente
tras la inactividad; desactívala (`POWER_SAVE_ENABLED=false` o desde Configuración) o sondea
`/api/state` periódicamente si necesitas la cámara siempre encendida.

### Estrategias de limpieza: AUTO supervisado, Punto y Ruta por zonas

En **Configuración → Limpieza, navegación y seguridad → Estrategia de limpieza** eliges entre dos
formas de trabajar. En Docker/Coolify el valor inicial es `auto_guard`; en ejecución local sin
variables es `route`.

**AUTO supervisado (`cleaning_mode=auto_guard`)** — pensado para dejar que la barredora limpie con
su propia función AUTO y usar las flechas solo como protección:

1. Al pulsar **Iniciar AUTO supervisado**, la app envía únicamente la escena `auto` (no envía
   `pause` inicial). La barredora empieza su limpieza AUTO normal.
2. La app sigue la pose ArUco. Mientras la barredora está lejos de las zonas de evitar **no envía
   ningún comando direccional**.
3. Si detecta que se acerca a una zona de evitar (a `radio + margen_evitar + guard_margin_m`), envía
   `turn_left`/`turn_right` para girarla hacia fuera; si entra en la franja de peligro, envía
   `backward`. Estos comandos salen con origen **«Guardia»** en la actividad reciente. El margen
   se ajusta con **Margen de guardia (m)** (0.20 m por defecto).
4. La misión termina cuando se cumple la **Duración de AUTO** (`auto_clean_duration_min`, 20 min por
   defecto); entonces envía `dock` si «Volver a la base al terminar» está activo.
5. **Cancelar y volver a la base** (botón de cancelar misión) envía `dock` en lugar de pausar. La
   **parada de emergencia** sigue enviando `pause` para detener la barredora en el sitio.
6. **Pausar** detiene la barredora (envía `pause`) y **Reanudar** vuelve a enviar `auto`. Si se
   pierde el marcador más de `lost_timeout_s`, se pausa por seguridad y se envía `pause`.
7. El historial guarda modo, duración, recorrido, intervenciones de guardia y zonas de evitar.

**Limpieza por punto (`cleaning_mode=spot`)** — misma lógica supervisada, pero la barredora limpia
con su función **Punto (PIN)** (escena `spot`). Al iniciar/reanudar se envía `spot`; la guardia de
zonas de evitar, la pausa por marcador perdido y el regreso a la base funcionan igual. La duración
se ajusta con **Duración de Punto** (`spot_clean_duration_min`, 5 min por defecto).

**Iniciar sin ver el marcador (`allow_start_without_marker`)** — activado por defecto en
**Configuración → Limpieza, navegación y seguridad → Permitir iniciar sin ver el marcador ArUco**.
Si no se ve el marcador al pulsar iniciar:

- AUTO y Punto arrancan normalmente y quedan como **«esperando marcador ArUco»**; no se pausan por
  `lost_timeout_s` hasta que el marcador aparece por primera vez. La guardia de zonas de evitar se
  activa en cuanto se detecta. Al terminar la duración, la misión completa y envía `dock` aunque
  nunca haya visto el marcador.
- Ruta calcula el recorrido **desde la base** y espera a detectar el marcador antes de enviar
  comandos de conducción. Conviene usarlo solo con la barredora en la base.
- Una vez visto el marcador, si se pierde más de `lost_timeout_s` se aplica la pausa de seguridad
  normal. Si desactivas la opción, el botón de inicio vuelve a exigir el marcador visible.

> Importante: esta estrategia necesita que las flechas del mando (o las escenas equivalentes)
> **tengan efecto mientras la barredora está en modo AUTO**. En algunos robots las flechas solo
> funcionan en pausa/reposo; si tu modelo las ignora durante AUTO, la guardia no podrá desviarlo y
> conviene usar la estrategia de ruta por zonas. Pruébalo primero con supervisión y la parada de
> emergencia a mano. Si la barredora se aleja más allá de lo que la cámara detecta, se pausa por
> seguridad (por eso el marcador grande y la resolución alta son importantes).

**Ruta por zonas (`cleaning_mode=route`)** — la app calcula las franjas y conduce la barredora con
`forward`, `turn_left`, `turn_right` durante toda la misión, usando las zonas de limpieza
seleccionadas y rodeando las de evitar. Es la estrategia que usan las pruebas de ruta y el
planificador descrito arriba.

En el panel, la tarjeta de misión y las estadísticas cambian según la estrategia: con AUTO o Punto
supervisado verás **Guardia** (intervenciones), **Tiempo AUTO/Punto** y **Zonas de evitar** en
lugar de cobertura y franjas. En **Zonas y rutas** no se calcula vista previa de ruta cuando está
activo AUTO o Punto.

## El control remoto y sus funciones

El mando de la foto tiene estas funciones; la app las expone con nombres configurables:

| Botón del control | Acción en Barredora OS | Clave de acción |
| --- | --- | --- |
| Casa (arriba) | Volver a la base / cargador | `dock` |
| Flecha arriba | Avanzar | `forward` |
| Flecha abajo | Retroceder | `backward` |
| Flecha izquierda | Girar a la izquierda | `turn_left` |
| Flecha derecha | Girar a la derecha | `turn_right` |
| Centro ▶‖ | Play / Pausa (detener) | `pause` |
| Cuadrado dentro de cuadrado | Limpieza de borde | `edge` |
| Pin de ubicación | Limpieza por punto | `spot` |
| AUTO | Limpieza automática | `auto` |

> Los iconos de «cuadrado» y «pin» pueden variar según el modelo exacto de mando. El mapeo real se
> define en **Configuración → Control IR** (Home Assistant) o al aprender los botones en el puente
> ESP32, y se comprueba en segundos con el **Control manual** del panel.

## Antes de usarla con hardware real

Esta app está diseñada para ser honesta con lo que puede y no puede hacer:

- **El IR es unidireccional.** La app no lee el estado real de la barredora (batería, errores,
  si está limpiando o cargando). Todo se deduce de la cámara. Si la barredora no responde a un
  comando, la app lo registrará como enviado igualmente.
- **Las flechas del mando suelen funcionar en pausa/reposo**, no mientras la barredora está en un
  ciclo AUTO. Por eso, antes de cada misión la app envía `pause` (`pause_before_mission`, activado
  por defecto). Si en tu modelo eso inicia una limpieza en lugar de pausarla, desactiva esa opción y
  deja la barredora en pausa manualmente antes de lanzar la misión.
- **Smart Life no tiene una API local abierta para este caso.** La vía incluida es **Home Assistant**
  (REST): creas un script por acción que pulse el botón equivalente en tu control IR y lo mapeas en
  la app. La latencia de la nube de Smart Life puede ser de cientos de milisegundos o segundos; para
  un lazo cerrado fluido se recomienda el **puente ESP32 IR** local.
- **La cámara debe estar fija, cenital y ver el marcador.** Un marcador impreso de ~10–12 cm con
  buena luz y sin brillos suele bastar. La hoja imprimible se genera desde la propia app.
- **Coloca la barredora despierta y con batería suficiente.** La app no enciende el robot desde
  apagado total; usa el botón físico de la barredora o su base si es necesario.
- **Supervisa las primeras pruebas.** La app rodea las zonas de evitar planificadas, pero no
  conoce obstáculos no marcados; los sensores antichoque/anticaída de la barredora siguen siendo
  importantes. Ten a mano la **Parada de emergencia** y el mando original.
- **AUTO supervisado depende del robot**: si tu barredora ignora las flechas mientras limpia en
  AUTO, la guardia de zonas de evitar no podrá girarla; compruébalo en el control manual antes de
  confiar en esta estrategia. El marcador debe verse de lejos: imprime 15–18 cm y sube la
  resolución de la cámara si hace falta.
- **La simulación y la API están cubiertas por pruebas automáticas.** El firmware ESP32 y los
  adaptadores reales (Home Assistant/ESP32) requieren que los pruebes con tu hardware y tu mando.

## Inicio rápido en local

Requisitos: Python 3.11+ (probado con 3.12/3.14), Node.js 18+ y, opcionalmente, Docker.

### Desarrollo (backend + frontend con recarga)

```powershell
# Terminal 1 — backend en http://127.0.0.1:8000
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
uvicorn app.main:app --reload --port 8000
```

```powershell
# Terminal 2 — frontend en http://127.0.0.1:5173 (proxy /api → :8000)
cd frontend
npm install
npm run dev
```

Abre `http://127.0.0.1:5173`. Sin configuración adicional arranca en **modo simulación**, con tres
zonas de ejemplo (Sala, Comedor y Planta), calibración de 5 × 3 m y el control IR simulado.

### Todo en uno con Docker (local)

```bash
docker compose -f docker-compose.yml -f docker-compose.local.yml up -d --build
# http://localhost:8000
```

Con webcam USB en Linux:

```bash
docker compose -f docker-compose.webcam.yml -f docker-compose.local.yml up -d --build
```

### Pruebas

```bash
cd backend && pytest -q          # 64 pruebas: geometría, ArUco, planificador, adaptadores, misiones, alertas, API y auth
cd frontend && npm run build     # TypeScript estricto + build de producción
```

## Despliegue en Coolify

La app está pensada para desplegarse desde un repositorio de GitHub en **Coolify** con Docker Compose.

### 1. Subir el proyecto a GitHub

```bash
git init
git add .
git commit -m "Barredora OS: control visual con ArUco, zonas y rutas"
git branch -M main
git remote add origin https://github.com/TU_USUARIO/barredora-os.git
git push -u origin main
```

### 2. Crear el recurso en Coolify

1. **Projects → tu proyecto → New Resource → Git Repository** (o *Public/Private Repository*).
2. Conecta tu cuenta de GitHub y elige el repositorio y la rama `main`.
3. **Build Pack: Docker Compose**.
4. **Docker Compose Location**: `/docker-compose.yml`
   - Si tienes una **webcam USB** conectada al servidor, usa `/docker-compose.webcam.yml`.
5. **Environment Variables** (pestaña de variables del recurso):

   | Variable | Valor recomendado | Notas |
   | --- | --- | --- |
   | `APP_PASSWORD` | contraseña larga | Obligatoria en producción. Si queda vacía, no hay login. |
   | `SESSION_SECRET` | cadena aleatoria de 32+ bytes | Firma la cookie de sesión. |
   | `COOKIE_SECURE` | `true` | Con dominio HTTPS en Coolify. |
   | `APP_TIMEZONE` | `America/Mexico_City` | Zona horaria de los horarios (formato IANA). |
   | `CAMERA_DEVICE` | `/dev/video0` | Solo compose de webcam; usa `/dev/video2` si aplica. |

   Los valores de cámara/IR también pueden definirse aquí como valores iniciales, pero lo normal es
   configurarlos después desde la interfaz.

6. **Deploy**. Espera a que el contenedor quede `running` y el healthcheck en verde.
7. **Domains**: añade tu dominio, por ejemplo `https://barredora.tudominio.com`, con:
   - **Service**: `barredora`
   - **Port**: `8000`
   - **Protocol**: `https`
8. Abre la URL, inicia sesión y verifica el panel. La primera vez arranca en simulación.

> El contenedor escucha en el puerto 8000 dentro de la red de Docker y **no publica puertos en el
> host** en `docker-compose.yml`; Coolify/Traefik enruta el dominio hacia ese puerto. Para probar en
> local se añade `docker-compose.local.yml`, que publica `${HOST_PORT:-8000}`.

### 3. Datos persistentes y copias de seguridad

- La base de datos SQLite vive en el volumen `barredora_data` montado en `/app/data`
  (`barredora.db`): ajustes, calibración, zonas, horarios, historial y secretos de integración.
- Los redeploys conservan el volumen. Para respaldarlo:

  ```bash
  docker volume ls | grep barredora
  docker run --rm -v <nombre_del_volumen>:/data -v "$PWD":/backup alpine \
    tar czf /backup/barredora-data.tgz -C /data .
  ```

### 4. Usar la webcam USB del servidor

- El dispositivo debe existir en el host (`ls -l /dev/video*`). Coolify lo pasa al contenedor con
  `devices:`; si el dispositivo no existe al arrancar, Docker no iniciará el contenedor.
- Con `docker-compose.webcam.yml` el valor inicial de cámara es `0` (webcam USB). Dentro del
  contenedor el dispositivo siempre se ve como `/dev/video0`; si tu webcam es `/dev/video2` en el
  host, define `CAMERA_DEVICE=/dev/video2`.
- En **Configuración → Cámara** elige «Webcam USB del servidor» y pulsa «Guardar cambios».
- Alternativa sin tocar dispositivos: usa una cámara IP/RTSP o incluso la cámara de un móvil con una
  app de streaming MJPEG/RTSP y pega su URL en la app.

### 5. Conectar Home Assistant o el ESP32

- **Home Assistant** debe ser accesible desde el contenedor (usa su IP de la red local, p. ej.
  `http://192.168.1.10:8123`, no `localhost`).
- **ESP32**: debe estar en una red accesible desde el servidor (idealmente la misma VLAN). La URL
  suele ser `http://192.168.1.60`; reserva una IP fija para el ESP32.

## Guía de uso de la interfaz

### Panel de control

- **Video en vivo**: overlay con zonas, ruta, robot (aro naranja + flecha de rumbo), objetivo actual
  (punto pulsante) y base. Las franjas completadas se pintan en verde; las pendientes, en ámbar.
- **Misión de limpieza**:
  1. Elige las zonas de limpieza con los chips (por defecto se seleccionan todas).
  2. La app calcula automáticamente la vista previa de ruta; el botón de recargar la recalcula.
  3. Pulsa **Iniciar limpieza**. La barredora debe estar visible por la cámara y el control IR listo.
  4. Durante la misión: **Pausar** / **Reanudar** / **Cancelar y volver a la base**, barra de
     progreso, cobertura/franjas (ruta) o guardia/tiempo (AUTO y Punto). Cancelar envía la barredora
     a la base; la parada de emergencia la detiene en el sitio.
  5. Al terminar se muestra el resumen y, si está activado, se envía la orden de volver a la base.
- **Control manual**: D-pad (avanzar, retroceder, girar), Play/Pausa, AUTO, Punto, Borde y Volver a
  la base. Está disponible también durante una misión: si la limpieza está corriendo, el primer
  comando manual la pausa automáticamente (`pause_reason="manual"`) para evitar conflictos; si ya
  está pausada (por ejemplo por pérdida del marcador), puedes mover la barredora manualmente para
  que vuelva a verse el marcador y después pulsar **Reanudar**. **Volver a la base** desde el control
  manual cancela la misión activa. Si un botón no hace lo esperado, revisa el mapeo IR en
  Configuración.
- **Parada de emergencia** (siempre visible arriba a la derecha): cancela la misión activa, envía
  Play/Pausa de inmediato y deja registrada la acción en la actividad reciente.

### Zonas y rutas

1. Pulsa **Zona de limpieza** o **Zona de evitar**.
2. Haz clic en la imagen para añadir vértices. Cierra con **Cerrar zona**, haciendo clic en el
   primer punto o pulsando `Enter`. `Esc` cancela y `Backspace` deshace el último vértice.
3. En modo **Seleccionar**, haz clic en una zona y arrastra sus vértices blancos para ajustarla.
   Suelta para guardar.
4. Renombra una zona escribiendo directamente en su nombre en la lista derecha y pulsa `Enter` o
   sal del campo. El botón de papelera pide confirmación con un segundo clic.
5. La vista previa de ruta se recalcula con las zonas guardadas. La ruta mostrada en el editor es
   solo una vista previa; al iniciar una misión se recalcula desde la posición real de la barredora.

Reglas de validación: una zona necesita al menos 3 vértices, área mínima de 0.05 m², no puede salir
del área calibrada y las zonas de limpieza no pueden solaparse entre sí. Las zonas de evitar sí
pueden solaparse con todo.

### Horarios

- Crea un horario con nombre, hora local del servidor, días de la semana y, en estrategia de ruta,
  zonas de limpieza. En **AUTO supervisado** o **Punto** las zonas no son necesarias: el horario
  solo define el día y la hora, y se usa la función nativa de limpieza.
- Puedes activarlo/desactivarlo con el interruptor, editarlo, eliminarlo o lanzarlo con **Ejecutar
  ahora**.
- Los horarios se ejecutan en el servidor **aunque no tengas la web abierta**. Si el servidor está
  hibernando, la cámara despierta `schedule_prewake_s` segundos antes y, al llegar la hora, la app
  vuelve a solicitar el despertar y lanza la misión. Si el marcador no está visible, la misión espera
  a detectarlo (o exige verlo si desactivaste «Permitir iniciar sin ver el marcador ArUco»).
- Si `start_mission` falla por un error transitorio (por ejemplo Home Assistant no responde), se
  reintenta en los siguientes ticks mientras siga dentro de la ventana del horario (50 s) en lugar
  de descartar el horario hasta la próxima semana.
- Una misión activa (incluida una pausada sin resolver) impide lanzar otro horario; reanúdala,
  termínala o cancélala para dejar libre el controlador.
- Los horarios usan la zona horaria configurada en **Configuración → Sistema** (`APP_TIMEZONE`);
  comprueba que coincide con tu hora local.

### Historial

- Tarjetas resumen: total de misiones, completadas, distancia y tiempo acumulados.
- Tabla con estado, inicio/fin, zonas, duración, recorrido real frente al planificado, cobertura,
  origen (Panel/Horario) y mensaje. Las misiones interrumpidas por un reinicio del servidor se
  marcan como «Interrumpida».

### Configuración

- **Cámara**: simulación, webcam USB o URL. Cambiar de fuente reinicia la calibración (la simulación
  vuelve a 5 × 3 m; una cámara real queda sin calibrar).
- **Marcador ArUco**: ID (0–49), ajuste de orientación, tamaño mínimo y suavizado. Incluye la hoja
  imprimible A4 con flecha de frente, barra de escala de 5 cm y descarga directa.
- **Control IR**: backend, credenciales, mapa JSON de Home Assistant, cooldown, pausa inicial y
  parámetros del puente ESP32.
- **Navegación y seguridad**: separación de franjas, margen interior, radio de la barredora, margen
  de zonas de evitar, tolerancias de waypoint y rumbo, timeout de pérdida del marcador, posición de
  la base y parámetros de simulación.
- **Ahorro de energía**: interruptor de hibernación, espera antes de dormir y anticipación de
  horarios. Por defecto hiberna a los 30 s sin actividad y despierta 25 s antes de cada horario.
- **Calibración de cámara**: visor interactivo con 4 esquinas, medidas reales y guardado.
- La barra inferior indica si hay cambios sin guardar y permite **Descartar** o **Guardar cambios**.
  Guardar reinicia la cámara y el controlador (unos instantes); no se permite mientras hay una
  misión activa.

## Conectar tu cámara real y calibrar

1. **Instala la cámara** mirando hacia abajo, cenital, fija y con todo el área de trabajo visible
   (incluida la base de carga). Evita contraluz y sombras duras sobre el marcador.
2. En **Configuración → Cámara** elige «Webcam USB del servidor» o «Cámara IP o URL», ajusta los FPS
   (6–8) y guarda. Si la barredora se aleja y el marcador no se detecta, sube
   `CAMERA_WIDTH=1280`, `CAMERA_HEIGHT=720` (o 1920×1080) en Coolify y redespliega: la calibración
   se reescala automáticamente al nuevo tamaño de frame.
3. En **Configuración → Calibración de cámara**:
   - Pulsa **Capturar imagen** si quieres una instantánea nueva.
   - Marca las 4 esquinas del rectángulo de trabajo en orden: **superior izquierda → superior
     derecha → inferior derecha → inferior izquierda**. Puedes arrastrar los puntos.
   - Escribe el **ancho** y **alto reales en metros** (mide con cinta métrica sobre el piso).
   - Pulsa **Guardar calibración**.
4. Imprime la hoja del marcador (Configuración → Marcador ArUco → elige **12, 15 o 18 cm** →
   *Descargar hoja A4*) al 100 %, comprueba la barra de 5 cm, y pégala plana sobre la barredora con
   la flecha naranja apuntando hacia el frente real del robot.
5. Coloca la barredora en el área y comprueba en el panel que aparece «Marcador detectado» y que la
   posición y la orientación tienen sentido. Si la flecha de rumbo no coincide con el frente real,
   ajusta «Ajuste de orientación» (grados) y guarda.
6. Define tus zonas reales en **Zonas y rutas** (las zonas de ejemplo solo sirven para la simulación).
   Con **AUTO supervisado** o **Punto** las zonas de limpieza no generan ruta; las importantes son
   las **zonas de evitar**, que la app vigila durante la limpieza.

Consejos para que el marcador se detecte cuando la barredora está lejos:

- Imprime el marcador **grande** (15 cm por defecto; 18 cm si cabe en la parte superior del robot) en
  papel mate, sin plástico brillante ni dobleces. El tamaño físico no afecta a las medidas.
- Sube la resolución de la cámara a **1280×720** o **1920×1080** (`CAMERA_WIDTH`, `CAMERA_HEIGHT` en
  Coolify). El marcador ocupa muchos más píxeles y, si se pierde de cerca, el detector reintenta
  a 2× en un ROI pequeño alrededor de su última posición. Comprueba el fps real en el panel; si el
  servidor no da abasto a 1080p, quédate en 1280×720 con `camera_fps=6`.
- En Configuración → Marcador ArUco deja **Tamaño mínimo en pantalla** en **8–10 px** (10 px por
  defecto). Si el marcador parpadea, baja a 8 px; el panel muestra el tamaño detectado (`Detectado ·
  NN px`) para ajustar. La app también absorbe fallos aislados manteniendo la última pose 0.6 s y
  reintenta con un ROI 2× realzado (contraste local + bordes) cuando la detección nativa falla.
- Coloca la cámara lo más centrada y alta posible, sin recortar el recorrido de la barredora; si la
  imagen es muy ancha o tiene distorsión, mantén la cámara centrada. Evita reflejos directos en el
  marcador y fija bien la cámara para que no vibre.
- Con más resolución quizá quieras bajar `camera_fps` a 5–6 para no cargar al servidor; la
  hibernación por inactividad sigue funcionando igual.

Si la barredora va muy rápida y el marcador se pierde por movimiento:

- La captura USB pide **MJPG a 15 fps** aunque el procesamiento sea de 8 fps: así la cámara acorta
  la exposición y el marcador sale menos borroso. Sube **FPS de procesamiento** a **10–12** si el
  servidor aguanta y comprueba que el panel mantenga esos fps.
- El tracker estima la velocidad del robot y **predice su pose** en huecos breves de detección
  (hasta 0.4 s de extrapolación dentro de la ventana de gracia de 0.6 s), y centra el ROI de
  reenganche en la posición prevista; también se realza el contraste/enfoque para combatir el
  desenfoque de movimiento.
- En Configuración → Marcador ArUco puedes subir **Suavizado de pose** a **0.70–0.80** si la pose
  se queda atrás al girar o avanzar rápido (menos retraso, algo más de ruido).
- Si el robot tiene un modo de velocidad más lento/eco en su mando o app, úsalo: la app no puede
  cambiar la velocidad interna de la función AUTO, solo mejorar el seguimiento y la guardia.

## Control IR: Smart Life / Home Assistant / ESP32

### Opción A — Home Assistant (reutiliza tu control IR de Smart Life)

La app no se conecta directamente a Tuya/Smart Life; usa Home Assistant como puente REST. En Home
Assistant crea un **script por acción** que pulse el botón correspondiente en tu entidad de control
IR de Smart Life. Los nombres son libres; este es el mapa de ejemplo que la app carga por defecto:

```json
{
  "forward":   { "domain": "script", "service": "turn_on", "data": { "entity_id": "script.barredora_adelante" } },
  "backward":  { "domain": "script", "service": "turn_on", "data": { "entity_id": "script.barredora_atras" } },
  "turn_left": { "domain": "script", "service": "turn_on", "data": { "entity_id": "script.barredora_izquierda" } },
  "turn_right":{ "domain": "script", "service": "turn_on", "data": { "entity_id": "script.barredora_derecha" } },
  "pause":     { "domain": "script", "service": "turn_on", "data": { "entity_id": "script.barredora_pausa" } },
  "dock":      { "domain": "script", "service": "turn_on", "data": { "entity_id": "script.barredora_base" } },
  "auto":      { "domain": "script", "service": "turn_on", "data": { "entity_id": "script.barredora_auto" } },
  "spot":      { "domain": "script", "service": "turn_on", "data": { "entity_id": "script.barredora_punto" } },
  "edge":      { "domain": "script", "service": "turn_on", "data": { "entity_id": "script.barredora_borde" } }
}
```

También se acepta el formato antiguo `service_domain`/`entity_id` y llamadas directas como:

```json
{ "domain": "remote", "service": "send_command", "data": { "entity_id": "remote.barredora", "command": "adelante" } }
```

Pasos:

1. Consigue un **token de larga duración** en Home Assistant (Perfil → Seguridad → Tokens de acceso
   de larga duración).
2. En la app: **Configuración → Control IR → Home Assistant**. Escribe la URL (sin `/api`), el token
   y edita el JSON con tus entidades. Si usas HTTPS con certificado autofirmado, desactiva la
   verificación TLS.
3. Ajusta el **cooldown** (espera entre comandos). Con Home Assistant en la nube suele hacer falta
   0.6–1.5 s; en local, 0.25–0.5 s.
4. Guarda y prueba cada botón desde el **Control manual**. Solo entonces lanza una misión.

### Opción B — Puente ESP32 IR (recomendado para el lazo cerrado)

El firmware incluido en [`firmware/esp32_ir_bridge/`](firmware/esp32_ir_bridge/README.md) aprende
los códigos RAW del mando original (sin conocer el protocolo) y los reenvía por HTTP local. Es la
opción con menor latencia y sin dependencia de la nube. Sigue el README de esa carpeta para:

1. Montar LED IR + receptor y flashear el ESP32.
2. Aprender cada acción con `POST /learn?action=...`.
3. Configurar en la app **Control IR → Puente ESP32 IR** con la URL y el token.

### Opción C — Simulación

No envía IR real. Los comandos mueven la barredora virtual del mundo simulado; puedes practicar
rutas, pausas, parada de emergencia y horarios sin riesgo. Es el modo por defecto.

## Alertas por WhatsApp con Evolution API

La app puede enviar un mensaje de WhatsApp mediante [Evolution API](https://evolution-api.com/)
cuando una misión pasa a estado **pausado**:

- **Pausa manual** desde el botón «Pausar».
- **Pausa de seguridad** por pérdida del marcador ArUco (`lost_timeout_s`).

No se envía alerta al **cancelar** (que manda a la base), al **completar** ni en la parada de
emergencia. El envío se hace en un hilo en segundo plano para no bloquear el control de la barredora.

Configuración en **Configuración → Alertas por WhatsApp (Evolution API)**:

1. Activa **Enviar alerta cuando se pause la limpieza**.
2. **URL de Evolution API**: base sin `/` final, por ejemplo `https://evolution.midominio.com`. La
   app llama a `POST /message/sendText/{instancia}` con la cabecera `apikey`.
3. **Instancia**: nombre de la instancia conectada a WhatsApp en Evolution API.
4. **API key**: la API key global o de la instancia (se guarda redactada como los demás secretos).
5. **Destinatarios**: uno o varios números separados por coma, con código de país
   (`5215512345678, 521...`). También acepta JIDs de grupo (`120363...@g.us`).
6. Guarda los cambios y pulsa **Enviar alerta de prueba** para confirmar la entrega.

El mensaje incluye el motivo, el número y modo de la misión, el detalle, el tiempo transcurrido y la
hora local según la zona horaria configurada. La última entrega puede consultarse en
`GET /api/state` dentro de `alerts.last`. Si Evolution API pide explícitamente el formato antiguo
(`textMessage`), la app reintenta con ese formato; otros errores 400 (por ejemplo un número sin
código de país) se muestran tal cual sin enmascararlos con un reintento.

Variables de entorno equivalentes: `EVOLUTION_ENABLED`, `EVOLUTION_URL`, `EVOLUTION_API_KEY`,
`EVOLUTION_INSTANCE`, `EVOLUTION_RECIPIENTS`. Desde la interfaz también se pueden editar y guardar en
SQLite.

## API y variables de entorno

La API REST está bajo `/api/*` y requiere la cookie de sesión cuando `APP_PASSWORD` está definida
(excepto `/api/auth/*` y `/health`). Endpoints principales:

| Método y ruta | Descripción |
| --- | --- |
| `GET /health` | Estado del proceso, cámara y bucle de control. |
| `POST /api/auth/login` · `POST /api/auth/logout` · `GET /api/auth/status` | Sesión con contraseña única. |
| `GET /api/bootstrap` · `GET /api/state` | Datos iniciales y estado dinámico (pose, misión, log). |
| `GET/PUT /api/settings` | Configuración en tiempo de ejecución (tokens redactados al leer). |
| `GET/PUT /api/calibration` | Calibración actual (incluye matrices de homografía). |
| `GET/PUT /api/zones` | Zonas de limpieza y de evitar. |
| `POST /api/route/plan` · `GET /api/route` | Calcular/consultar la vista previa o ruta activa. |
| `POST /api/missions` | Iniciar misión `{ "zone_ids": ["sala"] }`. |
| `POST /api/missions/pause` · `/resume` · `/abort` | Control de la misión. |
| `POST /api/emergency-stop` | Parada de emergencia (cancela y envía pausa). |
| `POST /api/alerts/test` | Envía un mensaje de prueba por Evolution API. |
| `POST /api/commands` | Comando manual `{ "action": "forward" }`. |
| `GET/POST/PUT/DELETE /api/schedules…` | Horarios; `POST /api/schedules/{id}/run` ejecuta uno ya. |
| `GET /api/history?limit=50` | Historial y estadísticas. |
| `GET /api/marker/sheet.png?marker_id=0` | Hoja A4 imprimible del marcador. |
| `GET /api/snapshot?overlay=1` · `GET /api/stream?overlay=1` | Instantánea JPEG y stream MJPEG. |

Variables de entorno del servidor (ver `.env.example`):

| Variable | Por defecto | Descripción |
| --- | --- | --- |
| `APP_PASSWORD` | vacío | Contraseña de acceso. Vacío = sin autenticación. |
| `SESSION_SECRET` | derivado | Secreto HMAC de la cookie de sesión. |
| `COOKIE_SECURE` | `false` | `true` con HTTPS (Coolify + TLS). |
| `APP_TIMEZONE` | `America/Mexico_City` | Zona horaria inicial de horarios. |
| `CAMERA_WIDTH`, `CAMERA_HEIGHT` | `1280`, `720` | Resolución de trabajo para cámaras reales. Sube a 1920×1080 si necesitas más alcance con el marcador. |
| `CAMERA_SOURCE`, `CAMERA_FPS` | `sim`, `8` | Valores iniciales de cámara (primer arranque). |
| `IR_BACKEND`, `HA_URL`, `HA_TOKEN`, `ESP32_URL`, `ESP32_TOKEN` | `sim`, vacíos | Valores iniciales de control IR. |
| `HA_COMMANDS_JSON` | mapa de scripts | Mapa de comandos inicial en una línea JSON. |
| `EVOLUTION_ENABLED`, `EVOLUTION_URL`, `EVOLUTION_API_KEY`, `EVOLUTION_INSTANCE`, `EVOLUTION_RECIPIENTS` | `false`, vacíos | Alertas de pausa por WhatsApp con Evolution API; destinatarios separados por coma. |
| `CLEANING_MODE` | `auto_guard` en Docker; `route` en código | Estrategia inicial: `auto_guard` (AUTO + guardia de zonas de evitar), `spot` (limpieza por punto/PIN) o `route` (ruta por franjas). |
| `ALLOW_START_WITHOUT_MARKER` | `true` | Permite iniciar la misión aunque el marcador ArUco no esté visible; la misión espera a detectarlo. |
| `AUTO_CLEAN_DURATION_MIN`, `SPOT_CLEAN_DURATION_MIN`, `GUARD_MARGIN_M` | `20`, `5`, `0.20` | Duración inicial de AUTO y de Punto (min) y margen de guardia (m) alrededor de zonas de evitar. |
| `POWER_SAVE_ENABLED` | `true` | Hibernar cámara/detector sin actividad. |
| `IDLE_SLEEP_AFTER_S` | `30` | Segundos sin actividad antes de hibernar. |
| `SCHEDULE_PREWAKE_S` | `25` | Anticipación con la que despierta antes de un horario. |
| `CV2_NUM_THREADS` | `1` | Hilos internos de OpenCV (1 = bajo consumo). |
| `MARKER_ID`, `MARKER_OFFSET_DEG`, `COMMAND_COOLDOWN_S`, `LANE_SPACING_M`, `WALL_MARGIN_M`, `ROBOT_RADIUS_M`, `LOST_TIMEOUT_S` | ver `.env.example` | Valores iniciales de ArUco/navegación. |
| `DATA_DIR`, `WEB_DIR` | `/app/data`, `/app/web` | Rutas internas del contenedor. |
| `LOG_LEVEL` | `INFO` | Nivel de logs (`DEBUG` para depurar comandos). |

Los valores iniciales de cámara/IR/navegación y `APP_TIMEZONE` solo se aplican si la base de datos
está vacía; después manda lo guardado desde la interfaz. `APP_PASSWORD`, `SESSION_SECRET`,
`COOKIE_SECURE`, `CAMERA_WIDTH`, `CAMERA_HEIGHT` y `DATA_DIR` sí se leen siempre del entorno.

## Desarrollo, pruebas y CI

- **Backend**: Python 3.11+, FastAPI, OpenCV (ArUco), NumPy, Shapely, httpx, Pillow, SQLite.
- **Frontend**: React 18, TypeScript, Vite 5, React Router y lucide-react. CSS propio (sin framework
  de UI) con tema oscuro, responsive y PWA.
- **Pruebas backend**: `pytest` cubre homografía/calibración, tracker ArUco sobre la cámara
  simulada (marcador pequeño/lejano, histéresis, retención anti-parpadeo con predicción de
  velocidad y ROI sin reescalar el frame completo), planificador (franjas, obstáculos, zonas
  cóncavas, A*), adaptadores Home
  Assistant y ESP32 con transportes simulados, pasarela/cooldown, motor de
  misión por ruta (pausa por pérdida del marcador, aborto, auto-dock), **misión AUTO supervisada**
  (guardia que solo envía giros/retroceso cerca de zonas de evitar, pausa/reanudación, finalización
  con AUTO + base), alertas de pausa por Evolution API (formato actual y legado, múltiples
  destinatarios, secretos redactados), ahorro de energía y horarios (hibernación, despertar por
  API/horario, ejecución sin web, reintentos, control manual durante misiones, caché JPEG), API
  completa con TestClient y autenticación.
- **Frontend**: `tsc --noEmit` estricto + build de Vite; los flujos principales se validaron con
  Playwright sobre la app real (misión por ruta, misión AUTO supervisada, pausa/reanudación, dibujo
  y borrado de zonas, horarios, ajustes, hoja de marcador grande, hibernación al cerrar/ocultar la
  pestaña, cámara HTTP real, vista móvil).
- **CI**: `.github/workflows/ci.yml` ejecuta pruebas del backend, build del frontend y construcción
  de la imagen Docker en cada push/PR. No publica imágenes; Coolify construye desde tu repositorio.

## Estructura del repositorio

```text
.
├── backend/
│   ├── app/
│   │   ├── main.py          # FastAPI, auth, API, MJPEG, SPA estática
│   │   ├── controller.py    # Orquestador: runtime, misiones, horarios, estado
│   │   ├── alerts.py        # Alertas de pausa por Evolution API (WhatsApp)
│   │   ├── mission.py       # Motor de misión por ruta en lazo cerrado
│   │   ├── auto_mission.py  # Misión AUTO supervisada + guardia de zonas de evitar
│   │   ├── planner.py       # Franjas boustrofedón + A* (Shapely)
│   │   ├── tracker.py       # Detección ArUco y suavizado de pose
│   │   ├── calibration.py   # Homografía de 4 puntos
│   │   ├── simulation.py    # Cámara y barredora simuladas
│   │   ├── camera.py        # Webcam/RTSP/HTTP con reconexión
│   │   ├── adapters.py      # Simulación, Home Assistant, ESP32 + pasarela
│   │   ├── overlay.py       # Zonas, ruta, robot y objetivo sobre el video
│   │   ├── marker.py        # Hoja imprimible A4 del marcador (8–18 cm)
│   │   ├── auth.py          # Contraseña única y cookie firmada
│   │   ├── db.py            # SQLite (kv, horarios, historial)
│   │   └── config.py        # Settings y variables de entorno
│   ├── tests/               # 64 pruebas pytest
│   ├── requirements.txt
│   └── Dockerfile (raíz)
├── frontend/
│   ├── src/
│   │   ├── pages/           # Dashboard, Zonas, Horarios, Historial, Configuración
│   │   ├── components/      # LiveView, MissionCard, ManualControl, CalibrationPanel…
│   │   ├── App.tsx · api.ts · types.ts · utils.ts · styles.css
│   │   └── main.tsx
│   ├── public/              # Iconos, favicon y manifest PWA
│   └── package.json
├── firmware/esp32_ir_bridge/  # Sketch Arduino, secrets.h.example y README
├── home-assistant/            # JSON de escenas + scripts YAML + guía para HA
├── docs/screenshots/
├── .github/workflows/ci.yml
├── Dockerfile
├── docker-compose.yml          # Coolify (sin puertos publicados)
├── docker-compose.webcam.yml   # Coolify + webcam USB
├── docker-compose.local.yml    # Override para pruebas locales
├── .env.example
└── README.md
```

## Limitaciones, seguridad y siguientes pasos

- **Sin IA generativa**: el «cerebro» es un planificador geométrico + control visual determinista,
  reproduccible y sin costes de API. Es fácil de auditar y de ajustar con los parámetros de
  Configuración. Un asistente de IA opcional (por ejemplo, para convertir «limpia la cocina después
  del desayuno» en una misión) podría añadirse más adelante sin tocar el lazo de control.
- **Control open-loop del robot**: la cámara cierra el lazo de posición, pero no hay telemetría del
  robot. Ajusta tolerancias y cooldown según cómo responda tu barredora; si gira de más o de menos
  con cada pulsación, la app corregirá en la siguiente lectura (siempre que el marcador siga
  visible).
- **Oclusiones**: si la barredora se mete bajo un mueble o sale del encuadre, la misión se pausa por
  seguridad. Recolócala en cámara y pulsa Reanudar.
- **Seguridad**: activa `APP_PASSWORD`, `SESSION_SECRET` y `COOKIE_SECURE=true` en producción; no
  expongas el puente ESP32 a Internet (déjalo en tu red local); usa contraseñas largas y rota el
  token de Home Assistant si se filtra. La app no tiene roles ni multiusuario: es de administrador
  único.
- **Ideas siguientes**: múltiples barredoras, mapa de obstáculos por imagen, detección de la base
  por ArUco, notificaciones (Telegram/ntfy), integración MQTT para Home Assistant, refinamiento
  adaptativo del movimiento según la respuesta observada y un asistente de voz/IA para crear
  misiones.

## Licencia

MIT. Consulta [LICENSE](LICENSE).
