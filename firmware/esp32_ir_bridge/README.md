# Puente IR ESP32 para Barredora OS

Este firmware convierte un ESP32 en un emisor/receptor IR local para tu barredora. Es **opcional**:
la app funciona con el modo simulación y con Home Assistant, pero este puente reduce la latencia a
decenas de milisegundos y no depende de la nube, lo que mejora mucho el control en lazo cerrado con
la cámara.

> Nota: el firmware está pensado para placas ESP32 genéricas (ESP32 Dev Module) y la librería
> [IRremoteESP8266](https://github.com/crankyoldgit/IRremoteESP8266). Requiere compilarlo y probarlo
> con tu control real; los pines y el montaje del LED pueden variar según tu placa.

## 1. Material

- ESP32 DevKit (cualquier variante con WiFi).
- LED emisor IR de 940 nm (o 2 LEDs en paralelo) + transistor NPN (2N2222, BC337 o similar) y
  resistencias: 1 kΩ para la base y ~22–47 Ω para el LED (consulta la corriente de tu LED).
- Receptor IR de 38 kHz (VS1838B, TSOP38238 o módulo KY-022).
- Cables y, si quieres, una protoboard.

Montaje recomendado para el emisor:

```text
GPIO4 ──[1 kΩ]── Base (B)  NPN
                              Emisor (E) ── GND
5 V ──[33 Ω]── LED IR (ánodo → cátodo) ── Colector (C)
```

Receptor: `OUT → GPIO15`, `VCC → 3.3 V`, `GND → GND`.

El LED IR debe quedar apuntando hacia la barredora, a la vista directa (el IR no atraviesa muebles).
Puedes pegar el LED y el receptor en una pequeña caja junto al área de limpieza.

## 2. Compilar y flashear

1. Instala Arduino IDE y el soporte de placas **ESP32** (Boards Manager → «esp32» de Espressif).
2. Instala la librería **IRremoteESP8266** (Library Manager → busca «IRremoteESP8266» de crankyoldgit).
3. Copia `secrets.h.example` a `secrets.h` y completa:
   - `WIFI_SSID` y `WIFI_PASS`: red WiFi a la que se conectará el ESP32 (preferiblemente la misma
     red/VLAN que el servidor de Coolify).
   - `AUTH_TOKEN`: una cadena larga y aleatoria. La usarás también en la app.
   - `IR_LED_PIN` / `IR_RECV_PIN`: pines según tu montaje.
4. Abre `esp32_ir_bridge.ino` en Arduino IDE, selecciona tu placa/puerto y sube el sketch.
5. Abre el Monitor Serie (115200 baudios) para ver la IP asignada, por ejemplo `192.168.1.60`.
   Si tu router no le da siempre la misma IP, reserva una IP fija (DHCP estático) para el ESP32.

## 3. Aprender los botones del control

Con el receptor IR conectado, apunta el control original al receptor y ejecuta un `POST /learn`
por cada acción. La petición se queda esperando hasta 15 segundos; pulsa el botón del control
mientras tanto. Ejemplo con `curl` (Windows PowerShell o Linux/macOS):

```bash
curl -X POST "http://192.168.1.60/learn?action=forward" -H "X-Auth-Token: TU_TOKEN"
# → {"ok":true,"action":"forward","length":67}
```

Acciones que usa Barredora OS:

| Acción      | Botón del control (según tu mando)            |
|-------------|-----------------------------------------------|
| `forward`   | Flecha arriba                                  |
| `backward`  | Flecha abajo                                   |
| `turn_left` | Flecha izquierda                               |
| `turn_right`| Flecha derecha                                 |
| `pause`     | Centro Play/Pausa                              |
| `dock`      | Botón casa (parte superior)                    |
| `auto`      | Botón AUTO                                     |
| `spot`      | Botón con icono de pin / punto (según modelo)  |
| `edge`      | Botón con icono de cuadrado (según modelo)     |

Repite `learn` para todas las acciones que quieras usar. Consulta qué códigos están aprendidos:

```bash
curl "http://192.168.1.60/status" -H "X-Auth-Token: TU_TOKEN"
```

Prueba el envío (apunta el emisor a la barredora):

```bash
curl -X POST "http://192.168.1.60/ir?action=forward&repeat=1" -H "X-Auth-Token: TU_TOKEN"
```

`repeat` acepta de 1 a 5 repeticiones. El backend de Barredora OS normalmente envía `repeat=1`
y controla el ritmo con el «cooldown» configurable.

## 4. Conectar con Barredora OS

1. En la app: **Configuración → Control IR → Puente ESP32 IR**.
2. URL: `http://192.168.1.60` (sin barra final).
3. Token: el mismo `AUTH_TOKEN` del firmware.
4. Ajusta la espera entre comandos (empieza con 0.25–0.4 s) y guarda.
5. Ve al **Panel → Control manual** y prueba cada botón. Si la barredora no responde, revisa
   orientación del LED, pila del control y códigos aprendidos.

## 5. Solución de problemas

- **`timeout: no IR code received`**: el receptor no ve el control; acerca el control al receptor
  (5–20 cm), revisa pines y prueba con otro mando si el tuyo usa RF o Bluetooth en lugar de IR.
- **La barredora hace algo distinto**: vuelve a aprender ese botón; algunos mandos envían tramas
  distintas si se mantiene pulsado. Pulsa una vez, de forma breve.
- **No conecta al WiFi**: el ESP32 clásico solo trabaja en 2.4 GHz; revisa SSID/contraseña.
- **La barredora no recibe la señal**: el LED IR debe estar orientado hacia ella y con corriente
  suficiente; muchos LEDs IR necesitan el transistor para alcanzar varios metros.
- **Códigos que no se guardan**: la memoria NVS admite códigos de hasta 512 marcas/pausas; si tu
  control envía tramas más largas, el firmware responderá `timeout` aunque reciba algo.
