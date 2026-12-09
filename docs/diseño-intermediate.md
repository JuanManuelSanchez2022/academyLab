# Diseño Intermediate — academyLab

## 1. Diagnóstico del Estado Actual

### Módulo Intermediate Existente
- **1 módulo implementado**: `support-incident-analysis` (Production Support)
- **Cursos Basic completos**: 6 cursos (Linux, SQL, AWS, Networking, Python, Production Support)
- **Catálogo `learning_catalog.json`**: Define `contents`, `prerequisites`, `competency_ids` para intermediate de los 6 cursos, pero **sin `module_ids`**
- **Archivo `intermediate_courses.json`**: Solo contiene Production Support con 1 módulo

### Competencias Intermediate Declaradas (learning_catalog.json)
| Curso | Competencia ID | Título |
|-------|---------------|--------|
| Linux | `linux-intermediate-troubleshooting` | Diagnosticar problemas habituales en Linux |
| Networking | `networking-intermediate-diagnostics` | Diagnosticar fallas habituales de conectividad |
| SQL | `sql-intermediate-investigation` | Investigar excepciones con consultas relacionales |
| AWS | `aws-intermediate-observability` | Interpretar señales y flujos de servicios AWS |
| Python | `python-intermediate-data` | Procesar datos operativos con validaciones |
| Production Support | `support-intermediate-investigation` | Investigar y escalar incidentes con evidencia |

### Prerrequisitos Declarados
- **Linux Intermediate**: `linux-basic-operations` + Ubuntu operativo
- **Networking Intermediate**: `networking-basic-concepts` + `linux-basic-operations`
- **SQL Intermediate**: `sql-basic-queries`
- **AWS Intermediate**: `aws-basic-concepts` + `sql-basic-queries`
- **Python Intermediate**: `python-basic-programming`
- **Production Support Intermediate**: Todas las 6 competencias Basic + `support-basic-triage`

---

## 2. Matriz de Reutilización — 7 Módulos Intermediate

> **Nota**: El catálogo prevé un curso intermediate por cada curso técnico. Production Support actúa como eje integrador. La estructura de 7 módulos se distribuye entre los cursos técnicos (1 cada uno) + 1 módulo integrador adicional en Production Support.

| # | Módulo ID | Curso | Objetivo | Competencias Basic Reutilizadas | Archivos/IDs a Reutilizar | Nueva Dificultad | Tipo |
|---|-----------|-------|----------|--------------------------------|---------------------------|------------------|------|
| 1 | `linux-intermediate-troubleshooting` | Linux | Diagnosticar problemas combinando logs, procesos, permisos y recursos | `linux-basic-operations`, `networking-basic-concepts` | `linux-log-investigation`, `linux-processes`, `linux-system-diagnostics`, `linux-network-diagnostics`, `linux-support-workflow` | Correlacionar múltiples fuentes; investigar sin acceso root; validar hipótesis con evidencia | ADAPTAR + NUEVO |
| 2 | `sql-intermediate-investigation` | SQL | Investigar anomalías con JOIN, subconsultas y análisis temporal | `sql-basic-queries`, `python-basic-programming` | `sql-operational-queries` (processor `basic_status_counts`), Python processors | JOIN entre operaciones y eventos; subconsultas correlacionadas; análisis de tendencias | ADAPTAR + NUEVO |
| 3 | `aws-intermediate-observability` | AWS | Interpretar CloudWatch logs/métricas/alarmas y correlacionar con evidencia local | `aws-basic-concepts`, `sql-basic-queries`, `networking-basic-concepts` | `aws-observability-introduction`, `aws-support-integration`, `aws-cloud-computing-foundations` | Leer métricas sintéticas; distinguir señal de ruido; correlacionar alarmas con logs | ADAPTAR + NUEVO |
| 4 | `networking-intermediate-diagnostics` | Networking | Diagnosticar fallas de conectividad multi-capa con evidencia sintética | `networking-basic-concepts`, `linux-basic-operations` | `networking-diagnostics-evidence`, `networking-tcp-udp-ports`, `networking-dns-resolution` | Correlacionar DNS + transporte + HTTP; distinguir cliente/servidor/red; validar hipótesis | ADAPTAR + NUEVO |
| 5 | `python-intermediate-data` | Python | Procesar logs/JSON/CSV con validaciones y automatizaciones seguras | `python-basic-programming`, `sql-basic-queries`, `linux-basic-operations` | `python-csv-errors`, `python-functions`, `python-support-basics`, processors existentes | Lectura JSON Lines; validación esquemas; manejo errores; automatización idempotente | ADAPTAR + NUEVO |
| 6 | `support-incident-analysis` | Production Support | **EXISTENTE** — Analizar incidentes multi-componente con hipótesis y evidencia | `support-basic-triage` + 5 técnicas Basic | Módulo ya implementado en `intermediate_courses.json` | — | REUTILIZAR |
| 7 | `support-cross-domain-investigation` | Production Support | Investigar incidente que requiere correlacionar Linux + SQL + AWS + Networking + Python | **Todas las 6 competencias Basic** + `support-intermediate-investigation` | `support-incident-analysis`, todos los módulos Basic transversales | Incidente end-to-end; priorización multi-fuente; escalamiento con evidencia consolidada | NUEVO |

---

## 3. Detalle por Módulo

### Módulo 1: `linux-intermediate-troubleshooting` (Linux)
**Objetivo**: Diagnosticar problemas combinando investigación de logs, procesos, permisos, recursos y conectividad básica.

| Elemento | Clasificación | Detalle |
|----------|--------------|---------|
| `guided_practice` | ADAPTAR | Reutilizar `linux-logs-guided` + `linux-processes-guided` + `linux-system-guided` en secuencia |
| `independent_practice` | NUEVO | Escenario: "Servicio degradado — identificar si es CPU, memoria, disco, proceso colgado o red" |
| `assessment` | ADAPTAR | 5 preguntas conceptuales sobre diagnóstico multi-fuente |
| **Contenido reutilizable** | REUTILIZAR | Explicaciones de `linux-log-investigation`, `linux-processes`, `linux-system-diagnostics`, `linux-network-diagnostics`, `linux-support-workflow` |
| **Nuevo conocimiento** | NUEVO | Metodología USE/RED; correlación temporal; validación sin root; escalamiento a admin Linux |

### Módulo 2: `sql-intermediate-investigation` (SQL)
**Objetivo**: Investigar anomalías operativas usando JOIN, subconsultas y análisis temporal sobre datos relacionales.

| Elemento | Clasificación | Detalle |
|----------|--------------|---------|
| `guided_practice` | ADAPTAR | Extender `sql-operational-queries` con JOIN a tabla `events` (sintética) |
| `independent_practice` | NUEVO | Consultar operaciones fallidas + eventos asociados; detectar patrones temporales |
| `assessment` | ADAPTAR | 5 preguntas: JOIN, subconsultas, ventanas temporales, agregaciones condicionales |
| **Contenido reutilizable** | REUTILIZAR | Tabla `operations` + nueva tabla `events` (fixture local); processor `basic_status_counts` extendido |
| **Nuevo conocimiento** | NUEVO | JOIN tipos; subconsultas correlacionadas; CTE; análisis de gaps temporales; correlación SQL+logs |

### Módulo 3: `aws-intermediate-observability` (AWS)
**Objetivo**: Interpretar señales de observabilidad (logs, métricas, alarmas) y correlacionar con evidencia local sin acceder a AWS real.

| Elemento | Clasificación | Detalle |
|----------|--------------|---------|
| `guided_practice` | ADAPTAR | Reutilizar `aws-observability-introduction` + `aws-support-integration` con datos CloudWatch sintéticos |
| `independent_practice` | NUEVO | Dado log + métrica + alarma sintéticos: identificar servicio afectado, ventana, hipótesis |
| `assessment` | ADAPTAR | 5 preguntas: CloudWatch Logs vs Metrics; alarmas compuestas; dimensiones; correlación |
| **Contenido reutilizable** | REUTILIZAR | Conceptos de `aws-observability-introduction`, `aws-cloud-computing-foundations`, `aws-iam-security` |
| **Nuevo conocimiento** | NUEVO | Log Insights (conceptual); métricas compuestas; alarmas compuestas; Athena/Glue (referencia); costo de observabilidad |

### Módulo 4: `networking-intermediate-diagnostics` (Networking)
**Objetivo**: Diagnosticar fallas de conectividad multi-capa correlacionando DNS, transporte, TLS y HTTP con evidencia sintética.

| Elemento | Clasificación | Detalle |
|----------|--------------|---------|
| `guided_practice` | ADAPTAR | Secuencia: `networking-dns-resolution` → `networking-tcp-udp-ports` → `networking-diagnostics-evidence` |
| `independent_practice` | NUEVO | Escenario: "Cliente reporta fallo intermitente — dado DNS OK, TCP OK, HTTP 502: ¿dónde está el problema?" |
| `assessment` | ADAPTAR | 5 preguntas: diagnóstico por capas; timeouts; certificados; balanceadores; correlación temporal |
| **Contenido reutilizable** | REUTILIZAR | Todos los 6 módulos Basic de Networking |
| **Nuevo conocimiento** | NUEVO | Diagnóstico sistemático por capas; patrones de fallo comunes; validación sin acceso a infraestructura |

### Módulo 5: `python-intermediate-data` (Python)
**Objetivo**: Procesar evidencia operativa (logs JSON Lines, CSV, JSON) con validaciones, manejo de errores y automatizaciones idempotentes.

| Elemento | Clasificación | Detalle |
|----------|--------------|---------|
| `guided_practice` | ADAPTAR | Extender `python-csv-errors` y `python-functions` con lectura JSON + validación esquema |
| `independent_practice` | NUEVO | Procesar archivo JSON Lines de eventos; validar campos obligatorios; generar resumen + alertas |
| `assessment` | ADAPTAR | 5 preguntas: JSON parsing; validación; manejo excepciones; idempotencia; logging estructurado |
| **Contenido reutilizable** | REUTILIZAR | Processors existentes (`basic_status_counts`, `pending_amount_sum`, `capstone_summary`); estructura `python_result` |
| **Nuevo conocimiento** | NUEVO | `json` module; `jsonschema` (conceptual); validación defensiva; reintentos con backoff; archivos rotativos |

### Módulo 6: `support-incident-analysis` (Production Support) — **EXISTENTE**
**Objetivo**: Analizar incidentes construyendo y validando hipótesis con evidencia, diferenciando síntoma/causa, priorizando y escalando.

| Elemento | Estado |
|----------|--------|
| `guided_practice` | ✅ `support-incident-analysis-guided-classification` (choice) |
| `independent_practice` | ✅ `support-incident-analysis-independent-report` (incident_report) |
| `assessment` | ✅ `support-incident-analysis-assessment` (5 preguntas conceptuales) |
| **No requiere cambios** | REUTILIZAR tal cual |

### Módulo 7: `support-cross-domain-investigation` (Production Support) — **NUEVO**
**Objetivo**: Investigar incidente end-to-end que requiere correlacionar evidencia de Linux, SQL, AWS, Networking y Python.

| Elemento | Clasificación | Detalle |
|----------|--------------|---------|
| `guided_practice` | NUEVO | Escenario guiado: dado log Linux + query SQL + métrica AWS + traza red + script Python → identificar raíz |
| `independent_practice` | NUEVO | Incidente completo sintético: 5 fuentes de evidencia; alumno prioriza, hipotetiza, valida, documenta |
| `assessment` | NUEVO | 5 preguntas: correlación multi-fuente; priorización; límites de evidencia; escalamiento consolidado; validación |
| **Contenido reutilizable** | REUTILIZAR | Todos los módulos Basic + `support-incident-analysis`; exercise types `choice`, `incident_report`, `sql_query`, `python_result` |
| **Nuevo conocimiento** | NUEVO | Metodología incidente end-to-end; matriz de correlación; informe técnico consolidado; criterios de cierre |

---

## 4. Progresión Pedagógica Recomendada

```
Orden sugerido (respetando prerrequisitos declarados):

1. sql-intermediate-investigation
   └─ Requiere: sql-basic-queries ✓
   └─ Base para correlación de datos en módulos posteriores

2. python-intermediate-data
   └─ Requiere: python-basic-programming ✓
   └─ Herramienta transversal para procesar evidencia en otros módulos

3. networking-intermediate-diagnostics
   └─ Requiere: networking-basic-concepts + linux-basic-operations ✓
   └─ Diagnóstico de conectividad aplicable a investigación AWS/Linux

4. linux-intermediate-troubleshooting
   └─ Requiere: linux-basic-operations + networking-basic-concepts ✓
   └─ Integración de diagnóstico Linux con red

5. aws-intermediate-observabilidad
   └─ Requiere: aws-basic-concepts + sql-basic-queries ✓
   └─ Observabilidad cloud usando SQL para consultar métricas

6. support-incident-analysis (EXISTENTE)
   └─ Requiere: 6 competencias Basic + support-basic-triage ✓
   └─ Metodología de análisis de incidentes

7. support-cross-domain-investigation
   └─ Requiere: support-intermediate-investigation + 5 módulos técnicos intermediate ✓
   └─ Capstone integrador del nivel Intermediate
```

**Justificación**: 
- SQL y Python primero: son herramientas transversales de análisis de datos
- Networking y Linux: diagnóstico de infraestructura
- AWS: observabilidad cloud (usa SQL/Python)
- Production Support: integra todo (módulo 6 metodología, módulo 7 capstone)

---

## 5. Contenidos que Realmente Deberán Crearse (NUEVO)

| Archivo | Qué Contiene |
|---------|-------------|
| `web/catalog/intermediate_courses.json` | 6 nuevos módulos (agregar a courses[].modules) |
| `web/catalog/learning_catalog.json` | Agregar 6 `module_ids` en courses[].contents_by_level.intermediate.module_ids + 6 entradas en `modules[]` + 6 evaluaciones en `evaluations[]` |
| Contenido módulos 1-5, 7 | 6 archivos JSON o inline en `intermediate_courses.json` (estructura igual a Basic) |
| Fixtures sintéticos | Nuevos CSVs/JSONs para SQL events, Python JSON Lines, AWS CloudWatch sintético, Networking trazas |

---

## 6. Riesgos, Dependencias y Decisiones Pendientes

| Riesgo | Mitigación |
|--------|------------|
| **Prerrequisitos circulares** | Validar grafo de dependencias antes de implementar; usar `learning_service._assert_prerequisites` |
| **Duplicación de contenido Basic** | Regla: solo referenciar (`explanation` remite a módulo Basic), no copiar |
| **Fixtures sintéticos coherentes** | Definir esquema compartido de `operations`, `events`, `logs` en `web/course_data/` |
| **Evaluaciones sin answer keys expuestas** | Reutilizar patrón `assessment` actual (server-side scoring) |
| **Bloqueo `_check_status` en Linux** | No afecta módulos 1-5, 7 (no requieren Ubuntu real); módulo 1 usa virtual engine |
| **4 fallos Linux Virtual Engine** | Ajenos a Intermediate; documentar como deuda separada |

---

## 7. Decisiones Arquitectónicas a Confirmar

1. **¿Un archivo por módulo o todo en `intermediate_courses.json`?** → Recomendado: un archivo por curso (`linux_intermediate.json`, etc.) cargado por `content(level_id)` existente
2. **¿Nuevos processors Python o extender existentes?** → Extender: agregar parámetros opcionales a `basic_status_counts`, `pending_amount_sum`, `capstone_summary`
3. **¿Fixtures compartidos o por módulo?** → Compartidos en `web/course_data/` con esquemas documentados
4. **¿Test nuevos en `test_p0_basic_courses.py` o archivo aparte?** → Archivo aparte `test_intermediate_courses.py`

---

**Fin del diseño**. Listo para dividir implementación en bloques.