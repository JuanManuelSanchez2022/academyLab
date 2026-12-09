# academyLab

Plataforma local de aprendizaje técnico organizada por perfiles, rutas, niveles,
cursos y competencias para Cloud / Production Support. El contenido se practica
con escenarios y datos sintéticos; no se conecta a cuentas AWS.

## Niveles disponibles

- **Basic**: Disponible. Fundamentos de Linux, SQL, AWS, Networking, Python y Production Support.
- **Intermediate**: Disponible. Seis cursos (Linux, SQL, AWS, Networking, Python, Production Support).
- **Advanced**: Disponible. Seis cursos (Linux, SQL, AWS, Networking, Python, Production Support) + proyecto integrador transversal.

## Autenticación

academyLab cuenta con sistema de identidad y autenticación:

- **Correo y contraseña**: Registro, verificación de email, login, logout, recuperación y cambio de contraseña.
- **Google OAuth**: Implementado (requiere credenciales de Google Cloud Console).
- **GitHub OAuth**: Implementado (requiere credenciales de GitHub OAuth App).

Las sesiones utilizan cookies HttpOnly con SameSite=Strict. El progreso educativo
se vincula a la cuenta autenticada mediante `link_learner_to_user()`.

## Iniciar la plataforma

1. Ejecuta con doble clic `labs\lab01-aws-production-support\iniciar_web.bat`.
2. Abre Microsoft Edge en `http://127.0.0.1:8765`.
3. Selecciona **Cloud / Production Support** y luego un nivel.

Requisitos: Windows, Python 3.12 en
`C:\Users\juan\AppData\Local\Programs\Python\Python312\python.exe` y Ubuntu
26.04.1 LTS en WSL 2 para las prácticas Linux.

## Progreso y seguridad

Las prácticas y evaluaciones se corrigen en el servidor local. Las respuestas
correctas no se envían al navegador. La identidad se vincula mediante cookies
HttpOnly emitidas por el servidor.

Persistencia local en `web\data\`:
- `learning_progress.sqlite3`: Progreso educativo (por learner_id).
- `identity.sqlite3`: Cuentas, sesiones y enrollments.
- `environment_sessions.sqlite3`: Sesiones de laboratorio.

## Pruebas

```powershell
& 'C:\Users\juan\AppData\Local\Programs\Python\Python312\python.exe' -m unittest discover -s web\tests -v
```

## Funcionalidades pendientes

- Integración con Mercado Pago (pagos y monetización).
- Configuración de credenciales OAuth reales para Google y GitHub.
- Expansión de contenido Advanced (más módulos por curso).
- Especializaciones profesionales.

## Detener servicios

- `labs\lab01-aws-production-support\detener_laboratorio.bat`
- `labs\lab01-aws-production-support\detener_web.bat`