# Arquitectura de Identidad, Acceso y Pagos — academyLab

**Versión:** 1.0  
**Fecha:** 2026-12-06  
**Estado:** Diseño — Etapa 0.1 (solo análisis y documentación)  
**Basado en:** `docs/arquitectura.md` (arquitectura pedagógica existente)

---

## 1. Principios de Separación de Dominios

La arquitectura se estructura en **tres dominios independientes** que se comunican exclusivamente a través de interfaces bien definidas.

### 1.1 Dominio Pedagógico (Existente — No Modificar)

**Responsabilidad exclusiva:**
- Perfiles y rutas de aprendizaje (Basic, Intermediate, Advanced)
- Cursos, módulos, ejercicios, contenidos teóricos y prácticos
- Evaluaciones, validadores, competencias, certificaciones
- Seguimiento del progreso, historial de intentos, evidencias
- Motor virtual Linux, entorno WSL real, LAB 01

**No debe conocer:**
- Precios, pagos, Mercado Pago, órdenes comerciales
- Vencimientos de suscripciones o accesos comerciales
- Métodos de pago, estados de transacciones, datos financieros
- Políticas comerciales de disponibilidad

**Regla de oro:** El sistema pedagógico debe seguir funcionando idénticamente independientemente de si un curso es gratuito, pago, está fuera de venta o tiene precio diferente. **No modificar la estructura pedagógica para resolver problemas comerciales.**

### 1.2 Dominio de Identidad y Autorización (Nuevo)

**Responsabilidad exclusiva:**
- Registro, login, logout, verificación de correo, recuperación de contraseña
- Roles y permisos (alumno / administrador)
- Sesiones autenticadas revocables
- Relación entre cuentas de usuario (`user_id`) e identidades educativas anónimas existentes (`learner_id`)
- Inscripciones (`enrollment_id`) y derechos de acceso a cursos
- Vigencia, suspensión, vencimiento y revocación de permisos

**No administra:**
- Contenidos, evaluaciones, progreso educativo
- Políticas comerciales, precios, pagos

### 1.3 Dominio Comercial y Pagos (Nuevo)

**Responsabilidad exclusiva:**
- Políticas comerciales de cursos (`course_access_policies`)
- Precios, monedas, duración del acceso, disponibilidad para la venta
- Creación de órdenes de pago (`payment_orders`)
- Integración con Mercado Pago (Checkout online, QR)
- Webhooks, confirmación y conciliación de pagos
- Reembolsos, contracargos, historial de operaciones
- Auditoría comercial (`admin_audit_log`)

**No debe modificar directamente:**
- Progreso educativo
- Contenidos pedagógicos

---

## 2. Diagrama de Arquitectura

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                              FRONTEND (Navegador)                           │
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐  ┌─────────────────┐    │
│  │  Login/Reg  │  │  Catálogo   │  │  Curso/Prog │  │  Admin Panel    │    │
│  └──────┬──────┘  └──────┬──────┘  └──────┬──────┘  └────────┬────────┘    │
└─────────┼────────────────┼────────────────┼──────────────────┼─────────────┘
          │                │                │                  │
          ▼                ▼                ▼                  ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                        PLATFORM_SERVER.PY (HTTP Router)                     │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐    │
│  │ /api/auth/*  │  │/api/catalog/ │  │/api/learning/│  │ /api/admin/* │    │
│  └──────┬───────┘  └──────┬───────┘  └──────┬───────┘  └──────┬───────┘    │
└─────────┼──────────────────┼──────────────────┼────────────────┼────────────┘
          │                  │                  │                │
          ▼                  ▼                  ▼                ▼
┌─────────────────┐ ┌─────────────────┐ ┌─────────────────┐ ┌─────────────────┐
│  AUTH SERVICE   │ │ CATALOG SERVICE │ │ LEARNING SERVICE│ │  ADMIN SERVICE  │
│  (Identity &    │ │  (Educational)  │ │  (Pedagogical)  │ │  (Commercial &  │
│   Authorization)│ │                 │ │                 │ │   Audit)        │
└────────┬────────┘ └────────┬────────┘ └────────┬────────┘ └────────┬────────┘
         │                   │                   │                   │
         │                   │                   │                   │
         ▼                   ▼                   ▼                   ▼
┌─────────────────┐ ┌─────────────────┐ ┌─────────────────┐ ┌─────────────────┐
│  ENROLLMENT SVC │ │  PAYMENT SVC    │ │  VIRTUAL LINUX  │ │  WEBHOOK SVC    │
│  (Access Rights)│ │  (Mercado Pago) │ │  ENGINE / WSL   │ │  (MP Notifs)    │
└────────┬────────┘ └────────┬────────┘ └─────────────────┘ └────────┬────────┘
         │                   │                                        │
         │                   ▼                                        │
         │          ┌─────────────────┐                               │
         │          │ MERCADOPAGO     │                               │
         │          │ CLIENT (HTTP)   │                               │
         │          └─────────────────┘                               │
         │                   │                                        │
         ▼                   ▼                                        ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                            SQLITE DATABASE                                  │
│  ┌──────────────┐ ┌──────────────┐ ┌──────────────┐ ┌──────────────┐      │
│  │  IDENTITY    │ │  COMMERCIAL  │ │  PEDAGOGICAL │ │   AUDIT      │      │
│  │  users       │ │  policies    │ │  learner_*   │ │  admin_audit │      │
│  │  user_sess   │ │  orders      │ │  progress    │ │  webhook_evt │      │
│  │  enrollments │ │  transactions│ │  attempts    │ │              │      │
│  └──────────────┘ └──────────────┘ └──────────────┘ └──────────────┘      │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## 3. Responsabilidades por Dominio

### 3.1 Dominio Pedagógico (`learning_service.py`, `progress_store.py`, catálogos JSON)

| Componente | Responsabilidad |
|------------|-----------------|
| `learning_service.content(level_id)` | Carga cursos y módulos por nivel |
| `learning_service.get_course(course_id, level_id)` | Devuelve contenido público (sin claves) |
| `learning_service.start_course(learner_id, course_id)` | Inicia progreso — **recibe `learner_id`, no `user_id`** |
| `learning_service.submit_exercise/assessment/project` | Valida y registra intentos |
| `learning_service.get_progress(learner_id)` | Historial completo del aprendiz |
| `progress_store` | Persistencia SQLite de progreso, intentos, competencias, evidencias |
| Catálogos JSON | Definición educativa inmutable (contenidos, prerequisites, evaluaciones) |

**Interfaces de entrada:** `learner_id` (UUID), `course_id`, `module_id`, `exercise_id`, payload de respuesta  
**Interfaces de salida:** Contenido, feedback, resultado, progreso actualizado  
**Sin dependencias:** No importa `auth_service`, `payment_service`, `enrollment_service`

### 3.2 Dominio de Identidad y Autorización

| Módulo | Responsabilidad |
|--------|-----------------|
| `auth_service.py` | Registro, login, logout, verificación email, reset password, hash Argon2id |
| `authorization_service.py` | Verifica `enrollment` activa para `(user_id, course_id, level_id)` |
| `enrollment_service.py` | CRUD inscripciones, vencimientos, renovaciones, revocaciones |
| `user_sessions` | Sesiones autenticadas con cookie `academylab_auth` (HttpOnly, SameSite=Strict, Secure) |

**Interfaces:**
- `auth_service.register(email, password, name) → {user_id, learner_id}`
- `auth_service.login(email, password) → {session_id, user_id, role, learner_id}`
- `auth_service.validate_session(session_id) → {user_id, role, learner_id} | None`
- `authorization_service.can_access(user_id, course_id, level_id) → {allowed: bool, reason?, enrollment_id?}`
- `enrollment_service.create_free_enrollment(user_id, learner_id, course_id, level_id) → enrollment_id`
- `enrollment_service.activate_paid_enrollment(user_id, learner_id, course_id, level_id, payment_order_id, duration_days) → enrollment_id`

### 3.3 Dominio Comercial y Pagos

| Módulo | Responsabilidad |
|--------|-----------------|
| `payment_service.py` | Crea órdenes, consulta estado MP, conciliación diaria |
| `mercadopago_client.py` | HTTP client para Orders API (crear orden, consultar orden, webhook verification) |
| `webhook_service.py` | Endpoint `/api/webhooks/mercadopago`, validación, idempotencia, procesamiento |
| `admin_service.py` | Panel admin: usuarios, políticas, órdenes, transacciones, webhooks, auditoría |

**Interfaces:**
- `payment_service.create_checkout_order(user_id, course_id, level_id, policy_id) → {order_id, checkout_url, qr_payload, expires_at}`
- `payment_service.process_webhook(payload, headers) → {processed: bool}`
- `payment_service.reconcile_pending_orders() → {synced: int, errors: []}`

---

## 4. Interfaces entre Dominios

### 4.1 Capa de Autorización (Punto Único de Decisión)

```
┌─────────────────────────────────────────────────────────────────┐
│                    AUTHORIZATION LAYER                          │
│                                                                 │
│  Request:  GET /api/learning/start-course?course_id=linux       │
│            (con cookie academylab_auth)                         │
│                                                                 │
│  1. auth_service.validate_session(cookie) → {user_id, role}    │
│  2. authorization_service.can_access(user_id, 'linux', 'basic')│
│       ├── Busca enrollment activo en BD                         │
│       ├── Verifica: access_status='active' ∧ (expires_at IS     │
│       │   NULL ∨ expires_at > now())                            │
│       └── Retorna {allowed: true, enrollment_id, learner_id}    │
│                                                                 │
│  3. Si allowed: learning_service.start_course(learner_id, ...)  │
│     Si !allowed: 403 {error: "INSCRIPTION_REQUIRED",            │
│                        course_id, level_id, access_type}        │
└─────────────────────────────────────────────────────────────────┘
```

**Reglas:**
- El dominio pedagógico **nunca** consulta inscripciones, pagos ni políticas
- La capa de autorización es el **único punto** que resuelve permisos
- No duplicar verificaciones en validadores, ejercicios, evaluadores
- El `learner_id` se obtiene de la sesión autenticada o del perfil vinculado

### 4.2 Flujo de Compra → Acceso

```
Usuario autenticado (user_id) elige curso pago
         │
         ▼
POST /api/payments/create-order {course_id, level_id}
         │
         ▼
payment_service:
  1. Lee course_access_policies (price, duration, currency)
  2. Crea payment_orders (status=pending, frozen price/duration)
  3. Llama MP Orders API (checkout online)
  4. Guarda provider_order_id, checkout_url, qr_payload
  5. Retorna {order_id, checkout_url, qr_payload, expires_at}
         │
         ▼
Frontend muestra QR + botón "Pagar en Mercado Pago"
         │
         ▼
Usuario paga en MP → MP envía webhook topic=orders
         │
         ▼
webhook_service.process_webhook():
  1. Valida firma / idempotencia (webhook_events)
  2. Consulta GET /v1/orders/{id} en MP (source of truth)
  3. Verifica: external_reference, amount, currency, user_id
  4. Si approved: payment_orders.status=paid, paid_at=now()
  5. enrollment_service.activate_paid_enrollment(
        user_id, learner_id, course_id, level_id,
        payment_order_id, frozen_duration_days)
         │
         ▼
Enrollment creada: access_status=active, starts_at=paid_at,
expires_at=paid_at + duration_days
         │
         ▼
Usuario accede al curso inmediatamente
```

---

## 5. Modelo de Datos Corregido

### 5.1 Entidades de Identidad y Acceso

```sql
-- users: Identidad real de la persona
CREATE TABLE users (
    user_id           TEXT PRIMARY KEY,           -- UUID v4
    email             TEXT NOT NULL UNIQUE,       -- Login único
    password_hash     TEXT NOT NULL,              -- Argon2id
    full_name         TEXT,
    role              TEXT NOT NULL DEFAULT 'student' CHECK(role IN ('student','admin')),
    status            TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','suspended','deleted')),
    email_verified_at TEXT,
    password_reset_token_hash TEXT,               -- Hash del token (no token en claro)
    password_reset_expires_at TEXT,
    created_at        TEXT NOT NULL,              -- ISO 8601 UTC
    updated_at        TEXT NOT NULL
);
CREATE INDEX users_email_idx ON users(email);
CREATE INDEX users_role_idx ON users(role);

-- user_sessions: Sesiones autenticadas revocables
CREATE TABLE user_sessions (
    session_id        TEXT PRIMARY KEY,           -- UUID v4 (token opaco)
    user_id           TEXT NOT NULL REFERENCES users(user_id),
    learner_id        TEXT REFERENCES learner_profile(learner_id),  -- Vinculación opcional
    created_at        TEXT NOT NULL,
    last_seen_at      TEXT NOT NULL,
    expires_at        TEXT NOT NULL,              -- 30 días por defecto
    revoked_at        TEXT,                       -- NULL = activa
    ip_address        TEXT,
    user_agent        TEXT
);
CREATE INDEX user_sessions_user_idx ON user_sessions(user_id);
CREATE INDEX user_sessions_learner_idx ON user_sessions(learner_id);
CREATE INDEX user_sessions_active_idx ON user_sessions(user_id, revoked_at) WHERE revoked_at IS NULL;

-- learner_profile: Identidad educativa (existente, extendida)
-- ALTER TABLE learner_profile ADD COLUMN user_id TEXT REFERENCES users(user_id);
-- CREATE UNIQUE INDEX learner_profile_user_idx ON learner_profile(user_id) WHERE user_id IS NOT NULL;

-- enrollments: Derechos de acceso (historial completo, sin bloquear renovaciones)
CREATE TABLE enrollments (
    enrollment_id     TEXT PRIMARY KEY,           -- UUID v4
    user_id           TEXT NOT NULL REFERENCES users(user_id),
    learner_id        TEXT NOT NULL REFERENCES learner_profile(learner_id),
    course_id         TEXT NOT NULL,
    level_id          TEXT NOT NULL CHECK(level_id IN ('basic','intermediate','advanced')),
    payment_order_id  TEXT REFERENCES payment_orders(order_id),  -- NULL si gratis
    access_source     TEXT NOT NULL CHECK(access_source IN ('free','paid','admin_grant')),
    access_status     TEXT NOT NULL DEFAULT 'active' CHECK(access_status IN ('active','expired','suspended','revoked')),
    starts_at         TEXT NOT NULL,              -- ISO 8601 UTC (gratis: now; pago: paid_at)
    expires_at        TEXT,                       -- NULL = permanente (gratis); pago: starts_at + duration_days
    revoked_at        TEXT,                       -- Para reembolsos/contracargos
    revoked_reason    TEXT,                       -- 'refund', 'chargeback', 'admin'
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL,
    -- Permite historial: múltiples inscripciones por usuario/curso/nivel
    -- Un solo activo a la vez: índice parcial
);
CREATE INDEX enrollments_user_course_idx ON enrollments(user_id, course_id, level_id);
CREATE INDEX enrollments_active_idx ON enrollments(user_id, course_id, level_id, access_status)
    WHERE access_status = 'active';
CREATE INDEX enrollments_learner_idx ON enrollments(learner_id);
CREATE INDEX enrollments_expires_idx ON enrollments(access_status, expires_at)
    WHERE access_status = 'active' AND expires_at IS NOT NULL;
```

### 5.2 Entidades Comerciales

```sql
-- course_access_policies: Política comercial por curso/nivel (separada del catálogo educativo)
CREATE TABLE course_access_policies (
    policy_id         TEXT PRIMARY KEY,           -- UUID v4
    course_id         TEXT NOT NULL,
    level_id          TEXT NOT NULL CHECK(level_id IN ('basic','intermediate','advanced')),
    access_type       TEXT NOT NULL CHECK(access_type IN ('free','paid')),
    price_cents       INTEGER NOT NULL DEFAULT 0, -- Centavos (ARS)
    currency          TEXT NOT NULL DEFAULT 'ARS',
    duration_days     INTEGER,                    -- NULL = permanente (gratis)
    is_available      INTEGER NOT NULL DEFAULT 1, -- 0 = fuera de venta
    effective_from    TEXT,                       -- ISO 8601, NULL = inmediato
    effective_until   TEXT,                       -- ISO 8601, NULL = indefinido
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL,
    UNIQUE(course_id, level_id)
);
CREATE INDEX cap_course_level_idx ON course_access_policies(course_id, level_id);
CREATE INDEX cap_available_idx ON course_access_policies(is_available, effective_from, effective_until);

-- payment_orders: Órdenes internas (historial completo, permite múltiples compras)
CREATE TABLE payment_orders (
    order_id              TEXT PRIMARY KEY,           -- UUID v4 (referencia interna)
    user_id               TEXT NOT NULL REFERENCES users(user_id),
    course_id             TEXT NOT NULL,
    level_id              TEXT NOT NULL,
    policy_id             TEXT NOT NULL REFERENCES course_access_policies(policy_id),
    amount_cents          INTEGER NOT NULL,           -- Congelado al crear orden
    currency              TEXT NOT NULL DEFAULT 'ARS',
    duration_days         INTEGER,                    -- Congelado (NULL = permanente)
    payment_method        TEXT NOT NULL CHECK(payment_method IN ('mp_checkout_qr')),
    provider              TEXT NOT NULL DEFAULT 'mercadopago',
    external_reference    TEXT NOT NULL UNIQUE,       -- Nuestra ref para MP (≤64 chars)
    provider_order_id     TEXT,                       -- ID devuelto por MP Orders API
    checkout_url          TEXT,                       -- URL checkout online
    qr_payload            TEXT,                       -- qr_data para QR que abre checkout
    status                TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected','expired','cancelled')),
    created_at            TEXT NOT NULL,
    expires_at            TEXT NOT NULL,              -- Expiración orden MP (ej. 30 min)
    paid_at               TEXT,                       -- Confirmación efectiva
    cancelled_at          TEXT,
    idempotency_key       TEXT NOT NULL UNIQUE,       -- X-Idempotency-Key enviada a MP
    -- Permite múltiples órdenes históricas pagadas
    -- Evita órdenes pending duplicadas: índice parcial
);
CREATE INDEX po_user_idx ON payment_orders(user_id);
CREATE INDEX po_status_idx ON payment_orders(status);
CREATE INDEX po_external_ref_idx ON payment_orders(external_reference);
CREATE INDEX po_provider_order_idx ON payment_orders(provider_order_id);
CREATE INDEX po_pending_dedup_idx ON payment_orders(user_id, course_id, level_id, status)
    WHERE status = 'pending';

-- payment_transactions: Operaciones informadas por MP
CREATE TABLE payment_transactions (
    transaction_id      TEXT PRIMARY KEY,           -- UUID v4
    order_id            TEXT NOT NULL REFERENCES payment_orders(order_id),
    provider_tx_id      TEXT,                       -- Payment ID de MP
    type                TEXT NOT NULL,              -- 'payment', 'refund', 'chargeback'
    status              TEXT NOT NULL,              -- 'approved', 'rejected', 'pending', 'refunded', 'charged_back'
    amount_cents        INTEGER NOT NULL,
    currency            TEXT NOT NULL,
    raw_payload         TEXT NOT NULL,              -- JSON completo notificación MP
    received_at         TEXT NOT NULL,
    processed_at        TEXT,
    UNIQUE(order_id, provider_tx_id, type)
);
CREATE INDEX pt_order_idx ON payment_transactions(order_id);
CREATE INDEX pt_provider_tx_idx ON payment_transactions(provider_tx_id);

-- webhook_events: Registro idempotente de notificaciones
CREATE TABLE webhook_events (
    event_id            TEXT PRIMARY KEY,           -- UUID v4
    topic               TEXT NOT NULL,              -- 'orders', 'payment', 'merchant_order', 'chargebacks'
    resource_id         TEXT NOT NULL,              -- ID recurso MP (order_id, payment_id)
    raw_payload         TEXT NOT NULL,              -- JSON completo
    signature_valid     INTEGER NOT NULL DEFAULT 0, -- 1 = firma verificada
    processed           INTEGER NOT NULL DEFAULT 0, -- 1 = procesado sin error
    processing_error    TEXT,
    retry_count         INTEGER NOT NULL DEFAULT 0,
    received_at         TEXT NOT NULL,
    processed_at        TEXT,
    UNIQUE(topic, resource_id)  -- Idempotencia: mismo recurso+topic no se procesa dos veces
);
CREATE INDEX we_topic_resource_idx ON webhook_events(topic, resource_id);
CREATE INDEX we_processed_idx ON webhook_events(processed, retry_count);

-- admin_audit_log: Trazabilidad administrativa
CREATE TABLE admin_audit_log (
    log_id              TEXT PRIMARY KEY,           -- UUID v4
    admin_user_id       TEXT NOT NULL REFERENCES users(user_id),
    action              TEXT NOT NULL,              -- 'create_policy', 'update_price', 'view_order', 'suspend_user', ...
    target_type         TEXT NOT NULL,              -- 'user', 'payment_order', 'enrollment', 'course_policy', ...
    target_id           TEXT,
    details_before      TEXT,                       -- JSON estado anterior
    details_after       TEXT,                       -- JSON estado posterior
    ip_address          TEXT,
    created_at          TEXT NOT NULL
);
CREATE INDEX aal_admin_idx ON admin_audit_log(admin_user_id, created_at);
CREATE INDEX aal_target_idx ON admin_audit_log(target_type, target_id);
```

### 5.3 Entidades Pedagógicas (Existentes — Migración Aditiva)

```sql
-- Migración aditiva: añadir enrollment_id (nullable) a tablas de progreso
-- NO eliminar ni modificar columnas existentes
-- NO añadir FKs NOT NULL que rompan compatibilidad

ALTER TABLE course_progress ADD COLUMN enrollment_id TEXT REFERENCES enrollments(enrollment_id);
ALTER TABLE module_progress ADD COLUMN enrollment_id TEXT REFERENCES enrollments(enrollment_id);
ALTER TABLE exercise_progress ADD COLUMN enrollment_id TEXT REFERENCES enrollments(enrollment_id);
ALTER TABLE learning_attempt ADD COLUMN enrollment_id TEXT REFERENCES enrollments(enrollment_id);
ALTER TABLE competency_award ADD COLUMN enrollment_id TEXT REFERENCES enrollments(enrollment_id);
ALTER TABLE evidence ADD COLUMN enrollment_id TEXT REFERENCES enrollments(enrollment_id);

-- Índices para consultas por enrollment
CREATE INDEX cp_enrollment_idx ON course_progress(enrollment_id);
CREATE INDEX mp_enrollment_idx ON module_progress(enrollment_id);
CREATE INDEX ep_enrollment_idx ON exercise_progress(enrollment_id);
CREATE INDEX la_enrollment_idx ON learning_attempt(enrollment_id);
CREATE INDEX ca_enrollment_idx ON competency_award(enrollment_id);
CREATE INDEX ev_enrollment_idx ON evidence(enrollment_id);
```

---

## 6. Relaciones: user_id, learner_id, enrollment_id

```
┌────────────────────────────────────────────────────────────────────────────┐
│                         RELACIONES DE IDENTIDAD                             │
├────────────────────────────────────────────────────────────────────────────┤
│                                                                            │
│  users (1) ─────────────────────┐                                          │
│      │                          │                                          │
│      │ 1:N                      │ 1:N (opcional, vinculación)              │
│      ▼                          ▼                                          │
│  user_sessions          learner_profile (1) ──────────────────────────┐   │
│      │                          │                                     │   │
│      │                          │ 1:N                                 │   │
│      ▼                          ▼                                     │   │
│  (sesión autenticada)    enrollments (N) ◄───────────────────────────┘   │
│                                  │                                       │
│                                  │ N:1 (payment_order_id, nullable)     │
│                                  ▼                                       │
│                           payment_orders                                 │
│                                                                            │
│  CLAVES:                                                                 │
│  ─────                                                                 │
│  • user_id: Persona registrada (autenticación, roles, pagos)           │
│  • learner_id: Identidad educativa (progreso, intentos, competencias)   │
│  • enrollment_id: Derecho de acceso a UN curso+nivel específico         │
│                                                                            │
│  REGLAS:                                                                 │
│  ──────                                                                 │
│  • Un user_id puede tener MÚLTIPLES learner_id (dispositivos distintos) │
│  • Un learner_id pertenece a MÁXIMO UN user_id (columna user_id UNIQUE) │
│  • Un user_id + course_id + level_id puede tener MÚLTIPLES enrollments  │
│    (historial), pero SOLO UNO con access_status='active' (índice parcial)│
│  • El progreso SIEMPRE se asocia a learner_id (y opcionalmente enrollment_id)│
│  • Vencimiento/revocación de enrollment NO borra progreso               │
└────────────────────────────────────────────────────────────────────────────┘
```

### 6.1 Vinculación de Progreso Anónimo (Claim Flow)

```
ESCENARIO A: Mismo navegador (sesión anónima activa)
────────────────────────────────────────────────────
1. Usuario tiene cookie academylab_session → learner_id_anon con progreso
2. Usuario registra cuenta → user_id_new + learner_id_new (perfil vacío)
3. Login automático → cookie academylab_auth + user_sessions.learner_id = learner_id_anon
4. Backend detecta learner_profile.user_id IS NULL para learner_id_anon
5. UPDATE learner_profile SET user_id = user_id_new WHERE learner_id = learner_id_anon
6. Progreso histórico queda vinculado al nuevo usuario

ESCENARIO B: Dispositivo distinto (sin sesión anónima activa)
──────────────────────────────────────────────────────────────
1. Usuario registra cuenta en dispositivo A → user_id, learner_id_A
2. Usuario tenía progreso en dispositivo B → learner_id_B (user_id = NULL)
3. En dispositivo A: banner "¿Tienes progreso en otro dispositivo?"
4. Usuario solicita código → backend genera claim_token (32 bytes URL-safe)
   - Guarda en learner_profile.claim_token_hash = argon2id(claim_token)
   - learner_profile.claim_token_expires = now() + 24h
   - learner_profile.claim_token_used = 0
5. Usuario ingresa código en dispositivo B
6. Backend valida: hash match ∧ not expired ∧ not used
7. UPDATE learner_profile SET user_id = user_id, claim_token_used = 1
   WHERE learner_id = learner_id_B
8. Progreso de learner_id_B vinculado al usuario
```

---

## 7. Flujos Principales

### 7.1 Registro de Cuenta

```
POST /api/auth/register {email, password, full_name}
    │
    ▼
Validaciones:
  - Email único (users.email UNIQUE)
  - Password: ≥12 chars, zxcvbn score ≥3
  - Rate limit: 5 req/min/IP
    │
    ▼
user_id = uuid4()
password_hash = argon2id.hash(password)
learner_id = uuid4()  -- Nueva identidad educativa
    │
    ▼
TRANSACTION:
  INSERT INTO users (user_id, email, password_hash, full_name, role, status, created_at, updated_at)
  INSERT INTO learner_profile (learner_id, user_id, created_at)
    │
    ▼
Respuesta 201: {user_id, learner_id, message: "Cuenta creada. Verifica tu email."}
    │
    ▼
[FUTURO] Envío email verificación con token (expira 24h, hash en BD)
```

### 7.2 Inicio de Sesión

```
POST /api/auth/login {email, password}
    │
    ▼
Buscar user por email
    │
    ▼
argon2id.verify(password_hash, password) → OK?
    │
    ├─ NO → 401 "Credenciales inválidas" (rate limit 5/min/email)
    │
    └─ SI → session_id = uuid4()
              expires_at = now() + 30 días
              INSERT INTO user_sessions
              Cookie: academylab_auth=session_id; HttpOnly; SameSite=Strict; Secure; Max-Age=2592000
              │
              ▼
              Buscar learner_id vinculado (user_sessions.learner_id OR learner_profile.user_id)
              │
              ▼
              Respuesta 200: {user_id, role, learner_id, email, full_name}
```

### 7.3 Acceso a Curso Gratuito

```
GET /api/learning/start-course?course_id=sql (con cookie academylab_auth)
    │
    ▼
auth_service.validate_session(cookie) → {user_id, role, learner_id}
    │
    ▼
authorization_service.can_access(user_id, 'sql', 'basic')
    │
    ├─ Lee course_access_policies: access_type='free', is_available=1
    │
    ├─ Busca enrollment activa (access_status='active')
    │   ├─ EXISTE → {allowed: true, enrollment_id, learner_id}
    │   └─ NO EXISTE →
    │        enrollment_service.create_free_enrollment(user_id, learner_id, 'sql', 'basic')
    │        → {allowed: true, enrollment_id, learner_id}
    │
    ▼
learning_service.start_course(learner_id, 'sql') → progreso
```

### 7.4 Compra de Curso Pago (Checkout Online)

```
POST /api/payments/create-order {course_id: 'linux', level_id: 'intermediate'}
    │
    ▼
Valida: usuario autenticado, curso existe, política vigente (paid, available)
    │
    ▼
payment_service.create_checkout_order():
  1. policy = SELECT * FROM course_access_policies WHERE course_id='linux' AND level_id='intermediate'
  2. order_id = uuid4()
  3. external_reference = "acad-" + uuid4() (≤64 chars)
  4. idempotency_key = uuid4()
  5. INSERT payment_orders (status='pending', frozen price/duration, expires_at=now()+30min)
  6. LLAMADA MP Orders API:
       POST /v1/orders {
         type: "online",
         processing_mode: "automatic",
         total_amount: "1999.00",
         external_reference: "acad-...",
         description: "Curso Linux Intermedio - academyLab",
         payer: {email: "user@domain.com"},
         notification_url: "https://api.dominio.com/api/webhooks/mercadopago",
         transactions: {payments: [{amount: "1999.00", payment_method: {type: "ticket"}}]}
       }
  7. MP responde: provider_order_id, checkout_url, qr_data
  8. UPDATE payment_orders SET provider_order_id, checkout_url, qr_payload
  9. RETURN {order_id, checkout_url, qr_payload, expires_at}
    │
    ▼
Frontend: Muestra QR (qr_payload) + botón "Abrir en Mercado Pago"
```

### 7.5 Webhook → Activación de Acceso

```
POST /api/webhooks/mercadopago (MP → backend)
Headers: x-signature, x-request-id
Body: {topic: "orders", resource: "order_id_mp", ...}
    │
    ▼
webhook_service.process_webhook():
  1. IDEMPOTENCIA: SELECT 1 FROM webhook_events WHERE topic='orders' AND resource_id='order_id_mp'
     → Si existe: RETURN 200 OK (ya procesado)
  2. INSERT webhook_events (raw_payload, signature_valid=pending)
  3. VALIDAR FIRMA (topic ≠ QR nativo): HMAC-SHA256(payload, webhook_secret) == x-signature
  4. CONSULTAR SOURCE OF TRUTH: GET /v1/orders/{order_id_mp} con Access Token
  5. VERIFICAR:
       - order.external_reference existe en payment_orders con status='pending'
       - order.status == 'approved'
       - order.total_amount == payment_orders.amount_cents / 100
       - order.currency == payment_orders.currency
  6. TRANSACTION (BEGIN IMMEDIATE):
       UPDATE payment_orders SET status='approved', paid_at=now()
       INSERT payment_transactions (type='payment', status='approved', ...)
       enrollment_service.activate_paid_enrollment(
           user_id, learner_id, course_id, level_id,
           payment_order_id, frozen_duration_days)
  7. UPDATE webhook_events SET processed=1, processed_at=now()
  8. RETURN 200 OK
    │
    ▼
Enrollment creada:
  access_source='paid', access_status='active',
  starts_at=paid_at, expires_at=paid_at + duration_days
```

---

## 8. Máquinas de Estados

### 8.1 Órdenes de Pago (`payment_orders.status`)

```
                    ┌─────────────┐
                    │   pending   │ ◄──────────────────┐
                    └──────┬──────┘                    │
                           │                           │
              ┌────────────┼────────────┐              │
              ▼            ▼            ▼              │
        ┌──────────┐ ┌──────────┐ ┌──────────┐        │
        │ approved │ │ rejected │ │ expired  │        │
        └────┬─────┘ └────┬─────┘ └────┬─────┘        │
             │            │            │               │
             │            │            │               │
             ▼            │            │               │
       ┌───────────┐      │            │               │
       │  (webhook  │      │            │               │
       │  approved) │      │            │               │
       └─────┬─────┘      │            │               │
             │            │            │               │
             │            │            │               │
             ▼            ▼            ▼               │
       ┌─────────────────────────────────────┐        │
       │           cancelled (admin)         │ ───────┘
       └─────────────────────────────────────┘
```

**Transiciones válidas:**
- `pending → approved` (webhook pago confirmado)
- `pending → rejected` (webhook pago rechazado)
- `pending → expired` (job expiración: `expires_at < now()` ∧ `status='pending'`)
- `pending → cancelled` (admin cancela antes de pago)
- `approved →` (terminal — no sale)

**Eventos repetidos/tardíos:**
- Webhook `approved` duplicado → idempotencia `webhook_events` lo ignora
- Webhook `rejected` tras `approved` → **imposible** (MP no revierte approved)
- Webhook tardío → consulta `GET /v1/orders/{id}` siempre source of truth

### 8.2 Transacciones (`payment_transactions.status`)

```
                    ┌─────────────┐
                    │   pending   │  (notificación inicial)
                    └──────┬──────┘
                           │
              ┌────────────┼────────────┐
              ▼            ▼            ▼
        ┌──────────┐ ┌──────────┐ ┌──────────┐
        │ approved │ │ rejected │ │ refunded │
        └────┬─────┘ └──────────┘ └────┬─────┘
             │                         │
             │              ┌──────────┴──────────┐
             │              ▼                     ▼
             │        ┌──────────┐           ┌──────────┐
             │        │partial   │           │ charged_ │
             │        │_refund   │           │  back    │
             │        └──────────┘           └──────────┘
```

### 8.3 Accesos / Inscripciones (`enrollments.access_status`)

```
                    ┌─────────────┐
                    │   active    │ ◄──────────────────────────┐
                    └──────┬──────┘                            │
                           │                                   │
        ┌──────────────────┼──────────────────┐                │
        ▼                  ▼                  ▼                │
   ┌─────────┐       ┌───────────┐      ┌─────────┐           │
   │ expired │       │ suspended │      │ revoked │           │
   └────┬────┘       └─────┬─────┘      └────┬────┘           │
        │                  │                  │                │
        │  (job diario     │                  │                │
        │   expires_at     │  (pago parcial   │  (reembolso    │
        │   < now())       │   no revoca)     │   total /      │
        │                  │                  │   contracargo) │
        │                  │                  │                │
        ▼                  ▼                  ▼                │
   ┌─────────────────────────────────────────────────┐        │
   │            (terminal — no reactivan)            │ ───────┘
   └─────────────────────────────────────────────────┘
```

**Reglas críticas:**
- `expired` → permite **nueva compra** (nueva orden → nueva enrollment)
- `revoked` por reembolso/contracargo → **no reactiva** aunque llegue webhook tardío de `approved`
- `suspended` → solo admin o pago parcial; puede volver a `active` si se completa pago
- **Un webhook antiguo NUNCA reactiva un acceso revocado por contracargo posterior**

### 8.4 Escenarios de Concurrencia y Eventos Fuera de Orden

| Escenario | Manejo |
|-----------|--------|
| Pago aprobado + webhook duplicado | Idempotencia `webhook_events(topic, resource_id)` ignora segundo |
| Webhook `approved` llega antes que `payment` notification | Procesador `orders` consulta `GET /v1/orders/{id}` → ve `status=approved` + `payments[0].status=approved` → activa enrollment |
| Webhook `rejected` tras `approved` (imposible en MP) | Si ocurriera: `payment_orders.status` ya es `approved` (terminal), no cambia |
| Contracargo (`chargebacks`) tras enrollment `active` | Webhook `chargebacks` → `payment_orders.status='charged_back'` → `enrollment.access_status='revoked'`, `revoked_reason='chargeback'` |
| Reembolso parcial | `payment_transactions.type='refund', status='partial_refund'` → **NO revoca enrollment** (política: solo reembolso total revoca) |
| Error temporal comunicación MP (webhook no llega) | Job `reconcile_pending_orders` diario: consulta `GET /v1/orders/{id}` para orders `pending` > 1h → sincroniza estado real |
| Orden `expired` pero usuario pagó en MP (race condition) | Job reconciliación detecta `status='approved'` en MP → actualiza orden → activa enrollment |

---

## 9. Integración Propuesta con Mercado Pago

### 9.1 Modalidad Confirmada: Checkout Online (Orders API)

| Aspecto | Decisión |
|---------|----------|
| **API** | Orders API (`/v1/orders`) con `type="online"`, `processing_mode="automatic"` |
| **Flujo** | Backend crea orden → MP devuelve `checkout_url` + `qr_data` → Frontend muestra QR + botón |
| **QR** | Contiene `checkout_url` — al escanear, abre checkout MP en navegador móvil |
| **Pago** | Usuario paga en MP (tarjeta, efectivo, transferencia) → MP notifica via webhook |
| **Confirmación** | Webhook `topic=orders` → Backend consulta `GET /v1/orders/{id}` → Verifica → Activa enrollment |
| **Moneda** | ARS (centavos en BD, string "1999.00" en MP) |
| **Idempotencia** | `X-Idempotency-Key` (UUID v4) en header al crear orden |

### 9.2 QR Nativo (Mercado Pago Point / QR Code) — **DESCARTADO para MVP**

| Razones técnicas |
|------------------|
| Requiere `external_pos_id` (caja/sucursal física registrada en MP) |
| Diseñado para **pagos presenciales** (comercio, delivery) |
| Comprador debe escanear QR **físicamente** con app MP |
| No hay checkout web — incompatible con venta remota de cursos digitales |
| Notificaciones **sin firma secreta** (doc MP: "QR Code notifications cannot be verified using the secret signature") |
| **Conclusión:** No viable para plataforma educativa online. Revisar solo si MP habilita "QR dinámico remoto" en futuro. |

### 9.3 Procesamiento de Webhooks — Diseño Robusto

```python
# Pseudódigo del flujo de procesamiento
async def process_mp_webhook(payload: dict, headers: dict) -> Response:
    topic = payload.get("topic")           # "orders", "payment", "chargebacks", "merchant_order"
    resource_id = payload.get("resource")  # order_id, payment_id, etc.
    
    # 1. IDEMPOTENCIA - Registro atómico
    event_id = await db.insert_webhook_event(
        topic=topic,
        resource_id=resource_id,
        raw_payload=payload,
        signature_header=headers.get("x-signature")
    )
    if event_id is None:  # UNIQUE violation = ya procesado
        return Response(200, "OK")
    
    # 2. VALIDAR FIRMA (no aplica QR nativo)
    if topic not in QR_NATIVE_TOPICS:
        if not verify_hmac_sha256(payload, headers["x-signature"], MP_WEBHOOK_SECRET):
            await db.update_webhook_event(event_id, signature_valid=0, error="invalid_signature")
            return Response(400, "Invalid signature")
        await db.update_webhook_event(event_id, signature_valid=1)
    
    # 3. CONSULTAR SOURCE OF TRUTH EN MP
    mp_resource = await mp_client.get_resource(topic, resource_id)
    
    # 4. PROCESAR SEGÚN TOPIC
    if topic == "orders":
        await process_order_webhook(mp_resource, event_id)
    elif topic == "payment":
        await process_payment_webhook(mp_resource, event_id)
    elif topic == "chargebacks":
        await process_chargeback_webhook(mp_resource, event_id)
    # ...
    
    # 5. MARCAR PROCESADO
    await db.update_webhook_event(event_id, processed=1, processed_at=now_utc())
    return Response(200, "OK")
```

**Validaciones obligatorias en `process_order_webhook`:**
1. `order.external_reference` existe en `payment_orders` con `status='pending'`
2. `order.status == 'approved'`
3. `order.total_amount == payment_orders.amount_cents / 100` (centavos ↔ string)
4. `order.currency == payment_orders.currency`
5. `order.payer.email == users.email` (opcional, defensa en profundidad)

**Reintentos MP:** MP reintenta cada 15 min (3 veces) → intervalos crecientes. Nuestro endpoint **siempre responde 200 OK < 22s**. Procesamiento pesado en background si necesario.

### 9.4 Conciliación Diaria (Job Batch)

```python
async def reconcile_pending_orders():
    # 1. Órdenes pending > 1h sin webhook
    stale_orders = await db.query("""
        SELECT * FROM payment_orders 
        WHERE status='pending' AND created_at < datetime('now', '-1 hour')
    """)
    
    for order in stale_orders:
        mp_order = await mp_client.get_order(order.provider_order_id)
        if mp_order.status == "approved":
            await process_approved_order(order, mp_order)
        elif mp_order.status in ("rejected", "cancelled"):
            await db.update_order_status(order.order_id, mp_order.status)
    
    # 2. Órdenes approved sin enrollment (fallo activación)
    orphan_approved = await db.query("""
        SELECT po.* FROM payment_orders po
        LEFT JOIN enrollments e ON e.payment_order_id = po.order_id
        WHERE po.status='approved' AND e.enrollment_id IS NULL
    """)
    for order in orphan_approved:
        await enrollment_service.activate_paid_enrollment(...)
    
    return {"synced": len(stale_orders) + len(orphan_approved)}
```

---

## 10. Seguridad

| Área | Medida |
|------|--------|
| **Hash contraseñas** | Argon2id (memory_cost=65536, time_cost=3, parallelism=4) — `passlib` o `argon2-cffi` |
| **Cookies sesión** | `academylab_auth`: HttpOnly, SameSite=Strict, Secure, Max-Age=2592000 (30d), Path=/ |
| **Cookies legacy** | `academylab_session`: mantener para compatibilidad terminal virtual (HttpOnly, SameSite=Strict) |
| **CSRF** | SameSite=Strict mitiga en navegadores modernos. Endpoints críticos (cambio password, admin) añaden header `X-CSRF-Token` validado server-side (double submit cookie) |
| **Rate limiting** | Login: 5/min/IP + 5/min/email. Register: 5/min/IP. Password reset request: 3/h/email. Checkout: 10/min/user |
| **Verificación email** | Token 32 bytes URL-safe → hash Argon2id en BD → expira 24h → uso único |
| **Recuperación password** | Token 32 bytes → hash en BD → expira 1h → uso único → invalida todas las sessions del usuario |
| **Protección enumeración** | Login/Register/Reset responden mismo mensaje genérico ("Si el email existe, recibirás instrucciones") |
| **Auditoría admin** | Toda acción admin registra en `admin_audit_log` con before/after JSON, IP, timestamp |
| **Separación permisos** | Middleware `require_auth` + `require_admin`. Rutas `/api/admin/*` solo `role='admin'` |
| **Validación entradas** | Todos los endpoints: validación estricta de tipos, longitudes, enums, UUIDs. Sin SQL dinámico. |
| **Secretos MP** | Variables de entorno: `MP_ACCESS_TOKEN_TEST`, `MP_ACCESS_TOKEN_PROD`, `MP_WEBHOOK_SECRET_TEST`, `MP_WEBHOOK_SECRET_PROD`, `MP_MODE=test|prod`. **Nunca en repo ni logs**. |
| **Importes monetarios** | **Solo enteros (centavos)** en BD y lógica. Conversión a string "1999.00" solo al llamar MP API. |
| **Fechas** | Persistencia: UTC ISO 8601. Presentación: zona horaria `America/Argentina/Cordoba`. |

---

## 11. Riesgos y Decisiones Pendientes

| Riesgo | Impacto | Mitigación / Decisión Pendiente |
|--------|---------|---------------------------------|
| **QR Nativo no viable online** | Medio | Confirmado: solo Checkout Online. Documentar límite. |
| **Webhook MP sin firma para QR** | Alto | Usar solo `orders` topic (tiene firma) + `GET /v1/orders/{id}` como source of truth. |
| **Migración progreso anónimo → cuenta** | Alto | Claim flow por sesión activa + código 24h para dispositivo distinto. Requiere UX testing. |
| **Proveedor email (verificación/reset)** | Medio | **Pendiente:** ¿SMTP propio? ¿SendGrid? ¿Resend? ¿AWS SES? Definir antes de implementar auth. |
| **Login social (Google/GitHub)** | Bajo | **Pendiente:** ¿Requerido MVP? Si sí, añadir `oauth_providers` tabla y flujo OAuth2. |
| **Política reembolso parcial** | Bajo | Diseño actual: **solo reembolso total revoca acceso**. Confirmar con stakeholder. |
| **Notificaciones al alumno** | Medio | **Pendiente:** Email/push al vencer acceso, pago aprobado, reembolso — ¿MVP o post-MVP? |
| **Facturación (AFIP)** | Alto | **Pendiente:** ¿Generar factura automática o solo comprobante MP? Requiere integración AFIP. |
| **Concurrencia webhook + enrollment** | Alto | `BEGIN IMMEDIATE` + UNIQUE constraints + idempotencia `webhook_events`. Testear stress. |
| **Admin panel mínimo vs completo** | Medio | MVP: solo lectura + suspender usuario + ver órdenes + CRUD políticas. No analytics. |
| **WSL / Linux real + auth** | Bajo | `linux_runtime.py` usa `learner_id`. Mantener: `learner_id` = `learner_profile.learner_id` (vinculado a `user_id` o no). No romper ejercicios reales. |
| **Cookie dual (legacy + auth)** | Bajo | Mantener ambas. `academylab_session` para terminal virtual; `academylab_auth` para API autenticadas. Frontend maneja ambas. |
| **PCI DSS / Datos tarjeta** | Crítico | **Nunca** tocamos datos de tarjeta. MP maneja todo en su checkout. Solo `external_reference`, `order_id`, `amount` en nuestra BD. |

---

## 12. Plan de Implementación por Etapas

### Etapa 1: Identidad, Registro y Autenticación (2-3 semanas)

| Objetivo | Implementar auth_service, user_sessions, registro, login, logout, reset password, middleware |
|----------|-----------------------------------------------------------------------------------------------|
| **Archivos nuevos** | `web/auth_service.py`, `web/authorization_service.py`, `web/enrollment_service.py` |
| **Archivos modificados** | `web/platform_server.py` (rutas `/api/auth/*`, middleware), `web/progress_store.py` (migración `learner_profile.user_id`) |
| **Migración BD** | `users`, `user_sessions`, `learner_profile.user_id` (UNIQUE WHERE NOT NULL) |
| **Dependencias** | `argon2-cffi` o `passlib[argon2]` |
| **Riesgos** | Migración BD sin downtime; compatibilidad cookie legacy |
| **Criterios de aceptación** | Registro → login → sesión válida → logout → reset password flow completo. Tests unitarios ≥90%. |
| **Pruebas** | Unit: hash, validación, tokens, rate limits. Integración: registro→login→acceso→logout→reset. |

### Etapa 2: Vinculación de Identidades Anónimas (1-2 semanas)

| Objetivo | Permitir a usuario registrado reclamar progreso de sesión anónima (mismo dispositivo y distinto) |
|----------|--------------------------------------------------------------------------------------------------|
| **Archivos nuevos** | `web/claim_service.py` (lógica claim token) |
| **Archivos modificados** | `web/auth_service.py` (auto-vinculación en login), `web/platform_server.py` (endpoint `/api/auth/link-anonymous-progress`) |
| **Migración BD** | `learner_profile.claim_token_hash`, `claim_token_expires_at`, `claim_token_used` |
| **Dependencias** | Etapa 1 completa |
| **Riesgos** | UX confuso si no se detecta auto; seguridad claim token |
| **Criterios de aceptación** | Usuario con progreso anónimo en navegador A → registra en A → progreso vinculado automático. Usuario en B → código 24h → vincula progreso de B. |
| **Pruebas** | Escenario A (auto), Escenario B (claim token), Intento doble claim (rechazado), Token expirado. |

### Etapa 3: Políticas Comerciales de Cursos (1 semana)

| Objetivo | Separar catálogo educativo de política comercial; cargar políticas en BD |
|----------|-------------------------------------------------------------------------|
| **Archivos nuevos** | `web/catalog/course_policies.json` (config), `web/policy_service.py` |
| **Archivos modificados** | `web/learning_service.py` (get_course incluye access_type/price/duration), `web/platform_server.py` (catálogo público) |
| **Migración BD** | `course_access_policies` |
| **Dependencias** | Ninguna (independiente) |
| **Riesgos** | No romper catálogo educativo existente |
| **Criterios de aceptación** | `GET /api/learning/course?course_id=linux` devuelve `access_type`, `price_cents`, `duration_days`, `is_available`. Políticas editables solo por admin. |
| **Pruebas** | CRUD políticas (admin), catálogo público refleja cambios, curso gratis vs pago diferenciado. |

### Etapa 4: Inscripciones y Autorización de Acceso (1-2 semanas)

| Objetivo | Implementar enrollment_service, authorization_service, job expiración diaria |
|----------|------------------------------------------------------------------------------|
| **Archivos nuevos** | `web/enrollment_service.py` (ya en Etapa 1), `web/authorization_service.py` (ya en Etapa 1), `web/jobs/expire_enrollments.py` |
| **Archivos modificados** | `web/learning_service.py` (`start_course` delega en authorization_service), `web/platform_server.py` (rutas `/api/enrollments`) |
| **Migración BD** | `enrollments`, `enrollment_id` en tablas progreso (nullable) |
| **Dependencias** | Etapas 1, 3 |
| **Riesgos** | Race condition inscripción duplicada; job expiración no bloquea BD |
| **Criterios de aceptación** | Curso gratis: inscripción automática al acceder. Curso pago: 403 INSCRIPTION_REQUIRED sin compra. Job diario marca `expired` correctamente. Acceso vencido → progreso intacto. |
| **Pruebas** | Inscripción gratis, acceso pago sin compra, acceso pago con compra, expiración, renovación, progreso preservado. |

### Etapa 5: Integración Checkout Online Mercado Pago (3-4 semanas)

| Objetivo | Implementar payment_service, mercadopago_client, webhook_service, conciliación |
|----------|-------------------------------------------------------------------------------|
| **Archivos nuevos** | `web/payment_service.py`, `web/mercadopago_client.py`, `web/webhook_service.py`, `web/jobs/reconcile_orders.py` |
| **Archivos modificados** | `web/platform_server.py` (rutas `/api/payments/*`, `/api/webhooks/mercadopago`), `web/enrollment_service.py` (activación por pago) |
| **Migración BD** | `payment_orders`, `payment_transactions`, `webhook_events`, `admin_audit_log` |
| **Dependencias** | Etapas 1, 3, 4. Cuenta MP Developer + credenciales test. |
| **Riesgos** | Webhook idempotencia, conciliación estados, manejo reembolsos/contracargos, seguridad credenciales |
| **Criterios de aceptación** | Usuario compra en sandbox → webhook recibido → enrollment activa → acceso inmediato. Expiración orden → status expired. Reembolso total → enrollment revoked. Contracargo → enrollment revoked. Job conciliación corrige huérfanos. |
| **Pruebas** | Unit: client MP (mock), webhook validation, idempotencia. Integración: sandbox MP end-to-end. E2E: compra→acceso→expiración→renovación→reembolso→contracargo. |

### Etapa 6: Administración y Auditoría (2-3 semanas)

| Objetivo | Panel admin funcional: usuarios, políticas, órdenes, transacciones, webhooks, auditoría |
|----------|-----------------------------------------------------------------------------------------|
| **Archivos nuevos** | `web/admin_service.py`, Frontend admin (HTML/JS nuevo bajo `web/admin/`) |
| **Archivos modificados** | `web/platform_server.py` (rutas `/api/admin/*` con `require_admin`), `web/auth_service.py` (CLI `create_admin`) |
| **Migración BD** | Ninguna nueva (usa tablas existentes) |
| **Dependencias** | Etapas 1-5 |
| **Riesgos** | Acceso no autorizado, auditoría incompleta, UX admin |
| **Criterios de aceptación** | Admin lista usuarios, suspende, ve órdenes, ve transacciones, ve webhooks, edita políticas, ve auditoría. **No puede** aprobar pagos, habilitar cursos manualmente, simular webhooks. CLI `create_admin` crea primer admin de forma segura. |
| **Pruebas** | Unit: admin_service. Integración: endpoints admin con auth. Security: non-admin rechazado, auditoría inmutable. |

### Etapa 7: Pruebas Integrales, Seguridad y Endurecimiento (2-3 semanas)

| Objetivo | Validar arquitectura completa, seguridad, performance, edge cases |
|----------|-------------------------------------------------------------------|
| **Archivos nuevos** | `web/tests/test_auth.py`, `web/tests/test_payments.py`, `web/tests/test_enrollments.py`, `web/tests/test_admin.py`, `web/tests/test_security.py` |
| **Archivos modificados** | `web/tests/conftest.py` (fixtures), CI/CD config |
| **Dependencias** | Etapas 1-6 completas |
| **Riesgos** | Cobertura insuficiente, falsos positivos, performance |
| **Criterios de aceptación** | Cobertura ≥90% módulos nuevos. 0 hallazgos críticos security review. Load test 100 usuarios concurrentes <2s p95. E2E: usuario anónimo → registro → vincula progreso → compra → accede → vence → renueva. |
| **Pruebas** | Unit, integración, E2E, security (OWASP Top 10), load, chaos (webhook duplicado, orden tardía, contracargo post-reembolso). |

---

## 13. Criterios de Aceptación Arquitectónicos (No Funcionales)

| Criterio | Descripción |
|----------|-------------|
| **Separación de dominios** | `learning_service` no importa `payment_service`, `auth_service`, `enrollment_service`. No conoce `Mercado Pago`, `price`, `duration`, `payment_order`. |
| **Cambio de proveedor de pagos** | Reemplazar `mercadopago_client.py` y `webhook_service.py` sin tocar `learning_service` ni `progress_store`. |
| **Modificación de políticas comerciales** | Cambiar precios, duraciones, gratuidad en `course_access_policies` sin migrar BD pedagógica ni redeploy de motor educativo. |
| **Preservación de progreso** | `DELETE FROM enrollments WHERE user_id=X` **no** borra filas en `learning_attempt`, `exercise_progress`, `competency_award`, `evidence` (FK nullable). |
| **Vinculación segura** | Claim flow previene apropiación: requiere posesión de sesión anónima O código 24h hash-verificado. |
| **Idempotencia pagos** | Mismo `external_reference` + `provider_order_id` + webhook duplicado → una sola enrollment activada. |
| **Auditoría completa** | Toda acción admin, todo webhook procesado, todo cambio de estado de orden/enrollment registrado con before/after. |
| **Sin floats monetarios** | `grep -r "float.*amount\|amount.*float" web/` → 0 resultados. Solo `INTEGER cents`. |
| **Fechas UTC** | `grep -r "datetime.now()\|time.time()" web/` (excluyendo tests) → solo UTC ISO 8601. |

---

## 14. Confirmación de Integridad del Proyecto (ETAPA 0.1)

| Componente | Estado | Verificación |
|------------|--------|--------------|
| **Código fuente** | ✅ Intacto | `git diff --name-only` = 0 archivos modificados durante esta etapa |
| **Catálogos JSON** | ✅ Intactos | Solo lectura para análisis |
| **SQLite `learning_progress.sqlite3`** | ✅ Intacta | No consultas WRITE ejecutadas |
| **SQLite `environment_sessions.sqlite3`** | ✅ Intacta | No accesada |
| **WSL / Ubuntu-24.04** | ✅ Intacto | No comandos `wsl` ejecutados |
| **Puertos 8765/8766** | ✅ Intactos | No servidores iniciados/detenidos |
| **Dependencias Python** | ✅ Intactas | No `pip install` / `pip uninstall` |
| **AWS / Costos** | ✅ Sin impacto | No operaciones AWS |
| **Commits / Push** | ✅ Ninguno | `git log --oneline -1` = `8e3b71c` (sin cambios) |
| **Documentación creada** | ✅ `docs/arquitectura-identidad-acceso-pagos.md` | Este documento |

---

## 15. Conclusión

La arquitectura propuesta cumple con el **principio arquitectónico obligatorio**: **separación estricta de tres dominios** (pedagógico, identidad/autorización, comercial/pagos) con una **capa de autorización única** como punto de decisión de acceso.

El dominio pedagógico existente (`learning_service`, `progress_store`, catálogos JSON, motor virtual Linux, WSL real) **permanece inalterado** y continúa funcionando independientemente de políticas comerciales, pagos, vencimientos o proveedores de pago.

El modelo de datos corrige las restricciones identificadas:
- **Órdenes**: Permite historial completo de compras, evita solo `pending` duplicados (índice parcial)
- **Inscripciones**: Permite historial completo, garantiza un solo `active` por usuario/curso/nivel (índice parcial)
- **Políticas**: Precio y duración congelados en la orden; cambios posteriores no afectan accesos adquiridos

La integración con Mercado Pago usa **exclusivamente Checkout Online (Orders API)** — QR Nativo descartado por incompatibilidad técnica con ventas remotas. El procesamiento de webhooks sigue **source of truth** (consulta `GET /v1/orders/{id}`), idempotencia estricta y conciliación diaria.

El plan de implementación en **7 etapas pequeñas, ordenadas y verificables** permite entregas incrementales con criterios de aceptación medibles, minimizando riesgo y permitiendo validación temprana.

**La Etapa 0.1 está completa.** Se entrega exclusivamente este documento de arquitectura actualizado. No se modificó código, BD, ni estado operativo.