# Environment Switch

Componente reutilizable para iniciar, mantener y apagar entornos de ejecución
temporales de academyLab. El ciclo de vida vive en el backend y no depende del
navegador.

## Arquitectura

- `web/environment_manager.py`: `EnvironmentSessionManager`.
- `web/environment_adapters.py`: registro y adaptadores.
- `web/platform_server.py`: endpoints `/api/environment/*`.
- `web/assets/environment_switch.js` + `platform.css`: UI reutilizable.
- `web/data/environment_sessions.sqlite3`: persistencia operativa separada del
  progreso educativo.

El administrador no conoce WSL, Python ni laboratorios. Cada adaptador expone:

- `start(session) -> AdapterResult`
- `health_check(resource_id) -> bool`
- `stop(resource_id) -> AdapterResult`
- `cleanup(resource_id) -> AdapterResult`

## Ciclo de vida

`OFFLINE -> STARTING -> ONLINE -> STOPPING -> OFFLINE/EXPIRED/ERROR`.

- `expires_at` se calcula en el servidor.
- `renew` extiende `expires_at` y reinicia avisos.
- `heartbeat` solo marca presencia; no renueva.
- `activity` registra acciones reales; no renueva.
- El supervisor de fondo aplica vencimiento y pérdida de heartbeat con gracia.

## Configuración

Valores iniciales en `DEFAULT_POLICY`:

| Parámetro | Valor |
|---|---:|
| Duración máxima | 3600 s |
| Primer aviso | 300 s |
| Segundo aviso | 60 s |
| Heartbeat | 45 s |
| Gracia | 120 s |
| Tiempo máximo de inicio | 60 s |

La política puede sobrescribirse por adaptador mediante `policy` en el adaptador.

## API

| Método | Ruta | Acción |
|---|---|---|
| GET | `/api/environment/status?course_id=...&session_id=...` | Estado |
| POST | `/api/environment/start` | Iniciar |
| POST | `/api/environment/renew` | Renovar |
| POST | `/api/environment/heartbeat` | Heartbeat |
| POST | `/api/environment/activity` | Actividad real |
| POST | `/api/environment/stop` | Detener |

`learner_id` se obtiene de la cookie autenticada; el payload no puede elegir otro
alumno. El curso debe estar matriculado y el entorno debe corresponder al curso.

## Incorporar un curso

1. Crear un adaptador que herede `EnvironmentAdapter`.
2. Declarar `environment_type` y `course_ids`.
3. Registrarlo en `AdapterRegistry` (por defecto en `platform_server.main`).
4. La UI aparece automáticamente si el curso está soportado.

Ejemplo:

```python
class MyServerAdapter(EnvironmentAdapter):
    environment_type = "my_server"
    course_ids = ("my-course",)

    def start(self, session):
        return AdapterResult(True, resource_id, "iniciado")

    def health_check(self, resource_id):
        return ping(resource_id)

    def stop(self, resource_id):
        return AdapterResult(stop(resource_id), None, "detenido")
```

## Incorporar un runtime

Registrar el adaptador con callbacks de inicio/parada/health. El administrador
central no cambia. Para un runtime compartido (WSL), declarar `shared = True` y
no detenerlo por sesión.

## Apagado y liberación

- Solo se detiene el recurso asociado a la sesión.
- No se usa `taskkill` global ni `wsl --shutdown`.
- Si el apagado falla, la sesión queda `ERROR` y el supervisor reintenta.
- `cleanup` libera recursos temporales del adaptador.

## Limitaciones

- WSL es compartido: `linux_command` no se detiene por sesión.
- La terminal virtual y Python se ejecutan en el backend compartido: no requieren
  servidor externo.
- LAB 01 se administra mediante los callbacks existentes de la plataforma.

## Recuperación

Al reiniciar, las sesiones persistidas se cargan y se verifica `health_check`.
Si el recurso ya no existe, la sesión se marca `EXPIRED` con motivo
`reconciled_resource_missing`; no se reinicia automáticamente.