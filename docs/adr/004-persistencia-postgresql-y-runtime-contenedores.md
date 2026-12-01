# ADR-004: Persistencia PostgreSQL y Runtime en Contenedores

- **Estado**: Aceptado
- **Fecha**: 2026-12-01
- **Autor(es)**: Equipo IncidentOps — Semana 2 (ISIA)
- **Reemplaza a**: ADR-001 (parcialmente: restricción «solo sqlite3 sin dependencias externas»)
- **Reemplazado por**: No aplica

---

## 1. Contexto y Problema

ADR-003 dejó la persistencia detrás de un puerto de aplicación, con SQLite como único
adaptador y `DATABASE_URL` como punto de selección. El hito H004 exige ejecutar el servicio
en contenedores, con una base de datos relacional dedicada en producción y una verificación
operativa real de conectividad. SQLite cumple bien el desarrollo local y las pruebas rápidas,
pero como archivo embebido no ofrece una base compartida por red, concurrencia de escritura
propia de un servidor ni un runtime reproducible junto a un motor dedicado.

La decisión estructural es qué topología de persistencia y despliegue adopta IncidentOps para
H004. Si no se decide, el despliegue en contenedores conservaría un archivo SQLite como estado
compartido —frágil entre réplicas y reinicios— o acoplaría el sistema a un único motor de datos.
La decisión es difícil de revertir porque fija el contrato de persistencia, agrega una
dependencia de ejecución y define cómo se despliega y se comprueba la salud del sistema.

Factores de decisión: portabilidad de la configuración, coste operativo de mantener uno o dos
motores, reproducibilidad del despliegue, velocidad y determinismo de las pruebas,
mantenibilidad de la divergencia entre dialectos SQL, reversibilidad y paridad temporal entre
motores. Restricciones vigentes: el dominio sigue siendo determinista y solo stdlib; el SLA se
calcula en Python y nunca en funciones de base de datos; el núcleo y la aplicación no importan
motores ni frameworks; no se usa ORM. La restricción de ADR-001 «solo sqlite3 sin dependencias
externas» impide hoy incorporar un segundo motor, por lo que debe ser reemplazada parcialmente
sin alterar el resto de aquel ADR; ADR-003 permanece intacto.

---

## 2. Opciones Consideradas

1. **Opción A — Persistencia exclusivamente SQLite (statu quo)**
   - Ventajas: cero dependencias externas; un solo dialecto SQL y un solo adaptador que
     mantener; pruebas locales rápidas y sin servicios auxiliares; despliegue simple porque no
     necesita un contenedor de base de datos. Favorece el coste operativo y la reversibilidad.
   - Desventajas: el estado vive en un archivo, con concurrencia de escritura limitada y sin
     base compartida por red; en contenedores, varias réplicas o reinicios del servicio exponen
     el archivo a corrupción o inconsistencias; no hay un motor dedicado que verificar ni una
     conectividad real que comprobar más allá del propio archivo. No satisface la portabilidad
     ni la reproducibilidad de producción que motiva H004. **Descartada.**

2. **Opción B — Persistencia dual SQLite/PostgreSQL sin ORM** ✅
   - Ventajas: conserva SQLite para desarrollo local y pruebas rápidas, y suma PostgreSQL como
     base dedicada para producción, con concurrencia y durabilidad propias de un servidor; ambos
     adaptadores implementan el mismo puerto, de modo que el dominio y la aplicación no cambian;
     el SQL escrito a mano permanece explícito y confinado a los adaptadores; `psycopg[binary]`
     es una dependencia acotada y sin compilación; almacenar marcas de tiempo ISO 8601 en `TEXT`
     mantiene la paridad de lectura/escritura entre motores; un chequeo de conectividad real
     puede ejecutarse contra el motor activo. Favorece portabilidad, reproducibilidad y
     verificabilidad.
   - Desventajas: se mantienen dos dialectos y dos esquemas que deben evolucionar en paralelo;
     sin ORM no hay migraciones automáticas, por lo que el DDL y las migraciones son manuales;
     aumenta la superficie de pruebas de paridad; el despliegue con Compose agrega operación,
     volúmenes y configuración de credenciales; `TEXT` renuncia a tipos temporales nativos del
     motor y exige disciplina estricta de formato y zona horaria. Afecta mantenibilidad y coste
     operativo.

3. **Opción C — Persistencia dual SQLite/PostgreSQL con ORM (SQLAlchemy)**
   - Ventajas: abstrae los dialectos y ofrece un ecosistema de migraciones; reduce el SQL manual
     y facilita cambios de esquema. Favorece mantenibilidad a corto plazo.
   - Desventajas: contradice la restricción explícita de no usar ORM; introduce una dependencia
     pesada y una capa de mapeo que puede filtrarse hacia la aplicación; oculta el SQL que hoy
     está confinado y verificado en los adaptadores; la paridad temporal quedaría delegada al
     ORM, no al formato almacenado. Aumenta acoplamiento y complejidad. **Descartada.**

---

## 3. Decisión Arquitectónica

Se elige la **Opción B**. La frontera se mantiene en el puerto de repositorio: `IncidentService`
y el dominio no cambian y siguen sin conocer el motor. `src/adapters/outbound/` aloja dos
adaptadores que implementan el mismo puerto —SQLite para desarrollo y pruebas, PostgreSQL para
producción— y la fábrica de persistencia elige uno u otro exclusivamente a partir de
`DATABASE_URL`. Los adaptadores inbound (REST y CLI) siguen delegando en el servicio y no
distinguen el motor activo.

Decisiones estructurales asociadas, todas al servicio de esa misma frontera:

- SQLite se conserva como adaptador de desarrollo local y de pruebas rápidas.
- PostgreSQL se incorpora como segundo adaptador de persistencia, dedicado a producción.
- No se usa ORM; el SQL y el DDL se escriben a mano dentro de los adaptadores.
- El adaptador PostgreSQL depende de `psycopg[binary]`; el núcleo y la aplicación no lo importan.
- `DATABASE_URL` selecciona el motor: `sqlite:///` para SQLite y `postgresql://` para PostgreSQL.
- Las marcas de tiempo se almacenan como ISO 8601 en `TEXT` en ambos motores y se convierten a
  `datetime` en el adaptador, preservando la paridad temporal y dejando el cálculo de SLA en el
  dominio.
- El despliegue se define con Docker Compose y dos servicios, `api` y `db`; la base de datos usa
  `postgres:16-alpine`.
- El chequeo de salud de conectividad consulta realmente al motor activo (una comprobación de
  ida y vuelta), de modo que distingue una base inalcanzable de un proceso simplemente vivo.

Este ADR reemplaza parcialmente la restricción de ADR-001 «solo sqlite3 sin dependencias
externas» y solo en lo relativo a permitir PostgreSQL y `psycopg[binary]`. El resto de ADR-001
permanece vigente y ADR-003 no se modifica. El registro es append-only: no se reescribe el
cuerpo de ADR-001 ni el de ADR-003.

```mermaid
flowchart LR
    subgraph Compose["Docker Compose"]
        subgraph Api["servicio api"]
            Inbound["Adaptadores inbound<br/>REST / CLI"]
            Service["IncidentService"]
            Domain["Dominio puro"]
            Port["Puerto de repositorio"]
            Factory["Fábrica por DATABASE_URL"]
            Sqlite["Adaptador SQLite"]
            Pg["Adaptador PostgreSQL<br/>psycopg[binary]"]
        end

        subgraph Db["servicio db"]
            Postgres["postgres:16-alpine"]
        end
    end

    Inbound --> Service
    Service --> Domain
    Service --> Port
    Factory --> Sqlite
    Factory --> Pg
    Sqlite -. implementa .-> Port
    Pg -. implementa .-> Port
    Pg --> Postgres
```

Las flechas continuas representan dependencias de código o de red; las discontinuas,
implementación del puerto. Ninguna flecha sale del dominio.

---

## 4. Consecuencias y Trade-offs

- **Positivas**: IncidentOps gana una base relacional dedicada en producción, con concurrencia y
  durabilidad de servidor; el despliegue en contenedores es reproducible con dos servicios
  acoplados por red; la salud refleja conectividad real al motor; SQLite sigue ofreciendo
  pruebas rápidas y sin servicios; el dominio y la aplicación permanecen independientes del
  motor; el SQL explícito evita la opacidad de un ORM; `psycopg[binary]` mantiene bajo el coste
  de dependencia.
- **Negativas / Trade-offs**: hay dos dialectos, dos DDL y dos migraciones manuales que mantener
  sincronizados; aumenta la superficie de pruebas de paridad entre motores; operar Compose añade
  volúmenes, credenciales y arranque de servicios; conservar marcas de tiempo en `TEXT` renuncia
  a tipos temporales nativos e índices temporales del motor y exige un formato ISO 8601 y una
  zona horaria uniformes; se acepta una dependencia de ejecución adicional que antes ADR-001
  prohibía.
- **Riesgos y costes de migración**: el esquema PostgreSQL debe reflejar fielmente el de SQLite y
  la conversión de fechas debe ser consistente; migrar datos existentes desde SQLite requiere un
  traslado explícito; una discrepancia de serialización temporal podría alterar ordenamientos o
  lecturas entre adaptadores. Estos costes quedan confinados a los adaptadores y a la fábrica, no
  al dominio.
- **Condiciones que reabrirían la decisión**: necesidad de consultas temporales o zonas horarias
  resueltas por el motor (tipos temporales nativos), requisito de migraciones automáticas o de
  un ORM/query builder, incorporación de un tercer motor, o un modelo operativo que exija réplicas
  de lectura, alta disponibilidad gestionada o TLS. Cualquiera de ellas se registraría en un ADR
  posterior, no editando este.
