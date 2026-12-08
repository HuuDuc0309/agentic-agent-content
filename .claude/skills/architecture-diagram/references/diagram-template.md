# Overall Architecture Diagram Template

Use this template as a starting point.

Remove empty sections and replace example components with actual architecture components.

```mermaid
flowchart TB

    %% =========================
    %% 1. CLIENT
    %% =========================
    subgraph CLIENT["Client"]
        WEB["Web Application<br/>Framework<br/>Port"]
    end

    %% =========================
    %% 2. BFF / GATEWAY
    %% =========================
    subgraph BFF["BFF / API Gateway"]
        CORE["Core API<br/>Framework · Port<br/>Public API<br/>Internal API"]
    end

    %% =========================
    %% 3. DOMAIN SERVICES
    %% =========================
    subgraph DOMAIN["Domain Services"]
        SERVICE_A["Service A<br/>Framework · Port<br/>Main Responsibility"]

        SERVICE_B["Service B<br/>Framework · Port<br/>Main Responsibility"]

        WORKER["Background Worker<br/>Message Consumer<br/>No HTTP API"]
    end

    %% =========================
    %% 4. EXTERNAL SYSTEMS
    %% =========================
    EXTERNAL["External API<br/>Provider / Model"]

    WS[/"Shared Workspace<br/>Configuration · Context · Skills"/]

    %% =========================
    %% 5. INFRASTRUCTURE
    %% =========================
    subgraph DATA["Infrastructure / Data Layer"]
        PG[("PostgreSQL<br/>Schemas")]

        RMQ[("RabbitMQ<br/>Exchanges · Queues · DLQ")]

        MINIO[("MinIO / S3<br/>Buckets")]
    end

    %% =========================
    %% 6. SHARED CONTRACTS
    %% =========================
    CONTRACTS["Shared Contracts<br/>DTO · API Contracts<br/>Events · Ports"]

    %% =========================
    %% 7. COMMUNICATION FLOWS
    %% =========================

    WEB -->|"REST / SSE"| CORE

    CORE -->|"Internal HTTP"| SERVICE_A
    CORE -->|"Internal HTTP"| SERVICE_B

    SERVICE_A -->|"SDK / API"| EXTERNAL
    SERVICE_A --- WS

    SERVICE_B -->|"Publish Job"| RMQ
    RMQ -->|"Consume Job"| WORKER

    WORKER -->|"Update Result"| SERVICE_B
    WORKER -->|"Upload Files"| MINIO

    SERVICE_A --> PG
    SERVICE_B --> PG

    SERVICE_B -->|"Object Operations"| MINIO

    %% =========================
    %% 8. SHARED DEPENDENCIES
    %% =========================

    CONTRACTS -.->|"import"| CORE
    CONTRACTS -.->|"import"| SERVICE_A
    CONTRACTS -.->|"import"| SERVICE_B
    CONTRACTS -.->|"import"| WORKER
```

## Layout Principles

- Client stays at the top.
- Gateway stays below Client.
- Domain Services occupy the middle.
- Infrastructure stays at the bottom.
- External APIs stay outside the main layers.
- Shared Contracts stay separate from runtime components.
- Shared Workspace is connected only to the services that use it.
- Remove unused example components.
- Never preserve placeholder services in the final diagram.